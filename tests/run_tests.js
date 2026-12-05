// Headless checks for the timer. Usage:
//   python3 -m http.server 8765 &   (from the repo root)
//   node tests/run_tests.js [--shots]
// Uses a fake Xbox controller (navigator.getGamepads mock) and Playwright's fake clock,
// plus one real-time pause/resume accuracy check.
const { chromium } = require("playwright");
const path = require("path");
const fs = require("fs");

const URL = process.env.URL || "http://127.0.0.1:8765/index.html";
const SHOTS = process.argv.includes("--shots");
const shotDir = path.join(__dirname, "..", "screenshots");
if (SHOTS) fs.mkdirSync(shotDir, { recursive: true });

let failures = 0;
const ok = (cond, msg) => { console.log(`${cond ? "PASS" : "FAIL"}  ${msg}`); if (!cond) failures++; };

const INIT = () => {
  // Fake standard-mapping controller that only "appears" after the first button press, like Safari.
  const mk = () => ({ pressed: false, touched: false, value: 0 });
  window.__pad = { index: 0, id: "Xbox Wireless Controller (STANDARD GAMEPAD)", mapping: "standard", connected: true,
                   buttons: Array.from({ length: 17 }, mk), axes: [0, 0, 0, 0], timestamp: 0 };
  window.__padVisible = false;
  navigator.getGamepads = () => [window.__padVisible ? window.__pad : null];
  // Count every sound source created, so we can prove nothing plays except the buzzer.
  window.__osc = 0;
  const AC = window.AudioContext || window.webkitAudioContext;
  const orig = AC.prototype.createOscillator;
  AC.prototype.createOscillator = function () { window.__osc++; return orig.call(this); };
};

async function newPage(browser, viewport, fakeClock) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: SHOTS ? 2 : 1, hasTouch: false });
  const page = await ctx.newPage();
  await page.addInitScript(INIT);
  if (fakeClock) await page.clock.install();
  await page.goto(URL);
  return { ctx, page };
}

const st = (page) => page.evaluate(() => ({
  phase: __timer.phase, rem: __timer.remaining(), img: __timer.image, buzzing: __timer.buzzing,
  osc: window.__osc, buzz: window.__buzzCount || 0, text: document.getElementById("time").textContent,
  pad: document.getElementById("pad").textContent, arm: document.getElementById("arm").hidden,
}));

async function tapButton(page, i, clockStep) {
  await page.evaluate((i) => { __padVisible = true; __pad.buttons[i].pressed = true; __pad.buttons[i].value = 1; }, i);
  await clockStep(80);
  await page.evaluate((i) => { __pad.buttons[i].pressed = false; __pad.buttons[i].value = 0; }, i);
  await clockStep(80);
}

(async () => {
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required"] });

  // ---------------- Fake-clock run: transitions, buzzer, controller ----------------
  {
    const { ctx, page } = await newPage(browser, { width: 393, height: 852 }, true);
    const run = (ms) => page.clock.runFor(ms);
    await run(100);
    let s = await st(page);
    ok(!s.arm, "tap-to-start overlay shown on load");
    ok(s.pad === "Press any button on the controller", `pad status before first press: "${s.pad}"`);
    if (SHOTS) await page.screenshot({ path: `${shotDir}/0-tap-to-start.png` });
    await page.click("#arm");
    await run(100);
    s = await st(page);
    ok(s.arm, "overlay hidden after tap");
    ok(s.phase === "idle" && s.img === "ready" && s.text === "40.0", `idle: ready image, 40.0 (${s.text})`);
    if (SHOTS) await page.screenshot({ path: `${shotDir}/1-ready.png` });

    // A starts. (First press also makes the pad visible; it must not double-fire.)
    await page.evaluate(() => { __padVisible = true; });
    await run(50);
    s = await st(page);
    ok(s.pad === "Controller connected", `pad status after press: "${s.pad}"`);
    await tapButton(page, 0, run);
    s = await st(page);
    ok(s.phase === "running" && s.img === "running", `A starts: ${s.phase}/${s.img}`);

    // Holding A must trigger once, not repeatedly.
    await page.evaluate(() => { __pad.buttons[0].pressed = true; });
    await run(600);
    s = await st(page);
    ok(s.phase === "paused", `A pressed (held) -> paused once: ${s.phase}`);
    await page.evaluate(() => { __pad.buttons[0].pressed = false; });
    await run(100);
    s = await st(page);
    ok(s.phase === "paused", `still paused after release: ${s.phase}`);
    const remPaused = s.rem;
    await run(5000);
    s = await st(page);
    ok(Math.abs(s.rem - remPaused) < 1e-9, `paused 5s: time frozen (${remPaused.toFixed(3)} -> ${s.rem.toFixed(3)})`);
    await tapButton(page, 0, run); // resume
    s = await st(page);
    ok(s.phase === "running", "A resumes");

    // Go to just before halfway
    const toRem = async (target) => { const r = (await st(page)).rem; await run(Math.round((r - target) * 1000)); };
    await toRem(20.3);
    s = await st(page);
    ok(s.img === "running", `20.3s left: still running image (${s.img}, ${s.text})`);
    if (SHOTS) await page.screenshot({ path: `${shotDir}/2-running.png` });
    await toRem(19.9);
    s = await st(page);
    ok(s.img === "halfway", `19.9s left: halfway image (${s.img})`);
    if (SHOTS) await page.screenshot({ path: `${shotDir}/3-halfway.png` });
    await toRem(5.2);
    s = await st(page);
    ok(s.img === "halfway", `5.2s left: still halfway (${s.img})`);
    await toRem(4.8);
    s = await st(page);
    ok(s.img === "final5", `4.8s left: final5 image (${s.img})`);
    if (SHOTS) await page.screenshot({ path: `${shotDir}/4-final5.png` });
    ok(s.osc === 0 && s.buzz === 0, `no sound at all before 0 (oscillators=${s.osc})`);
    await toRem(0.15);
    s = await st(page);
    ok(s.osc === 0 && !s.buzzing, "no sound at 0.15s left");
    await run(300);
    s = await st(page);
    ok(s.phase === "done" && s.img === "timesup" && s.text === "0.0", `0: done, timesup image, 0.0 (${s.text})`);
    ok(s.buzzing && s.buzz === 1 && s.osc > 0, `buzzer fired exactly once at 0 (buzzCount=${s.buzz})`);
    ok(await page.evaluate(() => document.body.classList.contains("buzzing")), "screen flash on during buzzer");
    if (SHOTS) await page.screenshot({ path: `${shotDir}/5-timesup.png` });

    // B silences + resets
    await tapButton(page, 1, run);
    s = await st(page);
    ok(!s.buzzing && s.phase === "idle" && s.text === "40.0" && s.img === "ready", `B silences buzzer and resets to 40.0 (${s.text})`);
    ok(!(await page.evaluate(() => document.body.classList.contains("buzzing"))), "flash off after B");
    const oscAfterB = s.osc;

    // Run out again; buzzer auto-stops after ~3s
    await tapButton(page, 0, run);
    await run(40500);
    s = await st(page);
    ok(s.buzzing && s.buzz === 2, "second round buzzes at 0");
    await run(3300);
    s = await st(page);
    ok(!s.buzzing, "buzzer stops by itself after ~3s");

    // Run out again; A silences and starts a new round
    await tapButton(page, 1, run);
    await tapButton(page, 0, run);
    await run(40500);
    s = await st(page);
    ok(s.buzzing && s.buzz === 3, "third round buzzes at 0");
    await tapButton(page, 0, run);
    s = await st(page);
    ok(!s.buzzing && s.phase === "running" && s.rem > 39.5, `A at 0 silences and starts a new round (rem=${s.rem.toFixed(2)})`);
    const oscNow = s.osc;
    await run(30000);
    s = await st(page);
    ok(s.osc === oscNow && s.buzz === 3, "no sound during the rest of the round");

    // Keyboard fallback
    await page.keyboard.press("KeyR");
    await run(50);
    s = await st(page);
    ok(s.phase === "idle" && s.text === "40.0", "keyboard R = reset");
    await page.keyboard.press("Space");
    await run(1000);
    s = await st(page);
    ok(s.phase === "running", "keyboard Space = start");
    await page.keyboard.press("Space");
    await run(50);
    s = await st(page);
    ok(s.phase === "paused", "keyboard Space = pause");

    // Layout: no scroll
    const scroll = await page.evaluate(() => [document.documentElement.scrollHeight, innerHeight, document.documentElement.scrollWidth, innerWidth]);
    ok(scroll[0] <= scroll[1] && scroll[2] <= scroll[3], `no overflow in portrait (${scroll})`);
    await ctx.close();
  }

  // ---------------- Real-time pause/resume accuracy ----------------
  {
    const { ctx, page } = await newPage(browser, { width: 393, height: 852 }, false);
    await page.click("#arm");
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    // measure running time inside the page with Date.now() at each press (independent clock)
    const press = () => page.evaluate(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { code: "Space" }));
      return Date.now();
    });
    const t1 = await press(); await sleep(2000);
    const t2 = await press(); await sleep(1500);
    const t3 = await press(); await sleep(2500);
    const t4 = await press(); await sleep(1000);
    const t5 = await press(); await sleep(1200);
    const t6 = await press();
    const ran = ((t2 - t1) + (t4 - t3) + (t6 - t5)) / 1000;
    const rem = await page.evaluate(() => __timer.remaining());
    const err = Math.abs((40 - rem) - ran);
    ok(err < 0.1, `real-time: ran ${ran.toFixed(3)}s across 3 pauses, timer says ${(40 - rem).toFixed(3)}s (error ${(err * 1000).toFixed(1)} ms)`);
    await ctx.close();
  }

  // ---------------- Landscape screenshots / overflow ----------------
  for (const [w, h, name] of [[393, 852, "iphone-portrait"], [852, 393, "iphone-landscape"]]) {
    const { ctx, page } = await newPage(browser, { width: w, height: h }, true);
    await page.click("#arm");
    await page.evaluate(() => { __padVisible = true; });
    await page.keyboard.press("Space");
    await page.clock.runFor(27600);   // ~12.4s left -> halfway
    const scroll = await page.evaluate(() => [document.documentElement.scrollHeight, innerHeight, document.documentElement.scrollWidth, innerWidth]);
    ok(scroll[0] <= scroll[1] && scroll[2] <= scroll[3], `${name}: no overflow (${scroll})`);
    const box = await page.evaluate(() => { const r = document.getElementById("time").getBoundingClientRect(); return [r.left, r.right, r.top, r.bottom]; });
    ok(box[0] >= 0 && box[1] <= w && box[2] >= 0 && box[3] <= h, `${name}: countdown fully on screen`);
    if (SHOTS) await page.screenshot({ path: `${shotDir}/${name}.png` });
    await ctx.close();
  }

  await browser.close();
  console.log(failures ? `\n${failures} FAILED` : "\nALL PASSED");
  process.exit(failures ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
