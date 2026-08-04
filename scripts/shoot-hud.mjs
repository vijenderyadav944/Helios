/**
 * Capture the HUD for the README.
 *
 * Needs both halves running: `helios serve` on 127.0.0.1:8787 and the HUD dev
 * server on :5173. WebGL runs on SwiftShader, so the sun is slower than on a
 * real GPU but renders the same.
 *
 *   node scripts/shoot-hud.mjs [--url http://localhost:5173]
 */

import { existsSync, mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";

// puppeteer-core is a dev dependency of the HUD, which is where it belongs —
// this script is repo-root tooling, so it reaches into that workspace.
const require = createRequire(
  new URL("../apps/desktop/package.json", import.meta.url)
);
const puppeteer = require("puppeteer-core");

const args = Object.fromEntries(
  process.argv.slice(2).reduce((acc, arg, i, all) => {
    if (arg.startsWith("--")) acc.push([arg.slice(2), all[i + 1]]);
    return acc;
  }, [])
);

const TARGET = args.url ?? "http://localhost:5173";
const OUT = resolve(args.out ?? "docs/screenshots");
const WIDTH = Number(args.width ?? 1600);
const HEIGHT = Number(args.height ?? 1000);

const CHROMIUM = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
  `${process.env.LOCALAPPDATA}\\Google\\Chrome\\Application\\chrome.exe`,
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "/usr/bin/google-chrome",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].find((p) => p && existsSync(p));

if (!CHROMIUM) {
  console.error("No Chrome or Edge found. Pass --browser <path>.");
  process.exit(1);
}

mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = await puppeteer.launch({
  executablePath: args.browser ?? CHROMIUM,
  headless: true,
  args: [
    "--enable-unsafe-swiftshader",
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--hide-scrollbars",
    "--force-color-profile=srgb",
    `--window-size=${WIDTH},${HEIGHT}`,
  ],
  defaultViewport: { width: WIDTH, height: HEIGHT, deviceScaleFactor: 1 },
});

async function shoot(page, name) {
  await page.screenshot({ path: join(OUT, `${name}.png`) });
  console.log(`  ${name}.png`);
}

try {
  const page = await browser.newPage();
  page.on("pageerror", (e) => console.error("  page error:", e.message));

  console.log(`Loading ${TARGET} at ${WIDTH}x${HEIGHT} …`);
  await page.goto(TARGET, { waitUntil: "networkidle2", timeout: 90000 });
  await sleep(12000); // let the star build and the first telemetry arrive

  console.log("Capturing:");
  await shoot(page, "hud-01-corona");

  // Ctrl+O flips to the Orrery
  await page.keyboard.down("Control");
  await page.keyboard.press("KeyO");
  await page.keyboard.up("Control");
  await sleep(9000);
  await shoot(page, "hud-02-orrery");

  // Ctrl+K — the command palette
  await page.keyboard.down("Control");
  await page.keyboard.press("KeyK");
  await page.keyboard.up("Control");
  await sleep(2500);
  await shoot(page, "hud-03-palette");
  await page.keyboard.press("Escape");
  await sleep(1200);

  // Ctrl+M — the memory browser
  await page.keyboard.down("Control");
  await page.keyboard.press("KeyM");
  await page.keyboard.up("Control");
  await sleep(3000);
  await shoot(page, "hud-04-memory");
  await page.keyboard.press("Escape");
  await sleep(1200);

  // back to the Corona for a clean closing frame
  await page.keyboard.down("Control");
  await page.keyboard.press("KeyO");
  await page.keyboard.up("Control");
  await sleep(8000);
  await shoot(page, "hud-05-corona-wide");

  console.log(`\nWrote ${OUT}`);
} finally {
  await browser.close();
}
