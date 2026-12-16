// Used for the package-ledger demo: PLAYWRIGHT_DIR=<node_modules with playwright> node probes/record_page.mjs
//   "http://localhost:5180/packages/?cameras=photo-hero,sweep-view" <out_dir> <out_dir>/STOP
// with package-buddy's webapp dev server on :5180 (webapp/.env.local holds the machine key; never the URL).
// Record the packages app page as a video (headless Chromium, Playwright recordVideo).
// Usage: node record_app.mjs <url> <out_dir> <stop_file> [max_seconds]
// Records until <stop_file> exists (the scenario driver touches it), then closes the page.
const { chromium } = (await import(process.env.PLAYWRIGHT_DIR + '/playwright/index.mjs'));
import fs from 'node:fs';

const [url, outDir, stopFile, maxS = '3600'] = process.argv.slice(2);
const W = Number(process.env.REC_W || 1920), H = Number(process.env.REC_H || 1080);
const browser = await chromium.launch({ args: ['--autoplay-policy=no-user-gesture-required'] });
const ctx = await browser.newContext({ viewport: { width: W, height: H }, recordVideo: { dir: outDir, size: { width: W, height: H } },
                                       colorScheme: 'light' });
const page = await ctx.newPage();
page.on('console', (m) => { if (m.type() === 'error') console.log('page error:', m.text().slice(0, 200)); });
await page.goto(url);
const t0 = Date.now();
while (!fs.existsSync(stopFile) && Date.now() - t0 < Number(maxS) * 1000) {
  await page.waitForTimeout(1000);
}
await page.screenshot({ path: outDir + '/last.png' });
const video = page.video();
await ctx.close();
console.log('video:', await video.path());
await browser.close();
