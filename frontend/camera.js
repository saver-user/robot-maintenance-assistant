/** Browser camera lifecycle. Frames stay in the browser until explicitly detected. */
export class CameraController {
  constructor(video, { onStatus = () => {}, onDevices = () => {} } = {}) {
    this.video = video;
    this.onStatus = onStatus;
    this.onDevices = onDevices;
    this.stream = null;
    this.phase = "idle";
    this.session = 0;
    this.abort = null;
  }

  status(phase, message) {
    this.phase = phase;
    this.onStatus({ phase, message });
  }

  release() {
    this.abort?.abort();
    this.abort = null;
    const stream = this.stream;
    this.stream = null;
    stream?.getTracks().forEach((track) => track.stop());
    this.video.pause();
    this.video.srcObject = null;
  }

  stop() {
    ++this.session;
    this.release();
    this.status("idle", "摄像头已关闭");
  }

  async connect(deviceId = "") {
    const session = ++this.session;
    this.release();
    this.abort = new AbortController();
    this.status(
      "requesting",
      "正在连接摄像头；首次使用请允许浏览器的摄像头权限。",
    );
    try {
      if (!window.isSecureContext) {
        throw new Error(
          "摄像头需要安全地址，请使用本机 127.0.0.1、localhost 或 HTTPS 打开工作台。",
        );
      }
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error(
          "当前浏览器未提供摄像头接口，请用 Edge 或 Chrome 打开此页面。",
        );
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          width: { ideal: 1920 },
          height: { ideal: 1080 },
          ...(deviceId
            ? { deviceId: { exact: deviceId } }
            : { facingMode: { ideal: "environment" } }),
        },
      });
      if (session !== this.session) {
        stream.getTracks().forEach((track) => track.stop());
        return false;
      }
      this.stream = stream;
      this.video.srcObject = stream;
      for (const track of stream.getVideoTracks()) {
        track.addEventListener(
          "ended",
          () => {
            if (this.stream !== stream) return;
            ++this.session;
            this.release();
            this.status(
              "error",
              "摄像头连接已中断，请检查设备连接后重新打开。",
            );
          },
          { once: true },
        );
      }
      await this.video.play();
      await this.waitForFrame(this.abort.signal);
      if (session !== this.session) return false;
      this.status(
        "ready",
        "预览已就绪，调整画面后点击拍照；照片不会自动关联工单。",
      );
      await this.refreshDevices();
      return session === this.session;
    } catch (error) {
      if (session !== this.session) return false;
      this.release();
      const messages = {
        NotAllowedError:
          "摄像头权限未获允许。请在地址栏的网站权限中允许摄像头，再重新打开。",
        PermissionDeniedError:
          "摄像头权限被拒绝，请在浏览器和系统隐私设置中允许访问。",
        NotFoundError: "未找到可用摄像头，请连接电脑内置或 USB 摄像头后重试。",
        DevicesNotFoundError: "未找到可用摄像头，请检查设备连接。",
        NotReadableError:
          "摄像头暂时无法使用，可能正被其他应用占用；关闭占用程序后重试。",
        TrackStartError: "摄像头无法启动，请检查是否被其他应用占用。",
        OverconstrainedError: "所选摄像头已不可用，请检查连接或切换其他设备。",
        SecurityError: "浏览器禁止了摄像头访问，请检查网站权限和系统设置。",
        AbortError: "摄像头启动被中断，请重新打开。",
      };
      this.status(
        "error",
        messages[error.name] || error.message || "摄像头启动失败，请重试。",
      );
      return false;
    }
  }

  waitForFrame(signal) {
    if (signal.aborted)
      return Promise.reject(new DOMException("Cancelled", "AbortError"));
    return new Promise((resolve, reject) => {
      let timer;
      const cleanup = () => {
        clearTimeout(timer);
        this.video.removeEventListener("loadeddata", ready);
        this.video.removeEventListener("resize", ready);
        this.video.removeEventListener("error", failed);
        signal.removeEventListener("abort", cancelled);
      };
      const ready = () => {
        if (
          this.video.readyState < 2 ||
          !this.video.videoWidth ||
          !this.video.videoHeight
        )
          return;
        cleanup();
        resolve();
      };
      const failed = () => {
        cleanup();
        reject(new Error("无法读取摄像头画面，请重新打开或切换设备。"));
      };
      const cancelled = () => {
        cleanup();
        reject(new DOMException("Cancelled", "AbortError"));
      };
      this.video.addEventListener("loadeddata", ready);
      this.video.addEventListener("resize", ready);
      this.video.addEventListener("error", failed);
      signal.addEventListener("abort", cancelled, { once: true });
      timer = setTimeout(failed, 12000);
      ready();
    });
  }

  async refreshDevices() {
    if (!this.stream) return;
    const stream = this.stream;
    const track = stream.getVideoTracks()[0];
    const currentId = track?.getSettings().deviceId || "";
    let devices = [];
    try {
      devices = (await navigator.mediaDevices.enumerateDevices()).filter(
        (d) => d.kind === "videoinput",
      );
    } catch {
      /* An active stream remains usable when enumeration is restricted. */
    }
    if (this.stream !== stream) return;
    if (!devices.length || !devices.some((d) => d.deviceId === currentId)) {
      devices.unshift({
        deviceId: currentId,
        label: track?.label || "当前摄像头",
      });
    }
    this.onDevices(devices, currentId);
  }

  async capture() {
    const track = this.stream?.getVideoTracks()[0];
    if (
      this.phase !== "ready" ||
      track?.readyState !== "live" ||
      this.video.readyState < 2
    ) {
      throw new Error("请等待摄像头画面就绪后再拍照。");
    }
    const session = this.session;
    const width = this.video.videoWidth;
    const height = this.video.videoHeight;
    if (!width || !height) throw new Error("尚未取得有效画面，请稍后再拍。");
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 2560 / Math.max(width, height));
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("浏览器无法创建照片，请更换浏览器后重试。");
    context.drawImage(this.video, 0, 0, canvas.width, canvas.height);
    const capturedAt = new Date().toISOString();
    const blob = await new Promise((resolve) =>
      canvas.toBlob(resolve, "image/jpeg", 0.92),
    );
    if (session !== this.session)
      throw new DOMException("拍摄已取消", "AbortError");
    if (!blob) throw new Error("照片生成失败，请重新拍摄。");
    return {
      file: new File(
        [blob],
        "camera-" + capturedAt.replace(/[:.]/g, "-") + ".jpg",
        { type: "image/jpeg" },
      ),
      capture: {
        source: "camera",
        captured_at: capturedAt,
        device_label: track.label || "浏览器摄像头",
      },
    };
  }
}
