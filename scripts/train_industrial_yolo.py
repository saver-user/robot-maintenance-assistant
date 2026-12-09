"""Fine-tune YOLO weights on exported industrial robot defect annotations.

Usage:
    python scripts/train_industrial_yolo.py \
        --data data/workbench/datasets/yolo-dataset-xxxx/dataset.yaml \
        --epochs 50 --output data/models/industrial_defect.pt
"""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def validate_dataset_yaml(yaml_path: Path) -> Path:
    if not yaml_path.is_file():
        raise SystemExit(f"Dataset YAML not found: {yaml_path}")
    text = yaml_path.read_text(encoding="utf-8")
    if "train:" not in text or "names:" not in text:
        raise SystemExit("Invalid Ultralytics dataset.yaml: missing train/names fields")
    train_images = yaml_path.parent / "images" / "train"
    if not train_images.is_dir() or not any(train_images.glob("*.*")):
        raise SystemExit(f"No training images found under: {train_images}")
    return yaml_path.resolve()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="Path to exported dataset.yaml")
    parser.add_argument(
        "--base",
        type=Path,
        default=ROOT / "data" / "models" / "yolo11n.pt",
        help="Base pretrained weights (default: data/models/yolo11n.pt)",
    )
    parser.add_argument("--epochs", type=int, default=50, help="Training epochs")
    parser.add_argument("--imgsz", type=int, default=640, help="Input image size")
    parser.add_argument("--batch", type=int, default=8, help="Batch size")
    parser.add_argument("--device", default="cpu", help="Device: cpu, 0, mps")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "data" / "models" / "industrial_defect.pt",
        help="Destination path for fine-tuned industrial weights",
    )
    args = parser.parse_args()

    dataset_yaml = validate_dataset_yaml(args.data)
    if not args.base.is_file():
        raise SystemExit(
            f"Base weights not found: {args.base}. Run scripts/prepare_vision.py first."
        )
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise SystemExit("Install requirements-vision.txt before training.") from exc

    run_dir = ROOT / ".runs" / "industrial-yolo"
    model = YOLO(str(args.base))
    results = model.train(
        data=str(dataset_yaml),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        project=str(run_dir),
        name="robot_defects",
        exist_ok=True,
    )
    best_weights = Path(results.save_dir) / "weights" / "best.pt"
    if not best_weights.is_file():
        raise SystemExit(f"Training completed but best.pt not found in {results.save_dir}")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(best_weights, args.output)

    summary = {
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "dataset_yaml": str(dataset_yaml),
        "base_weights": str(args.base),
        "output_weights": str(args.output.resolve()),
        "epochs": args.epochs,
        "imgsz": args.imgsz,
        "device": args.device,
        "metrics": getattr(results, "results_dict", {}),
    }
    report_path = args.output.with_suffix(".report.json")
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Industrial weights saved: {args.output}")
    print(f"Training report saved:    {report_path}")
    print("Activate in workbench with environment variable:")
    print(f"  set YOLO_MODEL_PATH={args.output.resolve()}")


if __name__ == "__main__":
    main()
