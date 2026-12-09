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
  temp = await fs.mkdtemp(path.join(os.tmpdir(), "robot-security-test-"));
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
  const provisionCode = "from src.workbench.app import connection; from src.workbench.security import provision; provision(connection, 'alice', 'browser-test-password', 'engineer'); provision(connection, 'reader', 'browser-test-password', 'viewer')";
  await new Promise((resolve, reject) => {
    const child = spawn(python, ["-c", provisionCode], {cwd:root, windowsHide:true, env:{...process.env,WORKBENCH_DATA_DIR:temp}, stdio:["ignore","ignore","pipe"]});
    let errors=""; child.stderr.on("data", d=>errors+=d); child.on("error", reject); child.on("close", code=>code===0?resolve():reject(new Error(errors)));
  });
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
      env: { ...process.env, WORKBENCH_DATA_DIR: temp, WORKBENCH_AUTH_ENABLED:"1", WORKBENCH_ENV:"development" },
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
  const deadline = Date.now() + 60000;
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
    path.basename(temp).startsWith("robot-security-test-")
  ) {
    await fs.rm(temp, {
      recursive: true,
      force: true,
      maxRetries: 15,
      retryDelay: 200,
    });
  }
});


async function signIn(page, username) {
  await page.goto(base + "/#agent");
  await page.locator('[name="username"]').fill(username);
  await page.locator('[name="password"]').fill("browser-test-password");
  await page.getByRole("button", {name:"登录工作台",exact:true}).click();
  await page.locator('.security-overlay').waitFor({state:'detached'});
  await page.waitForFunction(()=>!document.querySelector('#agent-run').disabled);
}

test("named login, diagnosis, audit export and logout work in the browser", async () => {
  const context=await browser.newContext(); const page=await context.newPage();
  const errors=[]; page.on('pageerror', e=>errors.push(e.message));
  try {
    await signIn(page,"alice");
    await page.getByRole('button',{name:'运行统一诊断'}).click();
    await page.waitForFunction(()=>document.querySelector('#agent-job-status').textContent==='报告已生成');
    const download=page.waitForEvent('download');
    await page.getByRole('button',{name:'审计记录',exact:true}).click();
    assert.equal((await download).suggestedFilename(),'maintenance-audit.json');
    assert.equal(await page.evaluate(()=>Object.keys(localStorage).some(x=>/token|csrf|session/i.test(x))),false);
    await page.getByRole('button',{name:'退出',exact:true}).click();
    await page.locator('[name="username"]').waitFor();
    assert.equal((await context.request.get(base+'/api/bootstrap')).status(),401);
    assert.deepEqual(errors,[]);
  } finally {await context.close();}
});

test("read-only login cannot bypass mutation permission from the UI", async () => {
  const context=await browser.newContext({viewport:{width:390,height:844}});
  const page=await context.newPage();
  try {
    await signIn(page,'reader');
    assert.equal(await page.getByRole('button',{name:'审批修复',exact:true}).count(),0);
    const result=await page.evaluate(async ()=>{
      const response=await fetch('/api/orders/WO-DEMO-014/observations',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:'forbidden-ui',text:'test'})});
      return {status:response.status,body:await response.json()};
    });
    assert.equal(result.status,403); assert.match(result.body.detail,/只读/);
  } finally {await context.close();}
});
