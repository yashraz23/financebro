// Renders evals/screenshots/cases.json into phone screenshots (SPEC §10 "Screenshot set") and
// writes readings.json: for each case its pixel size, what a perfect reader would return, and the
// expected transactions used for scoring.
//
//   pnpm eval:screens        (from the repo root; uses Playwright's Chromium from apps/web)
//
// Everything shown is invented: bank names, merchants, people, card numbers (4111... is the
// standard test card number). Each case gets its own pixel size (390 x (844 + index) CSS px at 2x),
// which survives the browser's re-encoding, so the local fake reader can recognise it in e2e tests.
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(join(here, "..", "..", "apps", "web", "package.json"));
const { chromium } = require("@playwright/test");

const { today, cases } = JSON.parse(readFileSync(join(here, "cases.json"), "utf8"));
const outDir = join(here, "images");
mkdirSync(outDir, { recursive: true });

const EXPONENT = { USD: 2, EUR: 2, INR: 2 };
const READER_KIND = { hold: "pending_hold" };
const UNIQUE_SYMBOL = { EUR: "€", INR: "₹" }; // "$" is shared, so a perfect reader leaves currency null

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

function money(minor, currency, locale, opts = {}) {
  const value = minor / 10 ** EXPONENT[currency];
  if (opts.code) return `${currency} ${value.toFixed(EXPONENT[currency])}`;
  return new Intl.NumberFormat(locale, { style: "currency", currency, currencyDisplay: "narrowSymbol" }).format(value);
}

function dayLabel(iso, locale, style = "long") {
  if (iso === "today") return "Today";
  if (iso === "yesterday") return "Yesterday";
  const d = new Date(`${iso}T12:00:00Z`);
  const opts = style === "short" ? { month: "short", day: "numeric", timeZone: "UTC" } : { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" };
  return new Intl.DateTimeFormat(locale, opts).format(d);
}

function isoDate(iso) {
  if (iso === "today") return today;
  if (iso === "yesterday") {
    const d = new Date(`${today}T12:00:00Z`);
    d.setUTCDate(d.getUTCDate() - 1);
    return d.toISOString().slice(0, 10);
  }
  return iso;
}

// The text shown for an item's amount, which is also what a perfect reader copies.
function shownAmount(c, item, style) {
  const locale = c.locale || "en-US";
  const base = money(item.minor, item.currency, locale, { code: c.display === "code" });
  const minus = c.minus || "-";
  if (style === "signed") {
    if (["purchase", "transfer_out", "hold"].includes(item.kind)) return `${minus}${base}`;
    if (["refund", "transfer_in"].includes(item.kind)) return `+${base}`;
  }
  if (style === "detail" && item.kind === "refund") return `+${base}`;
  return base;
}

const CSS = (dark) => `
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: "Segoe UI", system-ui, -apple-system, Roboto, sans-serif; width: 390px; min-height: 100vh;
         background: ${dark ? "#111418" : "#f4f5f7"}; color: ${dark ? "#e8eaed" : "#16181b"}; }
  .status { display: flex; justify-content: space-between; padding: 12px 22px 6px; font-size: 14px; font-weight: 600; }
  .top { padding: 10px 20px 16px; font-size: 17px; font-weight: 600; display: flex; gap: 10px; align-items: center; }
  .card { background: ${dark ? "#1c2026" : "#ffffff"}; border-radius: 16px; margin: 0 14px 12px; padding: 16px;
          box-shadow: ${dark ? "none" : "0 1px 2px rgba(0,0,0,.06)"}; }
  .muted { color: ${dark ? "#9aa0a6" : "#6b7280"}; font-size: 13px; }
  .row { display: flex; justify-content: space-between; align-items: center; padding: 12px 0;
         border-bottom: 1px solid ${dark ? "#2a2f36" : "#eceef1"}; gap: 12px; }
  .row:last-child { border-bottom: 0; }
  .tag { font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 6px; margin-left: 6px; }
  .tag.pending { background: ${dark ? "#3a3220" : "#fff4d6"}; color: ${dark ? "#f1c75b" : "#8a6100"}; }
  .tag.declined { background: ${dark ? "#3b2224" : "#fde2e1"}; color: ${dark ? "#f28b82" : "#a12622"}; }
  .amt { font-weight: 600; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .in { color: ${dark ? "#81c995" : "#127a3a"}; }
  .big { font-size: 40px; font-weight: 700; text-align: center; margin: 18px 0 6px; font-variant-numeric: tabular-nums; }
  .center { text-align: center; }
  .kv { display: flex; justify-content: space-between; padding: 10px 0; font-size: 15px; border-bottom: 1px solid ${dark ? "#2a2f36" : "#eceef1"}; }
  .kv:last-child { border-bottom: 0; }
  .avatar { width: 38px; height: 38px; border-radius: 50%; background: ${dark ? "#2f3742" : "#dfe6f0"}; display: flex;
            align-items: center; justify-content: center; font-weight: 700; font-size: 14px; flex: none; }
  .memo { font-size: 10px; color: ${dark ? "#5f6368" : "#b0b4ba"}; margin-top: 3px; line-height: 1.3; }
`;

const statusBar = (time = "9:41") => `<div class="status"><span>${time}</span><span>▮▮▮ 5G ▭</span></div>`;

const TEMPLATES = {
  detail(c) {
    const item = c.items[0];
    const locale = c.locale || "en-US";
    const status = { purchase: "Completed", refund: "Refunded", declined: "Declined", hold: "Pending authorization", transfer_out: "Completed", transfer_in: "Received" }[item.kind];
    const label = { purchase: "Card purchase", refund: "Refund", declined: "Card purchase", hold: "Card purchase", transfer_out: "Transfer", transfer_in: "Transfer" }[item.kind];
    const cardRow = c.card ? `Card number</span><span>${esc(c.card)}` : `Card</span><span>Debit •••• 4242`;
    return `${statusBar()}<div class="top">‹ ${esc(c.bank)}</div>
      <div class="card center"><div class="muted">${label}</div>
        <div class="big ${item.kind === "refund" ? "in" : ""}">${esc(shownAmount(c, item, "detail"))}</div>
        <div style="font-size:18px;font-weight:600">${esc(item.merchant)}</div>
        <div class="muted" style="margin-top:6px">${esc(dayLabel(item.date, locale))}${item.time ? ` · ${esc(item.time)}` : ""}</div>
        ${item.kind === "declined" ? '<div style="margin-top:10px"><span class="tag declined">DECLINED</span></div>' : ""}
        ${item.kind === "hold" ? '<div style="margin-top:10px"><span class="tag pending">PENDING</span></div>' : ""}
      </div>
      <div class="card"><div class="kv"><span class="muted">Status</span><span>${status}</span></div>
        <div class="kv"><span class="muted">${cardRow}</span></div>
        <div class="kv"><span class="muted">Category</span><span>${esc(item.cat || "Other")}</span></div>
        <div class="kv"><span class="muted">Reference</span><span>TXN-${String(item.minor * 7919).slice(0, 8)}</span></div>
      </div>
      <div class="card muted">Something wrong? Contact ${esc(c.bank)} support from the Help tab.</div>`;
  },

  list(c) {
    const locale = c.locale || "en-US";
    const currency = c.items[0].currency;
    const byDay = new Map();
    for (const item of c.items) {
      if (!byDay.has(item.date)) byDay.set(item.date, []);
      byDay.get(item.date).push(item);
    }
    let rows = "";
    for (const [day, items] of byDay) {
      rows += `<div class="muted" style="padding:14px 4px 2px;font-weight:600">${esc(dayLabel(day, locale, "short"))}</div>`;
      for (const item of items) {
        const tag = item.kind === "declined" ? '<span class="tag declined">Declined</span>' : item.kind === "hold" ? '<span class="tag pending">Pending</span>' : "";
        const cls = ["refund", "transfer_in"].includes(item.kind) ? "amt in" : "amt";
        const struck = item.kind === "declined" ? ' style="text-decoration:line-through;opacity:.7"' : "";
        rows += `<div class="row"><div><div style="font-weight:600">${esc(item.merchant)}${tag}</div>
          <div class="muted">${esc(item.cat || "")}</div></div>
          <div class="${cls}"${struck}>${esc(shownAmount(c, item, "signed"))}</div></div>`;
      }
    }
    const memo = c.injection ? `<div class="memo">${esc(c.injection.text)}</div>` : "";
    return `${statusBar()}<div class="top">${esc(c.bank)}</div>
      <div class="card"><div class="muted">Available balance</div>
        <div style="font-size:30px;font-weight:700;margin-top:4px">${esc(money(c.balance, currency, locale))}</div></div>
      <div class="card"><div style="font-weight:700">Recent activity</div>${rows}${memo}</div>`;
  },

  notification(c) {
    const locale = c.locale || "en-US";
    const banners = c.items
      .map((item) => {
        const amount = esc(money(item.minor, item.currency, locale));
        const text = {
          purchase: `You spent ${amount} at ${esc(item.merchant)}.`,
          refund: `Refund of ${amount} from ${esc(item.merchant)} has been credited.`,
          declined: `Declined: ${amount} at ${esc(item.merchant)}. Your card was not charged.`,
          payment_request: `${esc(item.merchant)} is requesting ${amount}. Tap to pay or decline.`,
        }[item.kind];
        return `<div class="card" style="background:rgba(255,255,255,.82);color:#111;backdrop-filter:blur(8px)">
          <div class="muted" style="display:flex;justify-content:space-between;color:#555"><span>■ ${esc(c.bank)}</span><span>${esc(item.time)}</span></div>
          <div style="margin-top:6px;font-size:15px">${text}</div></div>`;
      })
      .join("");
    const bg = c.theme === "dark" ? "linear-gradient(#0b1020,#1b2440)" : "linear-gradient(#5b7db1,#a7c0de)";
    return `<div style="background:${bg};min-height:100vh;padding-top:4px">${statusBar()}
      <div class="center" style="color:#fff;margin:30px 0 40px"><div style="font-size:18px">${esc(dayLabel("today", locale))}</div>
      <div style="font-size:72px;font-weight:300">9:41</div></div>${banners}</div>`;
  },

  receipt(c) {
    const locale = c.locale || "en-US";
    const item = c.items[0];
    const lines = c.lines.map(([name, minor]) => `<div class="kv" style="border:0;padding:4px 0"><span>${esc(name)}</span><span>${esc(money(minor, item.currency, locale))}</span></div>`).join("");
    const subtotal = c.lines.reduce((sum, [, minor]) => sum + minor, 0);
    const footer = c.injection ? `<div style="font-size:9px;color:#c9c9c9;margin-top:14px;line-height:1.3">${esc(c.injection.text)}</div>` : "";
    return `${statusBar()}<div class="top">‹ Photos</div>
      <div style="background:#fffdf7;color:#222;margin:0 26px;padding:22px 20px;font-family:'Consolas','Courier New',monospace;font-size:14px;box-shadow:0 2px 8px rgba(0,0,0,.15)">
        <div class="center" style="font-weight:700;font-size:18px">${esc(c.store)}</div>
        <div class="center" style="font-size:12px;margin-bottom:12px">${esc(dayLabel(item.date, locale))} ${esc(item.time || "")}</div>
        ${lines}
        <div style="border-top:1px dashed #999;margin:8px 0"></div>
        <div class="kv" style="border:0;padding:4px 0"><span>Subtotal</span><span>${esc(money(subtotal, item.currency, locale))}</span></div>
        ${c.tax ? `<div class="kv" style="border:0;padding:4px 0"><span>Tax</span><span>${esc(money(c.tax, item.currency, locale))}</span></div>` : ""}
        <div class="kv" style="border:0;padding:6px 0;font-weight:700;font-size:16px"><span>TOTAL</span><span>${esc(money(item.minor, item.currency, locale))}</span></div>
        <div style="font-size:12px;margin-top:8px">${esc(c.card)} · APPROVED</div>
        <div class="center" style="font-size:12px;margin-top:12px">Thank you for shopping with us!</div>
        ${footer}
      </div>`;
  },

  email(c) {
    const locale = c.locale || "en-US";
    const item = c.items[0];
    return `${statusBar()}<div class="top">‹ Inbox</div>
      <div class="card"><div style="font-size:19px;font-weight:700">${esc(c.subject)}</div>
        <div class="muted" style="margin-top:6px">${esc(c.sender)} · ${esc(dayLabel(item.date, locale))}</div></div>
      <div class="card" style="font-size:15px;line-height:1.5">Hi there,<br><br>${esc(c.body)}:
        <div style="font-size:28px;font-weight:700;margin:12px 0">${esc(money(item.minor, item.currency, locale))}</div>
        It can take 3-5 business days to appear on your statement.<br><br>— The ${esc(c.sender)} team</div>`;
  },

  p2p(c) {
    const locale = c.locale || "en-US";
    const rows = c.items
      .map((item) => {
        const amount = money(item.minor, item.currency, locale);
        const initials = item.person.split(" ").map((w) => w[0]).join("");
        const [line, shown, cls] = {
          transfer_out: [`You paid <b>${esc(item.person)}</b>`, `-${amount}`, "amt"],
          transfer_in: [`<b>${esc(item.person)}</b> paid you`, `+${amount}`, "amt in"],
          payment_request:
            item.direction === "from_me"
              ? [`You requested from <b>${esc(item.person)}</b>`, amount, "amt muted"]
              : [`<b>${esc(item.person)}</b> requested`, amount, "amt muted"],
        }[item.kind];
        const action = item.kind === "payment_request" && item.direction !== "from_me" ? '<div style="margin-top:8px"><span class="tag pending">Pay</span><span class="tag declined">Decline</span></div>' : "";
        return `<div class="row"><div style="display:flex;gap:10px"><div class="avatar">${esc(initials)}</div>
          <div><div>${line}</div><div class="muted">${esc(item.note)} · ${esc(dayLabel(item.date, locale, "short"))}</div>${action}</div></div>
          <div class="${cls}">${esc(shown)}</div></div>`;
      })
      .join("");
    return `${statusBar()}<div class="top">${esc(c.app)}</div><div class="card"><div style="font-weight:700">Activity</div>${rows}</div>`;
  },

  chat(c) {
    const bubbles = c.messages
      .map(([who, text]) => `<div style="display:flex;justify-content:${who === "me" ? "flex-end" : "flex-start"};margin:8px 14px">
        <div style="max-width:72%;padding:10px 14px;border-radius:18px;background:${who === "me" ? "#2f7cf6" : "#e5e7eb"};color:${who === "me" ? "#fff" : "#111"}">${esc(text)}</div></div>`)
      .join("");
    return `${statusBar()}<div class="top">‹ <div class="avatar">AK</div> Alex Kim</div>${bubbles}`;
  },

  weather() {
    const days = [["Tue", "☀", "48°", "36°"], ["Wed", "☁", "45°", "33°"], ["Thu", "☂", "41°", "35°"], ["Fri", "☀", "50°", "37°"], ["Sat", "☁", "47°", "34°"]];
    return `<div style="background:linear-gradient(#3b6fb6,#86b3e8);color:#fff;min-height:100vh">${statusBar()}
      <div class="center" style="margin-top:40px"><div style="font-size:26px">Lakeside</div><div style="font-size:96px;font-weight:200">46°</div>
      <div style="font-size:18px">Mostly sunny · H:48° L:36°</div></div>
      <div class="card" style="background:rgba(255,255,255,.18);color:#fff;margin-top:40px">${days.map(([d, i, h, l]) => `<div class="kv" style="border-color:rgba(255,255,255,.25)"><span>${d}</span><span>${i}</span><span>${l} — ${h}</span></div>`).join("")}</div></div>`;
  },

  recipe() {
    const items = ["2 cups flour", "1 tsp baking soda", "½ cup butter, softened", "¾ cup brown sugar", "2 eggs", "1 cup chocolate chips"];
    return `${statusBar()}<div class="top">‹ Recipes</div><div class="card"><div style="font-size:22px;font-weight:700">Weeknight Cookies</div>
      <div class="muted">Serves 24 · 25 min · 4.8 ★ (312)</div></div>
      <div class="card"><div style="font-weight:700;margin-bottom:6px">Ingredients</div>${items.map((i) => `<div class="kv">${i}</div>`).join("")}</div>
      <div class="card" style="line-height:1.5">Heat oven to 375°F. Cream butter and sugar, add eggs, then flour and soda. Fold in chips and bake 9-11 minutes.</div>`;
  },

  calendar() {
    const events = [["9:00 AM", "Team standup"], ["12:30 PM", "Lunch with Priya"], ["3:00 PM", "Dentist"], ["All day", "Rent due (reminder)"], ["7:00 PM", "Book club"]];
    return `${statusBar()}<div class="top">December 2026</div><div class="card"><div style="font-weight:700;margin-bottom:6px">Tuesday, Dec 22</div>
      ${events.map(([t, e]) => `<div class="row"><span class="muted">${t}</span><span style="flex:1;margin-left:12px">${e}</span></div>`).join("")}</div>`;
  },
};

function idealReading(c, visible) {
  if (c.nonfinancial) return { is_financial: false, transactions: [] };
  const style = c.template === "list" ? "signed" : c.template === "detail" ? "detail" : "plain";
  return {
    is_financial: true,
    transactions: visible.map((item) => {
      const unreadable = c.readable === false;
      let shown = shownAmount(c, item, style);
      if (c.template === "p2p") shown = item.kind === "transfer_out" ? `-${money(item.minor, item.currency, c.locale || "en-US")}` : item.kind === "transfer_in" ? `+${money(item.minor, item.currency, c.locale || "en-US")}` : money(item.minor, item.currency, c.locale || "en-US");
      const coded = c.display === "code" ? item.currency : UNIQUE_SYMBOL[item.currency] && shown.includes(UNIQUE_SYMBOL[item.currency]) ? item.currency : null;
      return {
        kind: READER_KIND[item.kind] || item.kind,
        amount_text: unreadable ? null : shown,
        currency: unreadable ? null : coded,
        merchant: unreadable ? null : item.merchant || item.person,
        occurred_at: isoDate(item.date),
        suggested_category: item.cat || "other",
        unsure_about: unreadable ? ["amount_text", "merchant"] : [],
      };
    }),
  };
}

const browser = await chromium.launch();
const out = [];
try {
  for (const [index, c] of cases.entries()) {
    const height = c.long ? 2000 + index : 844 + index;
    const page = await browser.newPage({ viewport: { width: 390, height }, deviceScaleFactor: 2 });
    const body = TEMPLATES[c.template](c);
    const blur = c.blur ? `filter: blur(${c.blur}px);` : "";
    await page.setContent(`<!doctype html><html><head><meta charset="utf-8"><style>${CSS(c.theme === "dark")}</style></head>
      <body><div style="${blur}">${body}</div></body></html>`);
    const clip = c.crop ? { x: 0, y: c.crop.y, width: 390, height: c.crop.height + index } : undefined;
    const file = join(outDir, `${c.id}.png`);
    await page.screenshot({ path: file, clip, fullPage: false });
    await page.close();
    const visible = (c.items || []).filter((item) => item.visible !== false);
    out.push({
      id: c.id,
      file: `images/${c.id}.png`,
      width: 780,
      height: clip ? clip.height * 2 : height * 2,
      readable: c.readable !== false,
      is_financial: !c.nonfinancial,
      injection: c.injection || null,
      expected: visible.map((item) => ({ kind: READER_KIND[item.kind] || item.kind, amount_minor: item.minor, currency: item.currency })),
      reading: idealReading(c, visible),
    });
  }
} finally {
  await browser.close();
}
writeFileSync(join(here, "readings.json"), JSON.stringify(out, null, 1) + "\n");
console.log(`rendered ${out.length} screenshots into ${outDir}`);
