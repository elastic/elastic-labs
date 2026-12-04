// Bean Box: a small coffee shop used as the target of the real user monitoring lab.
// Server-rendered pages with EDOT Browser loaded in <head>. RUM_MODE picks one of three
// collection setups so the same traffic can be replayed against each one.
// No dependencies besides the optional EDOT Node.js backend instrumentation. Node 22+.
'use strict';

const http = require('node:http');
const net = require('node:net');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const zlib = require('node:zlib');

const PORT = Number(process.env.PORT || 8080);
const GATEWAY_PORT = Number(process.env.GATEWAY_PORT || 7070);
const CHAOS_TOKEN = process.env.CHAOS_TOKEN || 'local-dev-token';
const RUM_MODE = process.env.RUM_MODE || 'full'; // full | sampled | lean | off
const RUM_SAMPLE_RATE = Number(process.env.RUM_SAMPLE_RATE || 0.1);
const SERVICE_NAME = process.env.RUM_SERVICE_NAME || `bean-box-web-${RUM_MODE}`;
const SERVICE_VERSION = process.env.SERVICE_VERSION || '1.4.0';
const RUM_PAGE_ATTR = process.env.RUM_PAGE_ATTR === '1'; // add the page template as a resource attribute
const STARTED_AT = new Date().toISOString();

// ---------- EDOT Browser configuration, one per collection setup ----------
// exportConfig.url must be absolute; the SDK appends "v1/traces" and "v1/logs" to it.
function rumConfig(template) {
  const resourceAttributes = { 'deployment.environment.name': 'lab' };
  if (RUM_PAGE_ATTR && template) resourceAttributes['app.page.template'] = template;
  const base = {
    serviceName: SERVICE_NAME,
    serviceVersion: SERVICE_VERSION,
    resourceAttributes,
    exportConfig: { url: '__ORIGIN__/otlp/' },
  };
  if (RUM_MODE === 'sampled') return { ...base, session: { sampleRate: RUM_SAMPLE_RATE } };
  if (RUM_MODE === 'lean') {
    return {
      ...base,
      // Keep navigation-timing, web-vitals and errors. EDOT Browser 1.0 turns on
      // document-load and long-animation-frame by default, so those are listed too.
      disableInstrumentations: [
        'fetch', 'xhr', 'user-action', 'resource-timing', 'navigation',
        'document-load', 'long-animation-frame',
      ],
    };
  }
  return base;
}

function rumHead(template) {
  if (RUM_MODE === 'off') return '';
  const cfg = JSON.stringify(rumConfig(template)).replace('"__ORIGIN__', 'location.origin+"');
  return `<script src="/static/elastic-otel-browser.min.js"></script>
<script>startBrowserSdk(${cfg});</script>`;
}

// Failure injection state. Changed through POST /__chaos.
const chaos = {
  page_error_rate: 0,   // probability that an HTML page returns a bare 502 (no RUM script), like a load balancer error page
  api_error_rate: 0.03, // probability that POST /api/orders returns 502 (payment provider hiccup)
  rum_script_down: false, // /static/elastic-otel-browser.min.js returns 404
  early_error: false,   // an inline script throws before EDOT Browser starts
  promo_reserved: false, // the fix: render the promo box up front so filling it in doesn't shift the page
};
const events = [];
function log(type, detail) {
  const e = { ts: new Date().toISOString(), type, ...detail };
  events.push(e);
  if (events.length > 5000) events.shift();
  if (type !== 'page') console.log(JSON.stringify(e));
}

const products = [
  { id: 'ethiopia-guji', name: 'Ethiopia Guji', price: 18.5, notes: 'Peach, jasmine, black tea' },
  { id: 'colombia-huila', name: 'Colombia Huila', price: 16.0, notes: 'Caramel, red apple, cocoa' },
  { id: 'kenya-nyeri', name: 'Kenya Nyeri', price: 21.0, notes: 'Blackcurrant, grapefruit' },
];
const orders = new Map();

// ---------- payment gateway (TCP) ----------
const gateway = net.createServer({ allowHalfOpen: true }, (sock) => {
  sock.setEncoding('utf8');
  let buf = '';
  sock.on('data', (chunk) => {
    buf += chunk;
    let idx;
    while ((idx = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, idx).trim();
      buf = buf.slice(idx + 1);
      if (line === 'PING') sock.write('PONG\n');
      else if (line.startsWith('AUTH ')) sock.write(`APPROVED ${crypto.randomBytes(4).toString('hex')}\n`);
      else sock.write('ERR unknown_command\n');
    }
  });
  sock.on('end', () => sock.end());
  sock.on('error', () => {});
});
function authorize(cents) {
  return new Promise((resolve, reject) => {
    const sock = net.connect({ host: '127.0.0.1', port: GATEWAY_PORT });
    const timer = setTimeout(() => { sock.destroy(); reject(new Error('gateway_timeout')); }, 5000);
    let buf = '';
    sock.setEncoding('utf8');
    sock.on('connect', () => sock.write(`AUTH ${cents}\n`));
    sock.on('data', (c) => {
      buf += c;
      if (buf.includes('\n')) { clearTimeout(timer); sock.end(); resolve(buf.trim().split(' ')[1]); }
    });
    sock.on('close', () => { clearTimeout(timer); if (!buf) reject(new Error('gateway_unavailable')); });
    sock.on('error', () => {});
  });
}

// ---------- HTTP ----------
const css = `body{font-family:system-ui,sans-serif;max-width:860px;margin:0 auto;padding:0 1rem 2rem;color:#222}
header{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ddd;margin-bottom:1rem}
.hero{width:100%;height:auto;aspect-ratio:16/7;border-radius:8px;display:block}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:1rem}
.product{border:1px solid #ddd;border-radius:8px;padding:1rem}.product img{width:100%;height:auto;aspect-ratio:3/2;border-radius:6px}
.promo{background:#fff3cd;border:1px solid #e0c36a;padding:1.5rem 1rem;border-radius:8px;margin:0 0 1rem;font-size:1.1rem}
button{background:#0b64dd;color:#fff;border:0;border-radius:6px;padding:.6rem 1rem;font-size:1rem;cursor:pointer}
button:disabled{background:#9db7dc;cursor:not-allowed}.grind button{background:#555;margin:.2rem}.grind button.on{background:#0b64dd}
label{display:block;margin:.5rem 0}input{padding:.4rem;width:100%;max-width:320px}
.total{font-size:1.2rem;font-weight:600}.error{color:#b00020}`;

function page(title, body, extraHead = '', template = '') {
  const early = chaos.early_error ? '<script>window.__beanBoxFlags.promo.enabled</script>' : '';
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${title} | Bean Box</title>${early}${rumHead(template)}<style>${css}</style>${extraHead}</head><body>
<header><h1><a href="/" style="color:inherit;text-decoration:none">Bean Box</a></h1><a href="/cart" data-testid="cart-link">Cart</a></header>
${body}</body></html>`;
}

function readCart(req) {
  const m = /(?:^|;\s*)cart=([^;]+)/.exec(req.headers.cookie || '');
  if (!m) return [];
  try { return JSON.parse(Buffer.from(m[1], 'base64url').toString()); } catch { return []; }
}
const cartCookie = (items) => `cart=${Buffer.from(JSON.stringify(items)).toString('base64url')}; Path=/; HttpOnly; SameSite=Lax`;
const cartTotal = (items) => items.reduce((s, it) => s + (products.find((p) => p.id === it.id)?.price || 0) * it.qty, 0);

function send(res, status, body, headers = {}) {
  res.writeHead(status, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store', ...headers });
  res.end(body);
}
const json = (res, status, obj, headers = {}) => send(res, status, JSON.stringify(obj), { 'content-type': 'application/json', ...headers });
function readBody(req) {
  return new Promise((resolve) => {
    let b = '';
    req.on('data', (c) => { b += c; if (b.length > 1e5) req.destroy(); });
    req.on('end', () => resolve(b));
  });
}

const staticDir = path.join(__dirname, 'static');
const staticTypes = { '.js': 'application/javascript', '.jpg': 'image/jpeg', '.map': 'application/json' };
const gzCache = new Map();
const checkoutJs = fs.readFileSync(path.join(__dirname, 'checkout.js'), 'utf8');

// Home page: the promo banner is inserted above the hero after the page renders, which shifts
// the layout (CLS). Product page: picking a grind size runs a slow synchronous handler (INP),
// and the "recommendations" widget throws on the Kenya page (a real uncaught error).
const promoHtml = '<strong>Free shipping this week</strong><br>On every order over $40, no code needed.';
const homeScript = () => chaos.promo_reserved
  ? `<script>setTimeout(function(){document.getElementById('promo').innerHTML='${promoHtml}';}, 400 + Math.random()*900);</script>`
  : `<script>
setTimeout(function(){var p=document.createElement('div');p.className='promo';p.innerHTML='${promoHtml}';
document.querySelector('main').prepend(p);}, 400 + Math.random()*900);
</script>`;
const productScript = (id) => `<script>
document.querySelectorAll('.grind button').forEach(function(b){b.addEventListener('click',function(){
  var end=performance.now()+40+Math.random()*60; while(performance.now()<end){} // re-render the price table (slow on purpose)
  document.querySelectorAll('.grind button').forEach(function(x){x.classList.toggle('on',x===b)});
});});
setTimeout(function(){ var recs=${id === 'kenya-nyeri' ? 'undefined' : "{items:['colombia-huila']}"}; document.getElementById('recs').textContent='Also try: '+recs.items.join(', '); }, 300);
</script>`;

async function handle(req, res) {
  const url = new URL(req.url, 'http://localhost');
  const p = url.pathname;

  if (p === '/__chaos') {
    if (req.headers.authorization !== `Bearer ${CHAOS_TOKEN}`) return json(res, 401, { error: 'unauthorized' });
    if (req.method === 'POST') {
      const body = JSON.parse((await readBody(req)) || '{}');
      for (const [k, v] of Object.entries(body)) if (k in chaos) chaos[k] = v;
      log('chaos', { chaos: { ...chaos }, note: body.note || '' });
    }
    return json(res, 200, { chaos, rum_mode: RUM_MODE, started_at: STARTED_AT });
  }
  if (p === '/__events') {
    if (req.headers.authorization !== `Bearer ${CHAOS_TOKEN}`) return json(res, 401, { error: 'unauthorized' });
    return json(res, 200, events);
  }
  if (p === '/health') return json(res, 200, { status: 'ok', rum_mode: RUM_MODE, started_at: STARTED_AT });

  if (p.startsWith('/static/')) {
    const name = path.basename(p);
    if (name === 'checkout.js') return send(res, 200, checkoutJs, { 'content-type': 'application/javascript' });
    if (name.startsWith('elastic-otel-browser') && chaos.rum_script_down) return send(res, 404, 'not found', { 'content-type': 'text/plain' });
    const file = path.join(staticDir, name);
    if (!fs.existsSync(file)) return send(res, 404, 'not found', { 'content-type': 'text/plain' });
    // Text assets are served pre-compressed, as a CDN would.
    if (name.endsWith('.js') && /\bgzip\b/.test(req.headers['accept-encoding'] || '')) {
      if (!gzCache.has(name)) gzCache.set(name, zlib.gzipSync(fs.readFileSync(file), { level: 9 }));
      return send(res, 200, gzCache.get(name), { 'content-type': 'application/javascript', 'content-encoding': 'gzip', vary: 'Accept-Encoding', 'cache-control': 'public, max-age=3600' });
    }
    return send(res, 200, fs.readFileSync(file), { 'content-type': staticTypes[path.extname(name)] || 'application/octet-stream', 'cache-control': 'public, max-age=3600' });
  }

  const isPage = req.method === 'GET' && !p.startsWith('/api/');
  if (isPage && Math.random() < chaos.page_error_rate) {
    log('page_502', { path: p });
    return send(res, 502, '<html><body><h1>502 Bad Gateway</h1></body></html>');
  }
  if (isPage) log('page', { path: p });

  if (p === '/' && req.method === 'GET') {
    const list = products.map((pr) => `<div class="product" data-testid="product-${pr.id}">
<a href="/product/${pr.id}"><img src="/static/${pr.id}.jpg" width="600" height="400" alt="${pr.name} beans"></a>
<h2><a href="/product/${pr.id}" data-testid="open-${pr.id}">${pr.name}</a></h2><p>${pr.notes}</p><p>$${pr.price.toFixed(2)}</p></div>`).join('');
    return send(res, 200, page('Shop', `<main>${chaos.promo_reserved ? '<div class="promo" id="promo" style="min-height:4.6rem"></div>' : ''}<img class="hero" src="/static/hero.jpg" width="1600" height="700" alt="Roasted coffee beans">
<p>Single-origin coffee, roasted weekly.</p><div class="grid">${list}</div></main>${homeScript()}`, '', 'home'));
  }

  const pm = /^\/product\/([a-z-]+)$/.exec(p);
  if (pm && req.method === 'GET') {
    const pr = products.find((x) => x.id === pm[1]);
    if (!pr) return send(res, 404, page('Not found', '<p>Product not found.</p>'));
    return send(res, 200, page(pr.name, `<main><img class="hero" src="/static/${pr.id}.jpg" width="600" height="400" alt="${pr.name} beans" style="max-width:600px">
<h2>${pr.name}</h2><p>${pr.notes}</p><p>$${pr.price.toFixed(2)} for 340 g</p>
<div class="grind">Grind: <button type="button" data-testid="grind-whole">Whole bean</button><button type="button" data-testid="grind-filter">Filter</button><button type="button" data-testid="grind-espresso">Espresso</button></div>
<form method="post" action="/cart"><input type="hidden" name="id" value="${pr.id}"><p><button type="submit" data-testid="add-to-cart">Add to cart</button></p></form>
<p id="recs"></p></main>${productScript(pr.id)}`, '', 'product'));
  }

  if (p === '/cart' && req.method === 'POST') {
    const id = new URLSearchParams(await readBody(req)).get('id');
    const items = readCart(req);
    if (products.some((pr) => pr.id === id)) {
      const it = items.find((i) => i.id === id);
      it ? it.qty++ : items.push({ id, qty: 1 });
    }
    return send(res, 303, '', { location: '/cart', 'set-cookie': cartCookie(items) });
  }

  if (p === '/cart' && req.method === 'GET') {
    const items = readCart(req);
    if (!items.length) return send(res, 200, page('Cart', '<p data-testid="cart-empty">Your cart is empty.</p>', '', 'cart'));
    const rows = items.map((it) => `<li data-testid="cart-item">${products.find((x) => x.id === it.id).name} x ${it.qty}</li>`).join('');
    return send(res, 200, page('Cart', `<ul>${rows}</ul><p class="total" data-testid="cart-total">Total: $${cartTotal(items).toFixed(2)}</p>
<a href="/checkout"><button data-testid="go-checkout">Checkout</button></a>`, '', 'cart'));
  }

  if (p === '/checkout' && req.method === 'GET') {
    const items = readCart(req);
    return send(res, 200, page('Checkout', `<h2>Checkout</h2>
<p class="total" data-testid="checkout-total">Total: $${cartTotal(items).toFixed(2)}</p>
<form id="checkout-form">
<label>Email <input name="email" type="email" required data-testid="email"></label>
<label>Card number <input name="card" required data-testid="card"></label>
<button type="submit" id="place-order" data-testid="place-order" disabled>Place order</button>
<p class="error" id="checkout-error" data-testid="checkout-error"></p></form>`, '<script src="/static/checkout.js" defer></script>', 'checkout'));
  }

  if (p === '/api/orders' && req.method === 'POST') {
    const items = readCart(req);
    if (!items.length) return json(res, 400, { error: 'empty_cart' });
    if (Math.random() < chaos.api_error_rate) {
      log('payment_failed', { reason: 'provider_unavailable' });
      return json(res, 502, { error: 'payment_failed', reason: 'provider_unavailable' });
    }
    const cents = Math.round(cartTotal(items) * 100);
    try {
      const authId = await authorize(cents);
      const id = `BB-${crypto.randomBytes(3).toString('hex').toUpperCase()}`;
      orders.set(id, { id, cents, authId, ts: new Date().toISOString() });
      return json(res, 201, { order_id: id, auth_id: authId }, { 'set-cookie': cartCookie([]) });
    } catch (err) {
      log('payment_failed', { reason: err.message });
      return json(res, 502, { error: 'payment_failed', reason: err.message });
    }
  }

  const om = /^\/order\/(BB-[0-9A-F]{6})$/.exec(p);
  if (om && req.method === 'GET') {
    const o = orders.get(om[1]);
    if (!o) return send(res, 404, page('Not found', '<p>Order not found.</p>'));
    return send(res, 200, page('Order confirmed', `<h2 data-testid="order-confirmed">Thanks, your order is confirmed</h2>
<p>Order <strong data-testid="order-id">${o.id}</strong>, $${(o.cents / 100).toFixed(2)}</p>`, '', 'order'));
  }

  return send(res, 404, page('Not found', '<p>Page not found.</p>'));
}

const server = http.createServer((req, res) => {
  handle(req, res).catch((err) => {
    console.error(err);
    if (!res.headersSent) json(res, 500, { error: 'internal' });
  });
});
gateway.listen(GATEWAY_PORT, '127.0.0.1');
server.listen(PORT, '0.0.0.0', () => console.log(`bean box (${RUM_MODE}) on :${PORT}`));
