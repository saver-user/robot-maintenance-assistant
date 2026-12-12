/** Uses simulated cameras only. Never opens the operator's physical webcam. */
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const os = require("node:os");
const net = require("node:net");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const root = path.resolve(__dirname, "../..");
let browser,
  server,
  temp,
  base,
  logs = "";

before(async () => {
  temp = await fs.mkdtemp(path.join(os.tmpdir(), "robot-camera-test-"));
  const socket = net.createServer();
  await new Promise((r) => socket.listen(0, "127.0.0.1", r));
  const port = socket.address().port;
  await new Promise((r) => socket.close(r));
  base = "http://127.0.0.1:" + port;
  const python =
    process.env.CAMERA_TEST_PYTHON ||
    path.join(
      root,
      process.platform === "win32"
        ? ".venv/Scripts/python.exe"
        : ".venv/bin/python",
    );
  server = spawn(
    python,
    [
      "-m",
      "uvicorn",
      "src.workbench.app:app",
      "--host",
      "127.0.0.1",
      "--port",
      String(port),
    ],
    {
      cwd: root,
      windowsHide: true,
      env: { ...process.env, WORKBENCH_DATA_DIR: temp },
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  server.stdout.on("data", (d) => {
    logs = (logs + d).slice(-5000);
  });
  server.stderr.on("data", (d) => {
    logs = (logs + d).slice(-5000);
  });
  let spawnError;
  server.on("error", (e) => {
    spawnError = e;
  });
  const deadline = Date.now() + 15000;
  while (true) {
    if (spawnError) throw spawnError;
    try {
      if ((await fetch(base + "/api/health")).ok) break;
    } catch {}
    if (Date.now() > deadline)
      throw new Error("Test server did not start: " + logs);
    await new Promise((r) => setTimeout(r, 100));
  }
  let executablePath = process.env.CAMERA_TEST_BROWSER;
  if (!executablePath && process.platform === "win32") {
    for (const candidate of [
      "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
      "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    ]) {
      try {
        await fs.access(candidate);
        executablePath = candidate;
        break;
      } catch {}
    }
  }
  browser = await chromium.launch({
    ...(executablePath ? { executablePath } : {}),
    headless: true,
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
    ],
  });
});
after(async () => {
  await browser?.close();
  if (server && server.exitCode === null) {
    const exited = new Promise((r) => server.once("exit", r));
    server.kill();
    await exited;
  }
  if (
    temp &&
    path.dirname(path.resolve(temp)) === path.resolve(os.tmpdir()) &&
    path.basename(temp).startsWith("robot-camera-test-")
  ) {
    await fs.rm(temp, {
      recursive: true,
      force: true,
      maxRetries: 15,
      retryDelay: 200,
    });
  }
});

async function withPage(run, init) {
  const context = await browser.newContext({
    permissions: ["camera"],
    viewport: { width: 1280, height: 900 },
  });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.addInitScript(() => {
    window.testStreams = [];
    window.testRequests = [];
    const original = navigator.mediaDevices.getUserMedia.bind(
      navigator.mediaDevices,
    );
    window.testOriginalGetMedia = original;
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      window.testRequests.push(constraints);
      const stream = await original(constraints);
      window.testStreams.push(stream);
      return stream;
    };
  });
  if (init) await page.addInitScript(init);
  await page.route("**/api/bootstrap", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.vision.ready = true; // UI contract tests do not require a trained model.
    await route.fulfill({ response, json: data });
  });
  try {
    await page.goto(base + "/#vision");
    await page.locator("#model-state").filter({ hasText: "已就绪" }).waitFor();
    await run(page);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}
async function open(page) {
  await page.locator("#open-camera").click();
  await page
    .locator("#camera-status")
    .filter({ hasText: "实时预览" })
    .waitFor();
}
async function released(page) {
  await page.waitForFunction(
    () =>
      window.testStreams.length &&
      window.testStreams.every((s) =>
        s.getTracks().every((t) => t.readyState === "ended"),
      ),
  );
}

test("capture forwards JPEG, source and timestamp to detection, then releases the camera", async () => {
  await withPage(async (page) => {
    let requestBody;
    await page.route("**/api/vision/detect?*", async (route) => {
      requestBody = route.request().postDataBuffer().toString("latin1");
      await route.fulfill({
        json: {
          id: "camera-contract-test",
          mode: "patchcore_ssim",
          synthetic: false,
          width: 1920,
          height: 1080,
          threshold: 0.3,
          detections: [],
          elapsed_ms: 1,
          model: "test-only",
          image_url: "/api/demo/image",
          notice: "Simulated inference for browser contract test",
          capture: {
            source: "camera",
            captured_at: new Date().toISOString(),
            device_label: "Test camera",
          },
        },
      });
    });
    await open(page);
    assert.match(
      await page.locator("#camera-resolution").innerText(),
      /1920 × 1080/,
    );
    assert.equal(await page.locator("#run-detection").isDisabled(), true);
    await page.locator("#capture-photo").click();
    await page
      .locator("#image-source")
      .filter({ hasText: "摄像头采集 · PatchCore+ORB/SSIM" })
      .waitFor();
    assert.ok(requestBody.includes("image/jpeg"));
    assert.ok(requestBody.includes('name="capture_source"'));
    assert.ok(requestBody.includes("camera"));
    assert.match(requestBody, /name="captured_at"/);
    assert.match(requestBody, /name="camera_label"/);
    assert.equal(await page.locator("#review-confirm").isChecked(), false);
    await released(page);
    assert.equal(await page.evaluate(() => testRequests[0].audio), false);
    assert.match(
      await page.locator("#capture-details").innerText(),
      /拍摄时间/,
    );
  });
});

test("manual capture supports retake; close and navigation release every video track", async () => {
  await withPage(async (page) => {
    let inferenceCalls = 0;
    page.on("request", (r) => {
      if (r.url().includes("/api/vision/detect")) ++inferenceCalls;
    });
    await open(page);
    await page.locator("#camera-auto-detect").uncheck();
    await page.locator("#capture-photo").click();
    await page
      .locator("#image-source")
      .filter({ hasText: "摄像头拍摄 · 尚未检测" })
      .waitFor();
    await released(page);
    assert.equal(inferenceCalls, 0);
    await open(page);
    await page.locator("#close-camera").click();
    await released(page);
    await open(page);
    await page.locator('[data-view="diagnosis"]').click();
    await released(page);
    assert.equal(await page.locator("#camera-panel").isVisible(), false);
  });
});

test("permission denial, unavailable device and busy camera show actionable errors", async () => {
  for (const [name, text] of [
    ["NotAllowedError", "权限"],
    ["NotFoundError", "未找到"],
    ["NotReadableError", "占用"],
  ]) {
    await withPage(async (page) => {
      await page.evaluate((errorName) => {
        navigator.mediaDevices.getUserMedia = async () => {
          throw new DOMException("test", errorName);
        };
      }, name);
      await page.locator("#open-camera").click();
      await page
        .locator("#camera-status")
        .filter({ hasText: "连接失败" })
        .waitFor();
      assert.match(
        await page.locator("#camera-message").innerText(),
        new RegExp(text),
      );
      assert.equal(await page.locator("#capture-photo").isDisabled(), true);
      assert.equal(await page.locator("#open-camera").isDisabled(), false);
    });
  }
});

test("closing during the permission request stops a late arriving stream", async () => {
  await withPage(
    async (page) => {
      await page.locator("#open-camera").click();
      await page.waitForFunction(() => !!window.releaseCameraPermission);
      await page.locator("#close-camera").click();
      await page.evaluate(() => window.releaseCameraPermission());
      await released(page);
      assert.equal(await page.locator("#camera-panel").isVisible(), false);
      assert.equal(
        await page.evaluate(
          () => document.querySelector("#camera-video").srcObject,
        ),
        null,
      );
    },
    () => {
      const original = navigator.mediaDevices.getUserMedia.bind(
        navigator.mediaDevices,
      );
      navigator.mediaDevices.getUserMedia = async (constraints) => {
        await new Promise((r) => {
          window.releaseCameraPermission = r;
        });
        return original(constraints);
      };
    },
  );
});

test("switching cameras releases the previous stream and captures from the selected device", async () => {
  await withPage(
    async (page) => {
      await open(page);
      await page.locator("#camera-device").selectOption("test-camera-b");
      await page.waitForFunction(
        () =>
          document.querySelector("#camera-device").value === "test-camera-b" &&
          document.querySelector("#capture-photo").disabled === false,
      );
      assert.equal(
        await page.evaluate(
          () => testStreams[0].getVideoTracks()[0].readyState,
        ),
        "ended",
      );
      assert.equal(
        await page.evaluate(() => testRequests.at(-1).video.deviceId.exact),
        "test-camera-b",
      );
      await page.locator("#camera-auto-detect").uncheck();
      await page.locator("#capture-photo").click();
      await page
        .locator("#capture-details")
        .filter({ hasText: "Test camera B" })
        .waitFor();
      await released(page);
    },
    () => {
      const original = window.testOriginalGetMedia;
      navigator.mediaDevices.enumerateDevices = async () => [
        {
          kind: "videoinput",
          deviceId: "test-camera-a",
          label: "Test camera A",
        },
        {
          kind: "videoinput",
          deviceId: "test-camera-b",
          label: "Test camera B",
        },
      ];
      navigator.mediaDevices.getUserMedia = async (constraints) => {
        window.testRequests.push(constraints);
        const stream = await original({
          audio: false,
          video: { width: { ideal: 1920 }, height: { ideal: 1080 } },
        });
        const selected = constraints.video.deviceId?.exact || "test-camera-a";
        const track = stream.getVideoTracks()[0];
        const settings = track.getSettings.bind(track);
        track.getSettings = () => ({ ...settings(), deviceId: selected });
        Object.defineProperty(track, "label", {
          value: selected.endsWith("b") ? "Test camera B" : "Test camera A",
        });
        window.testStreams.push(stream);
        return stream;
      };
    },
  );
});
