"""Industrial visual anomaly detection: PatchCore + ORB/SSIM alignment + Farneback optical flow."""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

_BACKBONE_LOCK = threading.Lock()
_BACKBONE = None
_BACKBONE_MODE = "unloaded"  # "resnet18" | "opencv_fallback"


def _load_patchcore_backbone():
    """Load ResNet18 intermediate feature extractor (layer2 + layer3) once per process."""
    global _BACKBONE, _BACKBONE_MODE
    with _BACKBONE_LOCK:
        if _BACKBONE is not None or _BACKBONE_MODE == "opencv_fallback":
            return _BACKBONE, _BACKBONE_MODE
        cache_file = (
            Path.home() / ".cache" / "torch" / "hub" / "checkpoints" / "resnet18-f37072fd.pth"
        )
        if os.environ.get("PATCHCORE_OFFLINE") == "1" or (
            not cache_file.is_file() and os.environ.get("PATCHCORE_ALLOW_DOWNLOAD", "0") != "1"
        ):
            logger.info(
                "PatchCore ResNet18 cache absent or offline mode active; "
                "using OpenCV multi-scale texture PatchCore"
            )
            _BACKBONE = None
            _BACKBONE_MODE = "opencv_fallback"
            return _BACKBONE, _BACKBONE_MODE
        try:
            import torch
            import torch.nn as nn
            from torchvision.models import ResNet18_Weights, resnet18

            class _ResNet18MultiScale(nn.Module):
                def __init__(self):
                    super().__init__()
                    base = resnet18(weights=ResNet18_Weights.DEFAULT)
                    self.stem = nn.Sequential(base.conv1, base.bn1, base.relu, base.maxpool)
                    self.layer1 = base.layer1
                    self.layer2 = base.layer2
                    self.layer3 = base.layer3
                    self.pool = nn.AvgPool2d(kernel_size=3, stride=1, padding=1)

                def forward(self, x):
                    x = self.stem(x)
                    x = self.layer1(x)
                    f2 = self.pool(self.layer2(x))
                    f3 = self.pool(self.layer3(f2))
                    f3_up = nn.functional.interpolate(
                        f3, size=f2.shape[-2:], mode="bilinear", align_corners=False
                    )
                    feat = torch.cat([f2, f3_up], dim=1)
                    return nn.functional.normalize(feat, p=2, dim=1)

            model = _ResNet18MultiScale()
            model.eval()
            _BACKBONE = model
            _BACKBONE_MODE = "resnet18"
            logger.info("PatchCore ResNet18 multi-scale backbone ready")
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "ResNet18 unavailable (%s), using OpenCV texture PatchCore fallback", exc
            )
            _BACKBONE = None
            _BACKBONE_MODE = "opencv_fallback"
        return _BACKBONE, _BACKBONE_MODE


def backbone_status() -> dict:
    """Inspect readiness of PatchCore + ORB/SSIM + Optical Flow engines without forcing download."""
    cache_file = Path.home() / ".cache" / "torch" / "hub" / "checkpoints" / "resnet18-f37072fd.pth"
    return {
        "backbone": (
            "ResNet18 (PatchCore layer2+layer3)"
            if (_BACKBONE_MODE == "resnet18" or cache_file.is_file())
            else "OpenCV 多尺度纹理 PatchCore"
        ),
        "weights_cached": cache_file.is_file(),
        "loaded": _BACKBONE_MODE != "unloaded",
        "patchcore_ready": True,
        "orb_ssim_ready": True,
        "optical_flow_ready": True,
    }


def _extract_patch_features_opencv(rgb: np.ndarray, grid: int = 32) -> np.ndarray:
    """Fallback local descriptor map (grid x grid, D) when PyTorch weights are offline."""
    img = cv2.resize(rgb, (grid * 4, grid * 4), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB).astype(np.float32) / 255.0
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    lap = np.abs(cv2.Laplacian(gray, cv2.CV_32F, ksize=3))
    stack = np.concatenate(
        [
            lab,
            gray[..., None],
            mag[..., None],
            lap[..., None],
            np.abs(gx)[..., None],
            np.abs(gy)[..., None],
        ],
        axis=-1,
    )
    # Pool 4x4 blocks into grid x grid patch vectors (mean + std = 16 dims)
    blocks = stack.reshape(grid, 4, grid, 4, stack.shape[-1]).transpose(0, 2, 1, 3, 4)
    blocks = blocks.reshape(grid * grid, 16, stack.shape[-1])
    mean = blocks.mean(axis=1)
    std = blocks.std(axis=1)
    feats = np.concatenate([mean, std], axis=-1).astype(np.float32)
    norms = np.linalg.norm(feats, axis=1, keepdims=True) + 1e-6
    return feats / norms


def extract_patch_features(image: Image.Image) -> tuple[np.ndarray, tuple[int, int], str]:
    """Return L2-normalized patch embeddings of shape (H*W, C), (H, W), and backbone name."""
    rgb = np.array(image.convert("RGB"), dtype=np.uint8)
    model, mode = _load_patchcore_backbone()
    if mode == "resnet18" and model is not None:
        import torch

        resized = (
            cv2.resize(rgb, (256, 256), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
        )
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        normed = (resized - mean) / std
        tensor = torch.from_numpy(normed.transpose(2, 0, 1)).unsqueeze(0)
        with torch.no_grad():
            feat = model(tensor)[0]  # (384, 32, 32)
        c, h, w = feat.shape
        patches = feat.permute(1, 2, 0).reshape(h * w, c).cpu().numpy().astype(np.float32)
        return patches, (h, w), "ResNet18-PatchCore"
    patches = _extract_patch_features_opencv(rgb, grid=32)
    return patches, (32, 32), "OpenCV-PatchCore"


def _compute_patchcore_map(
    probe_patches: np.ndarray,
    grid_hw: tuple[int, int],
    baseline_patches_list: list[np.ndarray],
) -> tuple[np.ndarray, float, str]:
    """Compute PatchCore nearest-neighbor distance map against normal memory bank or self."""
    h, w = grid_hw
    if baseline_patches_list:
        bank = np.concatenate(baseline_patches_list, axis=0)
        # Uniform coreset subsampling to keep CPU matching fast and bounded.
        if bank.shape[0] > 3072:
            step = max(1, bank.shape[0] // 3072)
            bank = bank[::step][:3072]
        # Cosine similarity (both L2-normalized) -> distance in [0, 2]
        sims = probe_patches @ bank.T
        max_sim = sims.max(axis=1)
        dists = np.clip(1.0 - max_sim, 0.0, 1.0)
        # Empirical industrial calibration: identical patches ~0.0, novel defects ~0.22-0.55+
        raw_map = dists.reshape(h, w)
        norm_map = np.clip((raw_map - 0.06) / 0.34, 0.0, 1.0)
        top_k = max(4, int(dists.size * 0.02))
        score = float(np.sort(norm_map.ravel())[-top_k:].mean())
        return norm_map.astype(np.float32), round(score, 4), "memory_bank"

    # Zero-shot self-outlier PatchCore fallback when no baseline images exist yet.
    median_proto = np.median(probe_patches, axis=0)
    median_proto = median_proto / (np.linalg.norm(median_proto) + 1e-6)
    global_dist = np.clip(1.0 - (probe_patches @ median_proto), 0.0, 1.0).reshape(h, w)
    # Local spatial contrast against 5x5 neighborhood mean (channel-agnostic numpy pooling)
    feat_grid = probe_patches.reshape(h, w, -1)
    padded = np.pad(feat_grid, ((2, 2), (2, 2), (0, 0)), mode="reflect")
    local_sum = np.zeros_like(feat_grid, dtype=np.float32)
    for dy in range(5):
        for dx in range(5):
            local_sum += padded[dy : dy + h, dx : dx + w, :]
    local_mean = local_sum / 25.0
    local_norm = np.linalg.norm(local_mean, axis=-1, keepdims=True) + 1e-6
    local_mean = local_mean / local_norm
    local_dist = np.clip(1.0 - (feat_grid * local_mean).sum(axis=-1), 0.0, 1.0)
    combined = 0.55 * local_dist + 0.45 * global_dist
    p95 = float(np.percentile(combined, 95))
    p50 = float(np.percentile(combined, 50))
    spread = max(0.08, p95 - p50)
    norm_map = np.clip((combined - p50 - 0.03) / (spread * 1.8), 0.0, 1.0)
    top_k = max(4, int(norm_map.size * 0.02))
    score = float(np.sort(norm_map.ravel())[-top_k:].mean()) * 0.85
    return norm_map.astype(np.float32), round(score, 4), "zero_shot_self"


def align_and_compare_ssim(
    probe_img: Image.Image, baseline_images: list[Image.Image]
) -> dict:
    """Align best normal baseline via ORB+RANSAC Homography and compute SSIM+LAB residual."""
    if not baseline_images:
        return {
            "available": False,
            "aligned": False,
            "inlier_matches": 0,
            "ssim_score": None,
            "residual_map": None,
        }

    target_w, target_h = 512, 384
    probe_rgb = cv2.resize(
        np.array(probe_img.convert("RGB"), dtype=np.uint8),
        (target_w, target_h),
        interpolation=cv2.INTER_AREA,
    )
    probe_gray = cv2.cvtColor(probe_rgb, cv2.COLOR_RGB2GRAY)

    orb = cv2.ORB_create(nfeatures=800)
    kp_p, des_p = orb.detectAndCompute(probe_gray, None)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)

    best_result = None
    best_ssim = -1.0

    for ref_img in baseline_images[:6]:
        ref_rgb = cv2.resize(
            np.array(ref_img.convert("RGB"), dtype=np.uint8),
            (target_w, target_h),
            interpolation=cv2.INTER_AREA,
        )
        ref_gray = cv2.cvtColor(ref_rgb, cv2.COLOR_RGB2GRAY)

        aligned_rgb = ref_rgb
        aligned_gray = ref_gray
        valid_mask = np.ones((target_h, target_w), dtype=np.float32)
        aligned = False
        inliers = 0

        kp_r, des_r = orb.detectAndCompute(ref_gray, None)
        if des_p is not None and des_r is not None and len(kp_p) >= 12 and len(kp_r) >= 12:
            matches = sorted(matcher.match(des_r, des_p), key=lambda m: m.distance)[:120]
            if len(matches) >= 12:
                src_pts = np.float32([kp_r[m.queryIdx].pt for m in matches]).reshape(-1, 1, 2)
                dst_pts = np.float32([kp_p[m.trainIdx].pt for m in matches]).reshape(-1, 1, 2)
                H, mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, 5.0)
                if H is not None and mask is not None:
                    inliers = int(mask.ravel().sum())
                    if inliers >= 10:
                        warped_rgb = cv2.warpPerspective(ref_rgb, H, (target_w, target_h))
                        warped_mask = cv2.warpPerspective(
                            np.ones((target_h, target_w), dtype=np.uint8) * 255,
                            H,
                            (target_w, target_h),
                        )
                        # Require at least 65% overlapping valid area
                        if float((warped_mask > 127).mean()) >= 0.65:
                            aligned_rgb = warped_rgb
                            aligned_gray = cv2.cvtColor(warped_rgb, cv2.COLOR_RGB2GRAY)
                            # Erode border slightly to eliminate warp boundary artifacts
                            kernel = np.ones((9, 9), np.uint8)
                            eroded = cv2.erode(warped_mask, kernel, iterations=1)
                            valid_mask = (eroded > 127).astype(np.float32)
                            aligned = True

        # Standard windowed SSIM map
        p_f = probe_gray.astype(np.float32)
        r_f = aligned_gray.astype(np.float32)
        mu_p = cv2.GaussianBlur(p_f, (11, 11), 1.5)
        mu_r = cv2.GaussianBlur(r_f, (11, 11), 1.5)
        sigma_p2 = np.maximum(0.0, cv2.GaussianBlur(p_f * p_f, (11, 11), 1.5) - mu_p * mu_p)
        sigma_r2 = np.maximum(0.0, cv2.GaussianBlur(r_f * r_f, (11, 11), 1.5) - mu_r * mu_r)
        sigma_pr = cv2.GaussianBlur(p_f * r_f, (11, 11), 1.5) - mu_p * mu_r
        c1, c2 = (0.01 * 255.0) ** 2, (0.03 * 255.0) ** 2
        ssim_map = ((2 * mu_p * mu_r + c1) * (2 * sigma_pr + c2)) / (
            (mu_p * mu_p + mu_r * mu_r + c1) * (sigma_p2 + sigma_r2 + c2) + 1e-6
        )
        ssim_map = np.clip(ssim_map, 0.0, 1.0)
        denom = float(valid_mask.sum()) + 1e-6
        mean_ssim = float((ssim_map * valid_mask).sum() / denom)

        # CIELAB color delta catches oil stains, scorching, rust
        p_lab = cv2.cvtColor(probe_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
        r_lab = cv2.cvtColor(aligned_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
        delta_e = np.linalg.norm(p_lab - r_lab, axis=-1)
        lab_diff = np.clip((delta_e - 12.0) / 55.0, 0.0, 1.0)

        ssim_diff = np.clip((1.0 - ssim_map - 0.12) / 0.65, 0.0, 1.0)
        residual = (0.62 * ssim_diff + 0.38 * lab_diff) * valid_mask

        if mean_ssim > best_ssim:
            best_ssim = mean_ssim
            best_result = {
                "available": True,
                "aligned": aligned,
                "inlier_matches": inliers,
                "ssim_score": round(mean_ssim, 4),
                "residual_map": residual.astype(np.float32),
            }

    return best_result or {
        "available": False,
        "aligned": False,
        "inlier_matches": 0,
        "ssim_score": None,
        "residual_map": None,
    }


def _render_heatmap_overlay(image: Image.Image, anomaly_map: np.ndarray) -> Image.Image:
    """Create a vivid Inferno/Jet heatmap blended smoothly over the original RGB image."""
    rgb = np.array(image.convert("RGB"), dtype=np.uint8)
    h, w = rgb.shape[:2]
    amap = cv2.resize(anomaly_map.astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    amap = cv2.GaussianBlur(amap, (0, 0), sigmaX=max(3.0, min(w, h) * 0.015))
    amap = np.clip(amap, 0.0, 1.0)

    heat_u8 = np.uint8(np.round(amap * 255.0))
    colored_bgr = cv2.applyColorMap(heat_u8, cv2.COLORMAP_INFERNO)
    colored_rgb = cv2.cvtColor(colored_bgr, cv2.COLOR_BGR2RGB)

    # Adaptive alpha: normal cold zones stay clean, hot anomaly spots glow strongly
    alpha = np.clip((amap - 0.12) * 0.92, 0.0, 0.72)[..., None]
    blended = (rgb.astype(np.float32) * (1.0 - alpha) + colored_rgb.astype(np.float32) * alpha)
    return Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8))


def _extract_anomaly_regions(
    anomaly_map: np.ndarray, threshold: float, has_baseline: bool
) -> list[dict]:
    """Segment hot anomaly islands from the fused heatmap into normalized candidate bboxes."""
    h, w = anomaly_map.shape[:2]
    eff_thresh = max(0.22, min(0.88, float(threshold)))
    binary = (anomaly_map >= eff_thresh).astype(np.uint8) * 255
    kernel = np.ones((5, 5), np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions = []
    min_area = h * w * 0.004
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < min_area:
            continue
        x, y, bw, bh = cv2.boundingRect(cnt)
        patch = anomaly_map[y : y + bh, x : x + bw]
        peak = float(patch.max()) if patch.size else 0.0
        mean_val = float(patch.mean()) if patch.size else 0.0
        if peak < eff_thresh:
            continue
        area_pct = round((area / (h * w)) * 100.0, 2)
        if peak >= 0.78:
            severity = "高"
        elif peak >= 0.55:
            severity = "中"
        else:
            severity = "低"
        regions.append(
            {
                "class_id": 16,
                "label": "visual_anomaly_region",
                "label_zh": (
                    "基准偏离异常区（PatchCore+SSIM）"
                    if has_baseline
                    else "外观显著异常热点（PatchCore自检）"
                ),
                "score": round(min(0.99, peak), 4),
                "mean_anomaly": round(mean_val, 4),
                "area_pct": area_pct,
                "bbox": [
                    round(x / w, 5),
                    round(y / h, 5),
                    round(min(1.0, (x + bw) / w), 5),
                    round(min(1.0, (y + bh) / h), 5),
                ],
                "severity": severity,
                "location": (
                    f"画面区域 ({int((x + bw / 2) / w * 100)}%, "
                    f"{int((y + bh / 2) / h * 100)}%)"
                ),
                "description": (
                    f"偏离设备正常基准特征（峰值异常分 {peak:.2f}，面积占比 {area_pct}%），"
                    "可能存在渗油、破损、异物、烧蚀或错位。"
                    if has_baseline
                    else (
                        f"局部深度纹理特征显著偏离周围表面"
                        f"（峰值异常分 {peak:.2f}，面积占比 {area_pct}%）。"
                    )
                ),
                "advice": "对照热力图高亮部位开展现场目视复核，或结合 VLM 语义定性确认故障类别。",
                "safety_concern": has_baseline and peak >= 0.88,
                "is_industrial": True,
                "source_engine": "patchcore_ssim",
            }
        )
    regions.sort(key=lambda r: r["score"], reverse=True)
    return regions[:6]


def run_industrial_anomaly_inspection(
    image: Image.Image,
    baseline_images: list[Image.Image] | None = None,
    confidence: float = 0.35,
) -> dict:
    """Run full PatchCore + ORB/SSIM anomaly inspection and generate heatmap overlay."""
    started = time.perf_counter()
    baselines = baseline_images or []

    probe_patches, grid_hw, backbone_name = extract_patch_features(image)
    baseline_patch_list = []
    for ref in baselines[:8]:
        ref_patches, _, _ = extract_patch_features(ref)
        baseline_patch_list.append(ref_patches)

    pc_map, pc_score, baseline_mode = _compute_patchcore_map(
        probe_patches, grid_hw, baseline_patch_list
    )
    ssim_info = align_and_compare_ssim(image, baselines)

    map_h, map_w = 192, 256
    pc_up = cv2.resize(pc_map, (map_w, map_h), interpolation=cv2.INTER_CUBIC)
    if ssim_info["available"] and ssim_info["residual_map"] is not None:
        ssim_up = cv2.resize(
            ssim_info["residual_map"], (map_w, map_h), interpolation=cv2.INTER_CUBIC
        )
        fused_map = np.clip(0.58 * pc_up + 0.42 * ssim_up, 0.0, 1.0)
        ssim_anom = max(0.0, 1.0 - float(ssim_info["ssim_score"] or 0.0))
        anomaly_score = round(min(1.0, 0.62 * pc_score + 0.38 * min(1.0, ssim_anom * 1.45)), 4)
    else:
        fused_map = np.clip(pc_up, 0.0, 1.0)
        anomaly_score = pc_score

    regions = _extract_anomaly_regions(
        fused_map, threshold=confidence, has_baseline=bool(baselines)
    )
    heatmap_image = _render_heatmap_overlay(image, fused_map)
    elapsed_ms = round((time.perf_counter() - started) * 1000)

    has_anomaly = bool(regions) or anomaly_score >= max(0.42, confidence)
    if baselines:
        align_text = (
            f"ORB 视角对齐成功（{ssim_info['inlier_matches']} 个内点）"
            if ssim_info["aligned"]
            else "直接结构比对"
        )
        summary = (
            f"{backbone_name} + ORB/SSIM 已与 {len(baselines)} 张正常基准对比（{align_text}，"
            f"结构相似度 SSIM={ssim_info['ssim_score']:.3f}，综合异常分 {anomaly_score:.2f}）："
            + (
                f"定位到 {len(regions)} 处偏离正常状态的异常热点区。"
                if regions
                else "整体外观与正常基准一致，未见显著偏离热点。"
            )
        )
    else:
        summary = (
            f"{backbone_name} 无基准自检热力图（综合异常分 {anomaly_score:.2f}）："
            + (
                f"标记 {len(regions)} 处表面显著异质热点；"
                "建议录入 1~3 张正常基准图解锁高精度 PatchCore+SSIM 对比。"
                if regions
                else "未发现显著表面孤立异常；建议录入正常基准图以提升细微缺陷检出率。"
            )
        )

    return {
        "backbone": backbone_name,
        "baseline_mode": baseline_mode,
        "baseline_count": len(baselines),
        "anomaly_score": anomaly_score,
        "patchcore_score": pc_score,
        "ssim_score": ssim_info["ssim_score"],
        "aligned": ssim_info["aligned"],
        "inlier_matches": ssim_info["inlier_matches"],
        "has_anomaly": has_anomaly,
        "detections": regions,
        "heatmap_image": heatmap_image,
        "summary": summary,
        "elapsed_ms": elapsed_ms,
    }


def analyze_video_optical_flow(video_bytes: bytes, max_samples: int = 48) -> dict:
    """Analyze mechanical vibration, jitter and impact spikes via Farneback optical flow."""
    started = time.perf_counter()
    tmp_path = None
    cap = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
            tmp.write(video_bytes)
            tmp_path = tmp.name

        cap = cv2.VideoCapture(tmp_path)
        if not cap.isOpened():
            return {
                "available": False,
                "vibration_level": "无法解析",
                "summary": "视频无法解码，未执行光流振动分析。",
                "series": [],
                "motion_anomalies": [],
                "elapsed_ms": 0,
            }

        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if fps <= 0.1 or fps > 240.0:
            fps = 25.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

        sampled_gray: list[tuple[float, np.ndarray]] = []
        if total_frames > 0:
            count = min(max_samples, total_frames)
            indices = sorted(
                {int(i * (total_frames - 1) / max(1, count - 1)) for i in range(count)}
            )
            for idx in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                h, w = frame.shape[:2]
                scale = min(1.0, 240.0 / max(1, w))
                small = cv2.resize(
                    frame,
                    (max(32, int(w * scale)), max(32, int(h * scale))),
                    interpolation=cv2.INTER_AREA,
                )
                pos_ms = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
                ts = pos_ms / 1000.0 if pos_ms > 0 else idx / fps
                sampled_gray.append((round(ts, 2), cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)))
        else:
            idx = 0
            raw_list = []
            while idx < 1800:
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                ts = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0) / 1000.0
                if ts <= 0 and idx > 0:
                    ts = idx / fps
                raw_list.append((round(ts, 2), frame))
                idx += 1
            step = max(1, len(raw_list) // max_samples)
            for ts, frame in raw_list[::step][:max_samples]:
                h, w = frame.shape[:2]
                scale = min(1.0, 240.0 / max(1, w))
                small = cv2.resize(
                    frame,
                    (max(32, int(w * scale)), max(32, int(h * scale))),
                    interpolation=cv2.INTER_AREA,
                )
                sampled_gray.append((ts, cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)))

        if len(sampled_gray) < 2:
            return {
                "available": False,
                "vibration_level": "帧数不足",
                "summary": "视频有效帧数少于 2 帧，无法计算光流运动场。",
                "series": [],
                "motion_anomalies": [],
                "elapsed_ms": round((time.perf_counter() - started) * 1000),
            }

        series = []
        mean_mags = []
        peak_mags = []
        jitters = []
        prev_dx, prev_dy = None, None
        dir_reversals = 0

        for i in range(1, len(sampled_gray)):
            ts, cur = sampled_gray[i]
            _, prev = sampled_gray[i - 1]
            flow = cv2.calcOpticalFlowFarneback(
                prev, cur, None, 0.5, 3, 15, 3, 5, 1.2, 0
            )
            dx = flow[..., 0]
            dy = flow[..., 1]
            mag = np.sqrt(dx * dx + dy * dy)
            m_val = float(mag.mean())
            p95_val = float(np.percentile(mag, 95))
            dom_dx = float(dx.mean())
            dom_dy = float(dy.mean())

            jitter_val = 0.0
            if prev_dx is not None and prev_dy is not None:
                dot = dom_dx * prev_dx + dom_dy * prev_dy
                if dot < -0.02 and p95_val > 0.6:
                    dir_reversals += 1
                jitter_val = float(
                    np.hypot(dom_dx - prev_dx, dom_dy - prev_dy)
                    + abs(m_val - (mean_mags[-1] if mean_mags else m_val))
                )
            prev_dx, prev_dy = dom_dx, dom_dy
            mean_mags.append(m_val)
            peak_mags.append(p95_val)
            jitters.append(jitter_val)
            mins = int(ts // 60)
            secs = ts - mins * 60
            series.append(
                {
                    "timestamp_sec": ts,
                    "timestamp_label": f"{mins:02d}:{secs:04.1f}",
                    "mean_flow": round(m_val, 3),
                    "peak_flow": round(p95_val, 3),
                    "jitter": round(jitter_val, 3),
                }
            )

        arr_mean = np.array(mean_mags, dtype=np.float32)
        arr_peak = np.array(peak_mags, dtype=np.float32)
        arr_jitter = np.array(jitters, dtype=np.float32)

        # FFT spectral ratio for high-frequency vibration detection
        hf_ratio = 0.0
        dominant_hz = 0.0
        if len(arr_mean) >= 6:
            dt = max(0.02, (sampled_gray[-1][0] - sampled_gray[0][0]) / max(1, len(arr_mean)))
            centered = arr_mean - arr_mean.mean()
            spectrum = np.abs(np.fft.rfft(centered)) ** 2
            freqs = np.fft.rfftfreq(len(centered), d=dt)
            total_power = float(spectrum[1:].sum()) + 1e-6
            if total_power > 1e-4:
                mid = max(2, len(spectrum) // 2)
                hf_ratio = float(spectrum[mid:].sum() / total_power)
                dom_idx = int(np.argmax(spectrum[1:])) + 1
                dominant_hz = float(freqs[dom_idx])

        # Detect motion shock / jitter spikes
        spike_thresh = float(arr_peak.mean() + 1.5 * arr_peak.std())
        motion_anomalies: list[str] = []
        spikes = []
        for pt in series:
            if pt["peak_flow"] >= max(2.2, spike_thresh) and pt["jitter"] >= 0.45:
                spikes.append(pt["timestamp_label"])
        if spikes:
            motion_anomalies.append(
                f"光流检测到运动冲击/突变尖峰（时间点：{', '.join(spikes[:5])}）"
            )
        if dir_reversals >= 3:
            motion_anomalies.append(
                f"检测到 {dir_reversals} 次高频往复方向反转，疑似机械共振或关节背隙抖动"
            )
        if hf_ratio >= 0.48 and float(arr_peak.max()) >= 1.5:
            motion_anomalies.append(
                f"FFT 频谱显示高频振动能量占比偏高（{round(hf_ratio * 100)}%，"
                f"主频约 {dominant_hz:.1f} Hz）"
            )

        avg_flow = float(arr_mean.mean())
        max_peak = float(arr_peak.max())
        max_jitter = float(arr_jitter.max())
        if len(motion_anomalies) >= 2 or max_jitter >= 2.5 or dir_reversals >= 5:
            vib_level = "明显振动/冲击异常"
        elif motion_anomalies or max_jitter >= 1.2:
            vib_level = "轻微抖动/运动波动"
        else:
            vib_level = "运动平稳"

        summary = (
            f"OpenCV Farneback 稠密光流分析 {len(series)} 帧段：状态【{vib_level}】，"
            f"平均运动幅值 {avg_flow:.2f} px/帧，峰值 {max_peak:.2f} px/帧，"
            f"高频振动占比 {round(hf_ratio * 100)}%。"
        )
        return {
            "available": True,
            "algorithm": "OpenCV Farneback Dense Optical Flow + FFT",
            "vibration_level": vib_level,
            "avg_flow": round(avg_flow, 3),
            "max_peak_flow": round(max_peak, 3),
            "max_jitter": round(max_jitter, 3),
            "direction_reversals": dir_reversals,
            "hf_vibration_ratio": round(hf_ratio, 4),
            "dominant_hz": round(dominant_hz, 2),
            "spike_timestamps": spikes[:6],
            "motion_anomalies": motion_anomalies,
            "summary": summary,
            "series": series,
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        }
    finally:
        if cap is not None:
            cap.release()
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
