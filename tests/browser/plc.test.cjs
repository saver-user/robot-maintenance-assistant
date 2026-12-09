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
  temp = await fs.mkdtemp(path.join(os.tmpdir(), "robot-plc-test-"));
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
    path.basename(temp).startsWith("robot-plc-test-")
  ) {
    await fs.rm(temp, {
      recursive: true,
      force: true,
      maxRetries: 15,
      retryDelay: 200,
    });
  }
});

async function getState() {
  return (await fetch(base + "/api/plc/state")).json();
}
async function post(route, body) {
  const response = await fetch(base + route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  assert.equal(response.status, 200, await response.clone().text());
  return response.json();
}
async function scenario(name) {
  const state = await getState();
  return post("/api/plc/scenario", {
    scenario: name,
    expected_revision: state.plant.revision,
  });
}
async function withPage(run, width = 1440, installClock = false) {
  const context = await browser.newContext({
    viewport: { width, height: 1100 },
  });
  const page = await context.newPage();
  if (installClock) await page.clock.install({ time: Date.now() });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  try {
    await page.goto(base + "/#plc");
    await page.waitForFunction(
      () => !document.querySelector("#plc-diagnose").disabled,
    );
    await run(page);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}
async function diagnose(page) {
  const response = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/plc/diagnose") && r.request().method() === "POST",
  );
  await page.locator("#plc-diagnose").click();
  assert.equal((await response).status(), 200);
  await page.waitForFunction(
    () => !document.querySelector("#plc-diagnose").disabled,
  );
}
async function selectScenario(page, name) {
  await page.locator("#plc-scenario").selectOption(name);
  await page.locator("#plc-inject").click();
  await page.waitForFunction(
    () => !document.querySelector("#plc-diagnose").disabled,
  );
  await diagnose(page);
}

test("PLC mapping repair reads back, links to work order, exports and rolls back", async () => {
  await scenario("mapping");
  await withPage(async (page) => {
    await diagnose(page);
    assert.match(
      await page.locator("#plc-findings").innerText(),
      /机器人就绪点位映射错误/,
    );
    assert.match(await page.locator("#plc-plan").innerText(), /101/);
    assert.equal(await page.locator("#plc-execute").isDisabled(), true);
    await page.screenshot({
      path: path.join(root, ".runs/plc-diagnosis-desktop.png"),
      fullPage: true,
    });
    await page.locator("#plc-approve").check();
    await page.locator("#plc-execute").click();
    await page
      .locator("#plc-validation")
      .filter({ hasText: "回读验证" })
      .waitFor();
    assert.match(
      await page.locator("#plc-validation").innerText(),
      /RobotAck=true/,
    );
    assert.match(await page.locator("#plc-topology").innerText(), /握手应答/);
    assert.equal((await getState()).plant.config.ready_register, 100);
    await page.screenshot({
      path: path.join(root, ".runs/plc-repaired-desktop.png"),
      fullPage: true,
    });
    await diagnose(page);
    assert.match(await page.locator("#plc-findings").innerText(), /未发现异常/);
    await page.locator("#plc-attach").click();
    await page
      .locator("#plc-message")
      .filter({ hasText: "已关联当前工单" })
      .waitFor();
    const bootstrap = await (await fetch(base + "/api/bootstrap")).json();
    assert.ok(
      bootstrap.observations.some((o) => o.text.includes("PLC 软件仿真诊断")),
    );
    const download = page.waitForEvent("download");
    await page.locator("#plc-export").click();
    const file = await download;
    const payload = JSON.parse(await fs.readFile(await file.path(), "utf8"));
    assert.equal(payload.connected_to_hardware, false);
    assert.equal(payload.actions[0].status, "verified");
    await page.locator("[data-plc-rollback]").first().click();
    await page
      .locator("#plc-message")
      .filter({ hasText: "已恢复执行前" })
      .waitFor();
    assert.equal((await getState()).plant.config.ready_register, 101);
    await page.reload();
    await page.waitForFunction(
      () => !document.querySelector("#plc-diagnose").disabled,
    );
    assert.match(
      await page.locator("#plc-audit").innerText(),
      /已恢复执行前配置/,
    );
  });
});

test("manual-only faults and bad quality never offer automatic repair", async () => {
  await withPage(async (page) => {
    for (const [scenario, code] of [
      ["safety", "SAFETY_OPEN"],
      ["quality", "DATA_QUALITY"],
      ["io_offline", "IO_OFFLINE"],
      ["heartbeat", "HEARTBEAT_FROZEN"],
      ["handshake", "HANDSHAKE_TIMEOUT"],
    ]) {
      await selectScenario(page, scenario);
      assert.match(
        await page.locator("#plc-findings").innerText(),
        new RegExp(code),
      );
      assert.equal(await page.locator("#plc-approve").isDisabled(), true);
      assert.equal(await page.locator("#plc-execute").isDisabled(), true);
      if (scenario === "quality")
        assert.match(
          await page.locator("#plc-topology").innerText(),
          /应答未知/,
        );
    }
  });
});

test("outdated browser plan rejects execution and refreshes the state", async () => {
  await scenario("mapping");
  await withPage(async (page) => {
    await diagnose(page);
    await scenario("safety"); // Another operator changes the twin after the plan was reviewed.
    await page.locator("#plc-approve").check();
    await page.locator("#plc-execute").click();
    await page
      .locator("#plc-message.error")
      .filter({ hasText: "状态已变化" })
      .waitFor();
    await page.waitForFunction(
      () => !document.querySelector("#plc-diagnose").disabled,
    );
    assert.equal(await page.locator("#plc-execute").isDisabled(), true);
    assert.equal(await page.locator("#plc-scenario").inputValue(), "safety");
    assert.equal((await getState()).plant.safety_closed, false);
  });
});

test("watchdog repair works on mobile without horizontal page overflow", async () => {
  await scenario("watchdog");
  await withPage(async (page) => {
    await diagnose(page);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    assert.equal(overflow, false);
    await page.screenshot({
      path: path.join(root, ".runs/plc-mobile.png"),
      fullPage: true,
    });
    await page.locator("#plc-approve").check();
    await page.locator("#plc-execute").click();
    await page
      .locator("#plc-validation")
      .filter({ hasText: "回读验证" })
      .waitFor();
    assert.equal((await getState()).plant.config.heartbeat_timeout_ms, 1000);
  }, 390);
});

test("diagnosis feedback is visible beside controls and explains unchanged results", async () => {
  await scenario("mapping");
  await withPage(async (page) => {
    await diagnose(page);
    const first = await page.locator("#plc-outcome").innerText();
    assert.match(first, /诊断完成/);
    assert.match(
      await page.locator("#plc-execute-hint").innerText(),
      /勾选上方核对框/,
    );
    await diagnose(page);
    assert.notEqual(await page.locator("#plc-outcome").innerText(), first);
    assert.match(
      await page.locator("#plc-action-feedback").innerText(),
      /结论与上次相同/,
    );
    await page.locator("#plc-scenario").selectOption("safety");
    assert.match(await page.locator("#plc-diagnose").innerText(), /载入并诊断/);
    assert.match(
      await page.locator("#plc-scenario-description").innerText(),
      /尚未载入/,
    );
    await diagnose(page);
    assert.equal((await getState()).plant.scenario, "safety");
    assert.match(
      await page.locator("#plc-findings").innerText(),
      /SAFETY_OPEN/,
    );
    await page.screenshot({
      path: path.join(root, ".runs/plc-feedback-desktop.png"),
      fullPage: true,
    });
  });
});

test("expired repair explains the lock and a fresh diagnosis re-enables review", async () => {
  await scenario("mapping");
  await withPage(
    async (page) => {
      await diagnose(page);
      const original = await page.evaluate(() => Date.now());
      await page.clock.fastForward(301000);
      assert.match(
        await page.locator("#plc-execute-hint").innerText(),
        /超过 5 分钟/,
      );
      assert.equal(await page.locator("#plc-approve").isDisabled(), true);
      await page.clock.setSystemTime(original);
      await diagnose(page);
      assert.equal(await page.locator("#plc-approve").isDisabled(), false);
      await page.locator("#plc-approve").check();
      assert.equal(await page.locator("#plc-execute").isDisabled(), false);
    },
    1440,
    true,
  );
});
