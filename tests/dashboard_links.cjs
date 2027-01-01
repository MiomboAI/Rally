// Optional browser check. Use an existing Playwright and Chromium installation.
// Start "rally dashboard --demo --port 0" and pass its loopback URL as the only argument.
const assert = require("node:assert/strict");
const {chromium} = require("playwright");

async function check(browser, base) {
  const page = await browser.newPage({viewport:{width:375,height:812},isMobile:true,hasTouch:true});
  page.setDefaultTimeout(5000);
  const response = await page.request.get(base+"api/all", {
    headers:{"X-Rally-Dashboard":"1"},maxRedirects:0
  });
  assert.equal(response.status(),200);
  const demo = await response.json();
  assert.equal(demo.demo,true,"Use a local demo only");
  const running = demo.tasks.find(t=>t.state==="running");
  const queued = demo.tasks.find(t=>t.state==="queued");
  const ended = demo.tasks.find(t=>t.state==="succeeded");
  const errors = [], writes = [], lookups = [], connections = [], frames = [];
  page.on("pageerror",e=>errors.push(e));
  page.on("request",r=>{
    if (r.method()!=="GET") writes.push(r.url());
    if (r.headers()["x-rally-task"]) lookups.push(r.headers()["x-rally-task"]);
  });
  page.on("websocket",socket=>{
    connections.push(socket.url());
    socket.on("framesent",e=>frames.push(e.payload));
  });
  const visit = async (fragment,selector) => {
    await page.goto(base+"#"+fragment);
    await page.locator(selector).first().waitFor();
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  };
  const unavailable = async (id,text) => {
    await visit("terminal/"+id,"#detail[open]");
    await page.locator("#detail-content").getByText(text).first().waitFor();
    assert.equal(await page.locator("#open-terminal").count(),0);
  };

  await visit("inventory/skills",'[data-kind=skill][aria-pressed=true]');
  await page.locator("#inv-grid [data-item]").first().click();
  await page.locator("#inv-drawer [data-operation]").first().click();
  await page.locator("#inv-check").click();
  await page.locator("#inv-apply").waitFor();
  await visit("inventory/mcp",'[data-kind=mcp][aria-pressed=true]');
  assert.equal(await page.locator("#inv-drawer").isVisible(),false);
  assert.match(await page.locator("#inv-review").textContent(),/\(1\)/);
  await page.locator("[data-kind=skill]").click();
  assert.equal(page.url(),base+"#inventory/skills");
  await visit("tasks",".task-row");
  for (const [state,expected] of [["waiting_for_input","rally inbox"],["result_ready","rally result"],
                                  ["possibly_stalled","Session activity"]]) {
    const filter = page.locator('[data-signal="'+state+'"]');
    await filter.click();
    assert.equal(await page.locator(".task-row").count(),1);
    await page.locator(".task-row .name").click();
    await page.locator("#detail[open]").waitFor();
    assert.ok((await page.locator("#detail-content").innerText()).includes(expected));
    await page.locator("#close").click();
    await filter.click();
  }
  await page.selectOption("#state","running");
  assert.equal(await page.locator(".task-row").count(),demo.tasks.filter(t=>t.state==="running").length);
  await page.selectOption("#state","");
  await page.locator("[data-history=all]").click();
  await page.locator("#search").fill("no-match");
  await visit("activity",".task-row");
  assert.equal(await page.locator("#search").inputValue(),"");
  assert.equal(await page.locator("[data-history=active]").getAttribute("aria-pressed"),"true");

  for (const suffix of ["bad",running.id.toUpperCase(),running.id+"/enter",running.id+"?input=x"]) {
    await visit("terminal/"+suffix,"#stats .metric");
    assert.equal(await page.locator("#detail").isVisible(),false);
  }
  assert.deepEqual(lookups,[]);
  await unavailable(queued.id,/only while this task is running/);
  await unavailable(ended.id,/task has ended/);
  await unavailable("f".repeat(32),/No task with this ID/);
  assert.deepEqual(lookups,[ended.id,"f".repeat(32)]);

  for (const [type,message] of [
    ["stale",/Wait for a current task/],
    ["ambiguous",/single worker/],
    ["denied",/Local dashboards show task details only/]
  ]) {
    await visit("activity",".task-row");
    await page.route("**/api/active",async route=>{
      const response = await route.fetch();
      const json = await response.json();
      const task = json.tasks.find(t=>t.id===running.id);
      if (type==="stale") task.stale_at = json.at;
      if (type==="ambiguous") json.tasks.push({...task});
      if (type==="denied") json.demo = false;
      await route.fulfill({response,json,headers:{...response.headers(),"x-rally-terminals":"0"}});
    });
    await unavailable(running.id,message);
    await page.unroute("**/api/active");
  }

  await visit("inventory/mcp","#inv-grid table");
  await visit("terminal/"+running.id,"#detail #open-terminal");
  assert.equal(await page.locator("#detail .id-line").textContent(),running.id);
  assert.deepEqual(connections,[]);
  assert.deepEqual(writes,[]);
  await page.locator("#open-terminal").click();
  await page.locator("#terminal[data-state=live]").waitFor();
  assert.equal(connections.length,1);
  const {task,machine,generation} = JSON.parse(frames[0]);
  assert.deepEqual([task,machine,generation],[running.id,running.machine,running.generation]);
  await page.locator("#term-close").click();
  await page.locator("#close").click();
  await page.waitForURL(base+"#activity");
  assert.deepEqual(errors,[]);
  assert.deepEqual(writes,[]);
}

async function main() {
  const base = process.argv[2];
  assert.match(base,/^http:\/\/(?:localhost|127\.0\.0\.1):\d+\/$/);
  const browser = await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH});
  try {
    await check(browser,base);
    console.log("PASS · mobile activity, inventory, task eligibility and explicit terminal attachment");
  } finally {
    await browser.close();
  }
}

main().catch(error=>{console.error(error);process.exitCode=1;});
