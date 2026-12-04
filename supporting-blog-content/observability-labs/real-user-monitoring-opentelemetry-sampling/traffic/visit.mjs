// Scripted visitors for the real user monitoring lab.
// Each visitor gets a device/network profile and a path through the shop, and replays the
// same profile and path against every collection setup, so the three setups see the same traffic.
//
// Usage: node visit.mjs --minutes 360 --workers 6 [--targets full=http://localhost:8081,...] [--adblock]
import { chromium } from 'playwright';
import fs from 'node:fs';

const args = Object.fromEntries(process.argv.slice(2).reduce((a, v, i, arr) => {
  if (v.startsWith('--')) a.push([v.slice(2), arr[i + 1] && !arr[i + 1].startsWith('--') ? arr[i + 1] : true]);
  return a;
}, []));
const MINUTES = Number(args.minutes || 5);
const WORKERS = Number(args.workers || 2);
const TARGETS = (args.targets || 'full=http://localhost:8081,sampled=http://localhost:8082,lean=http://localhost:8083')
  .split(',').map((s) => { const [name, url] = s.split('='); return { name, url }; });
const LOG = args.log || 'visits.ndjson';
const ADBLOCK = Boolean(args.adblock);
// ms the browser stays open after leaving the last page, so the SDK can send that page's data.
// EDOT Browser 1.0 needs more than 1.5 s: at 1.5 s about 13% of log exports were cut off.
const LINGER = Number(args.linger || 5000);

// Device and network profiles. Latency is added per request by Chromium (CDP network emulation).
const PROFILES = [
  { name: 'desktop-fast', weight: 25, mobile: false, latency: 10, down: 50e6, up: 20e6, cpu: 1 },
  { name: 'desktop-cable', weight: 20, mobile: false, latency: 40, down: 8e6, up: 2e6, cpu: 1 },
  { name: 'mobile-4g', weight: 35, mobile: true, latency: 150, down: 4e6, up: 1.5e6, cpu: 4 },
  { name: 'mobile-slow', weight: 20, mobile: true, latency: 400, down: 1.2e6, up: 0.4e6, cpu: 6 },
];
const UAS = {
  desktop: [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36',
  ],
  mobile: [
    'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Mobile Safari/537.36',
    'Mozilla/5.0 (Linux; Android 13; SM-A536B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Mobile Safari/537.36',
  ],
};
const PRODUCTS = ['ethiopia-guji', 'colombia-huila', 'kenya-nyeri'];

// Small seeded PRNG so a visitor's choices are identical across setups.
function rng(seed) {
  let s = seed >>> 0;
  return () => { s = (s + 0x6d2b79f5) >>> 0; let t = s; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
function pick(r, weighted) {
  const total = weighted.reduce((s, w) => s + w.weight, 0);
  let x = r() * total;
  for (const w of weighted) { if ((x -= w.weight) < 0) return w; }
  return weighted.at(-1);
}

// A visitor plan: bounce (home only), browse (home + 1-2 products), buy (full checkout).
function plan(seed) {
  const r = rng(seed);
  const profile = pick(r, PROFILES);
  const ua = (profile.mobile ? UAS.mobile : UAS.desktop)[Math.floor(r() * 2)];
  const kind = pick(r, [{ k: 'bounce', weight: 35 }, { k: 'browse', weight: 40 }, { k: 'buy', weight: 25 }]).k;
  const products = [PRODUCTS[Math.floor(r() * 3)], PRODUCTS[Math.floor(r() * 3)]];
  const grindClicks = Math.floor(r() * 3);
  const thinkMs = () => 800 + Math.floor(r() * 2500);
  const thinks = Array.from({ length: 12 }, thinkMs);
  return { seed, profile, ua, kind, products, grindClicks, thinks };
}

let blocker = null;
async function getBlocker() {
  if (!blocker) {
    const { PlaywrightBlocker } = await import('@ghostery/adblocker-playwright');
    blocker = await PlaywrightBlocker.fromPrebuiltAdsAndTracking(fetch);
  }
  return blocker;
}

async function runVisit(browser, target, p) {
  const context = await browser.newContext({
    userAgent: p.ua,
    viewport: p.profile.mobile ? { width: 390, height: 844 } : { width: 1366, height: 768 },
    isMobile: p.profile.mobile,
    hasTouch: p.profile.mobile,
  });
  const page = await context.newPage();
  const blocked = [];
  if (ADBLOCK) {
    const b = await getBlocker();
    await b.enableBlockingInPage(page);
    b.on('request-blocked', (req) => blocked.push(req.url));
  }
  const cdp = await context.newCDPSession(page);
  // Keep client hints consistent with the user agent string (headless Chromium reports "HeadlessChrome").
  const v = /Chrome\/(\d+)/.exec(p.ua)[1];
  await cdp.send('Emulation.setUserAgentOverride', {
    userAgent: p.ua,
    userAgentMetadata: {
      brands: [{ brand: 'Google Chrome', version: v }, { brand: 'Chromium', version: v }, { brand: 'Not?A_Brand', version: '24' }],
      platform: p.ua.includes('Android') ? 'Android' : p.ua.includes('Windows') ? 'Windows' : 'macOS',
      platformVersion: '', architecture: '', model: '', mobile: p.profile.mobile,
    },
  });
  await cdp.send('Network.enable');
  await cdp.send('Network.emulateNetworkConditions', {
    offline: false, latency: p.profile.latency,
    downloadThroughput: p.profile.down / 8, uploadThroughput: p.profile.up / 8,
  });
  if (p.profile.cpu > 1) await cdp.send('Emulation.setCPUThrottlingRate', { rate: p.profile.cpu });

  const pages = [];
  let i = 0;
  const think = () => page.waitForTimeout(p.thinks[i++ % p.thinks.length]);
  const go = async (path) => {
    const res = await page.goto(target.url + path, { waitUntil: 'load', timeout: 60000 });
    pages.push({ path, status: res?.status() });
  };
  let outcome = 'ok';
  try {
    await go('/');
    await page.mouse.wheel(0, 400);
    await think();
    if (p.kind !== 'bounce') {
      const count = p.kind === 'buy' ? 1 : 1 + (p.seed % 2);
      for (let k = 0; k < count; k++) {
        await page.click(`[data-testid=open-${p.products[k]}]`);
        await page.waitForLoadState('load');
        pages.push({ path: `/product/${p.products[k]}`, status: 200 });
        for (let g = 0; g < p.grindClicks; g++) {
          await page.click(['[data-testid=grind-filter]', '[data-testid=grind-espresso]', '[data-testid=grind-whole]'][g]);
          await page.waitForTimeout(300);
        }
        await think();
        if (k + 1 < count) { await go('/'); await think(); }
      }
    }
    if (p.kind === 'buy') {
      await page.click('[data-testid=add-to-cart]');
      await page.waitForLoadState('load');
      pages.push({ path: '/cart', status: 200 });
      await think();
      await page.click('[data-testid=go-checkout]');
      await page.waitForLoadState('load');
      pages.push({ path: '/checkout', status: 200 });
      await page.fill('[data-testid=email]', `visitor${p.seed}@example.com`);
      await page.fill('[data-testid=card]', '4242424242424242');
      await page.waitForSelector('[data-testid=place-order]:not([disabled])', { timeout: 30000 });
      await page.click('[data-testid=place-order]');
      const r = await Promise.race([
        page.waitForURL(/\/order\//, { timeout: 30000 }).then(() => 'ordered'),
        page.waitForSelector('[data-testid=checkout-error]:not(:empty)', { timeout: 30000 }).then(() => 'payment_failed'),
      ]);
      if (r === 'ordered') { await page.waitForLoadState('load'); pages.push({ path: '/order', status: 200 }); }
      outcome = r;
      await think();
    }
  } catch (e) {
    outcome = `error: ${e.message.split('\n')[0].slice(0, 120)}`;
  }
  // Leave the site so the page fires pagehide and the SDK flushes LCP, CLS and INP.
  try { await page.goto('about:blank', { timeout: 10000 }); await page.waitForTimeout(LINGER); } catch {}
  await context.close();
  return { pages, outcome, blocked: [...new Set(blocked)] };
}

const browsers = new Set();
for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, async () => { await Promise.allSettled([...browsers].map((b) => b.close())); process.exit(130); });
}

async function worker(id, deadline, nextSeed) {
  const browser = await chromium.launch({ headless: true });
  browsers.add(browser);
  browser.on('disconnected', () => browsers.delete(browser));
  let n = 0;
  while (Date.now() < deadline) {
    const p = plan(nextSeed());
    for (const target of TARGETS) {
      const started = new Date().toISOString();
      let r;
      try { r = await runVisit(browser, target, p); } catch (e) { r = { pages: [], outcome: `fatal: ${e.message.slice(0, 120)}`, blocked: [] }; }
      fs.appendFileSync(LOG, JSON.stringify({ ts: started, worker: id, setup: target.name, seed: p.seed, profile: p.profile.name, kind: p.kind, page_views: r.pages.length, pages: r.pages, outcome: r.outcome, blocked: r.blocked }) + '\n');
    }
    if (++n % 25 === 0) { await browser.close().catch(() => {}); return worker(id, deadline, nextSeed); }
  }
  await browser.close();
}

const deadline = Date.now() + MINUTES * 60_000;
let seed = Number(args.seed || 1000);
const nextSeed = () => seed++;
console.log(`visitors: ${WORKERS} workers for ${MINUTES} min against ${TARGETS.map((t) => t.name).join(', ')}${ADBLOCK ? ' (ad blocker on)' : ''}`);
await Promise.all(Array.from({ length: WORKERS }, (_, i) => worker(i, deadline, nextSeed)));
console.log('done');
