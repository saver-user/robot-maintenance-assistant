/** Offline PLC UI integration tests with an isolated SQLite database. */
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
  temp = await fs.mkdtemp(path.join(os.tmpdir(), "robot-agent-test-"));
  const socket = net.createServer();
  await new Promise((r) => socket.listen(0, "127.0.0.1", r));
  const port = socket.address().port;
  await new Promise((r) => socket.close(r));
  base = "http://127.0.0.1:" + port;
  const python =
    process.env.PLC_TEST_PYTHON ||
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
  let executablePath = process.env.PLC_TEST_BROWSER;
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
    path.basename(temp).startsWith("robot-agent-test-")
  ) {
    await fs.rm(temp, {
      recursive: true,
      force: true,
      maxRetries: 15,
      retryDelay: 200,
    });
  }
});

async function post(route, body) {
  const r = await fetch(base + route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  assert.ok(r.ok, await r.clone().text());
  return r.json();
}
async function reset(name = "mapping") {
  const s = await (await fetch(base + "/api/plc/state")).json();
  await post("/api/plc/scenario", {
    scenario: name,
    expected_revision: s.plant.revision,
  });
}
async function withPage(run, width = 1550) {
  const c = await browser.newContext({
    viewport: { width, height: 1100 },
    permissions: ["camera"],
  });
  const p = await c.newPage();
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  try {
    await p.goto(base + "/#agent");
    await p.waitForFunction(
      () => !document.querySelector("#agent-run").disabled,
    );
    await run(p);
    assert.deepEqual(errors, []);
  } finally {
    await c.close();
  }
}
async function diagnose(p) {
  await p.locator("#agent-run").click();
  await p.waitForFunction(
    () =>
      document.querySelector("#agent-job-status").textContent ===
        "报告已生成" && !document.querySelector("#agent-run").disabled,
    {},
    { timeout: 20000 },
  );
}

test("unified diagnosis joins image, PLC and knowledge, repairs, rolls back and restores history", async () => {
  await reset();
  await withPage(async (p) => {
    await p.locator("#agent-demo").click();
    await p.locator("#agent-images img").first().waitFor();
    await p.waitForFunction(
      () => !document.querySelector("#agent-demo").disabled,
    );
    await p.locator("#agent-reviewed").check();
    await p.locator("#agent-gate").selectOption("closed");
    await diagnose(p);
    assert.match(
      await p.locator("#agent-candidates").innerText(),
      /就绪点位映射错误/,
    );
    assert.match(
      await p.locator("#agent-sources").innerText(),
      /影像|演示标注/,
    );
    assert.match(
      await p.locator("#agent-sources").innerText(),
      /plc_simulation_reference/,
    );
    assert.equal(await p.locator("#agent-progress .completed").count(), 5);
    assert.equal(await p.locator("#agent-execute").isDisabled(), true);
    await p.locator("#agent-candidates .agent-ref").first().click();
    assert.equal(await p.locator("#agent-sources details[open]").count(), 1);
    await p.screenshot({
      path: path.join(root, ".runs/agent-desktop.png"),
      fullPage: true,
    });
    await p.locator("#agent-approve").check();
    await p.locator("#agent-execute").click();
    await p
      .locator("#agent-validation")
      .filter({ hasText: "回读验证通过" })
      .waitFor();
    assert.match(
      await p.locator("#agent-validation").innerText(),
      /RobotAck=true/,
    );
    await p.locator("#agent-attach").click();
    await p
      .locator("#agent-feedback")
      .filter({ hasText: "已保存到当前工单" })
      .waitFor();
    const download = p.waitForEvent("download");
    await p.locator("#agent-export").click();
    const file = await download;
    const job = JSON.parse(await fs.readFile(await file.path(), "utf8"));
    assert.equal(job.result.repair.action.status, "verified");
    assert.ok(job.result.sources.some((s) => s.kind === "vision"));
    await p.locator("#agent-rollback").click();
    await p
      .locator("#agent-validation")
      .filter({ hasText: "已恢复执行前备份" })
      .waitFor();
    await p.reload();
    await p
      .locator("#agent-validation")
      .filter({ hasText: "已恢复执行前备份" })
      .waitFor();
    assert.match(await p.locator("#agent-summary").innerText(), /综合/);
  });
});
test("operator and PLC conflict blocks repair with visible explanation", async () => {
  await reset();
  await withPage(async (p) => {
    await p.locator("#agent-gate").selectOption("open");
    await diagnose(p);
    assert.match(await p.locator("#agent-conflicts").innerText(), /不一致/);
    assert.equal(await p.locator("#agent-approve").isDisabled(), true);
    assert.match(await p.locator("#agent-repair-note").innerText(), /安全门/);
  });
});
test("unreviewed image blocks repair and field changes require new diagnosis", async () => {
  await reset();
  await withPage(async (p) => {
    await p.locator("#agent-demo").click();
    await p.waitForFunction(
      () => !document.querySelector("#agent-demo").disabled,
    );
    await diagnose(p);
    assert.match(await p.locator("#agent-repair-note").innerText(), /影像未经/);
    assert.equal(await p.locator("#agent-execute").isDisabled(), true);
    await p.locator("#agent-reviewed").check();
    await diagnose(p);
    await p
      .locator("#agent-description")
      .fill("现场描述已经变化，需重新汇集证据");
    assert.match(
      await p.locator("#agent-repair-note").innerText(),
      /输入已变化/,
    );
    assert.equal(await p.locator("#agent-approve").isDisabled(), true);
  });
});
test("camera captures actual browser frame and releases stream on capture and navigation", async () => {
  await withPage(async (p) => {
    await p.locator("#agent-open-camera").click();
    await p.waitForFunction(
      () => !document.querySelector("#agent-capture").disabled,
    );
    await p.locator("#agent-capture").click();
    await p.locator("#agent-pending").waitFor({ state: "visible" });
    assert.match(
      await p.locator("#agent-pending-note").innerText(),
      /尚未检测/,
    );
    assert.equal(
      await p.locator("#agent-video").evaluate((v) => v.srcObject),
      null,
    );
    await p.locator("#agent-open-camera").click();
    await p.waitForFunction(
      () => !document.querySelector("#agent-capture").disabled,
    );
    await p.locator('[data-view="plc"]').click();
    assert.equal(
      await p.locator("#agent-video").evaluate((v) => v.srcObject),
      null,
    );
  });
});
test("mobile unified workspace fits viewport", async () => {
  await reset("quality");
  await withPage(async (p) => {
    await diagnose(p);
    assert.equal(
      await p.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      true,
    );
    assert.match(await p.locator("#agent-candidates").innerText(), /质量异常/);
    await p.screenshot({
      path: path.join(root, ".runs/agent-mobile.png"),
      fullPage: true,
    });
  }, 390);
});

test("default entry opens the unified workspace", async () => {
  const page = await browser.newPage();
  try {
    await page.goto(base + "/");
    await page.waitForFunction(() => location.hash === "#agent");
    assert.equal(await page.locator('[data-page="agent"]').isVisible(), true);
  } finally {
    await page.close();
  }
});

test("new camera detection is reviewed only after actual YOLO results are visible", async (t) => {
  try {
    await fs.access(path.join(root, "data/models/yolo11n.pt"));
  } catch {
    t.skip("Local YOLO weights unavailable");
    return;
  }
  await reset();
  await withPage(async (p) => {
    await p.locator("#agent-open-camera").click();
    await p.waitForFunction(
      () => !document.querySelector("#agent-capture").disabled,
    );
    await p.locator("#agent-capture").click();
    await p.locator("#agent-pending").waitFor({ state: "visible" });
    assert.equal(await p.locator("#agent-reviewed").isDisabled(), true);
    const response = p.waitForResponse(
      (r) =>
        r.url().includes("/api/vision/detect") &&
        r.request().method() === "POST",
      { timeout: 60000 },
    );
    await p.locator("#agent-detect-image").click();
    const result = await response;
    assert.equal(result.status(), 200, await result.text());
    const detection = await result.json();
    assert.equal(detection.mode, "yolo");
    assert.equal(detection.capture.source, "camera");
    assert.ok(detection.capture.device_label);
    await p.waitForFunction(
      () => !document.querySelector("#agent-run").disabled,
    );
    assert.equal(await p.locator("#agent-reviewed").isChecked(), false);
    await p.locator("#agent-reviewed").check();
    await p.locator("#agent-gate").selectOption("closed");
    await diagnose(p);
    assert.match(
      await p.locator("#agent-sources").innerText(),
      /YOLO 影像证据/,
    );
    assert.equal(await p.locator("#agent-approve").isDisabled(), false);
  });
});
