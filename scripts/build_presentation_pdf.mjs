// Usage: node scripts/build_presentation_pdf.mjs [out.pdf]   (needs Chrome; set CHROME_PATH if not in the default location)
// Build a print HTML from docs/presentation/project and print it to PDF (one 1920x1080 page per slide).
import { spawn } from "node:child_process";
import { readFileSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..").split("\\").join("/");
const PROJ = ROOT + "/docs/presentation/project";
const SHOTS = "file:///" + ROOT + "/docs/evidence/screenshots/";
const OUT_PDF = process.argv[2] || ROOT + "/docs/presentation.pdf";
const DIR = mkdtempSync(tmpdir() + "/deck-pdf-").split("\\").join("/");
const CHROME = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";

const BLOBS = {
  c4d534e27943ea8eb13015389a4aea27: "01-step09-system-health.png",
  "15b9e1d45226402f2055d3418a0ccbc1": "09-step11-dashboard-after-transfer.png",
  e803c782a83f0e00828bec82838e8106: "10-step11-statement-running-balance.png",
  f608871e1d6fee56983ed61850fa7d8b: "13-step11-notifications-receiver.png",
  e2a0c4019837c8c5139729a800781b02: "14-step12-403-other-customer.png",
  "91ad811489bc4fd1a827fe1dbee03f4e": "17-step13-ingestion-new-chunks.png",
  "86ac299754d31e2f24b0406361e5d0ac": "20-step14-answer-from-new-document.png",
  "1493af59165c41a5d56af72628d6a86e": "21-step15-not-found-no-model-call.png",
  "61c1db1187a93c216508c3338818b4f9": "23-step16-tool-call-details.png",
  fb848ee7f5e939cce5dcc762d879ec94: "24-step17-masked-and-blocked.png",
  "10d13acfb934a73fab50db4851aa93e1": "27-step17-18-usage-and-audit.png",
  "188c67aae8464ac9bbfc9c84a562cab4": "28-step17-audit-log-entries.png",
  b45f9e69d74351810dc9d2c8c0f0c8ab: "18-step13-qdrant-collection.png",
  "2dc289e3398adf96fe82c28d20e6d928": "30-rabbitmq-queues.png",
};

// 24x24 stroke icons (hand-drawn, Lucide-style geometry)
const P = {
  Book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/>',
  Chart: '<path d="M3 3v18h18"/><rect x="7" y="12" width="3" height="6"/><rect x="12" y="8" width="3" height="10"/><rect x="17" y="5" width="3" height="13"/>',
  Check: '<path d="M4 12.5l5 5L20 6.5"/>',
  CheckCircle: '<circle cx="12" cy="12" r="9.5"/><path d="M7.5 12.5l3 3 6-6.5"/>',
  Cloud: '<path d="M17.5 19H8a5 5 0 1 1 1.3-9.8A6 6 0 0 1 21 11.5 3.8 3.8 0 0 1 17.5 19z"/>',
  Database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  Key: '<circle cx="7.5" cy="15.5" r="4.5"/><path d="M10.7 12.3L21 2m-4 4l3 3m-6 0l2 2"/>',
  Lightning: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
  Lock: '<rect x="4" y="11" width="16" height="11" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  PaperPlane: '<path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4z"/>',
  Search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-5-5"/>',
  Trust: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
  Users: '<circle cx="9" cy="8" r="4"/><path d="M2 21v-1a6 6 0 0 1 12 0v1"/><path d="M16 4.1a4 4 0 0 1 0 7.8M22 21v-1a6 6 0 0 0-4-5.6"/>',
  Verified: '<path d="M12 2l2.4 1.8 3-.2.9 2.9 2.5 1.7-1 2.8 1 2.8-2.5 1.7-.9 2.9-3-.2L12 22l-2.4-1.8-3 .2-.9-2.9-2.5-1.7 1-2.8-1-2.8 2.5-1.7.9-2.9 3 .2z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
  Warning: '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4m0 4h.01"/>',
};
const icon = n => {
  if (!P[n]) throw new Error("no icon " + n);
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:100%;height:100%;display:block">${P[n]}</svg>`;
};

const deck = JSON.parse(readFileSync(PROJ + "/deck.json", "utf8"));
const css = readFileSync(PROJ + "/deck.css", "utf8");
const slides = deck.order.map(id => {
  let h = readFileSync(`${PROJ}/slides/${id}.html`, "utf8");
  h = h.replace(/<aside>[\s\S]*?<\/aside>/g, "");
  h = h.replace(/\/_blob\/([0-9a-f]+)/g, (_, b) => { if (!BLOBS[b]) throw new Error("unknown blob " + b); return SHOTS + BLOBS[b]; });
  h = h.replace(/<x-icon name="([^"]+)"([^>]*)><\/x-icon>/g, (_, n, rest) => `<x-icon${rest}>${icon(n)}</x-icon>`);
  if (/<x-icon name=/.test(h)) throw new Error("unconverted icon in " + id);
  return h;
});
const fonts = [...new Set(Object.values(deck.faces).map(f => f.href))].map(h => `<link rel="stylesheet" href="${h}">`).join("");
const html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${deck.title}</title>${fonts}<style>
@page { size: 1920px 1080px; margin: 0; }
html, body { margin: 0; padding: 0; }
section { width: 1920px; height: 1080px; box-sizing: border-box; position: relative; overflow: hidden; display: block; break-after: page; page-break-after: always; }
section:last-of-type { break-after: auto; page-break-after: auto; }
x-icon { display: inline-block; flex: none; } x-shape { display: block; }
x-shape[kind="arrow-right"] { clip-path: polygon(0 35%, 60% 35%, 60% 0, 100% 50%, 60% 100%, 60% 65%, 0 65%); }
.in { animation: none !important; opacity: 1 !important; transform: none !important; }
* { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
${css}
</style></head><body>${slides.join("\n")}</body></html>`;
const HTML = DIR + "/print.html";
writeFileSync(HTML, html);

const chrome = spawn(CHROME, ["--headless=new", "--remote-debugging-port=9336",
  "--allow-file-access-from-files", `--user-data-dir=${DIR}/chrome-pdf`, "about:blank"], { stdio: "ignore" });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let t; for (let i = 0; i < 50 && !t; i++) { await sleep(300); try { t = (await (await fetch("http://127.0.0.1:9336/json/list")).json()).find(x => x.type === "page"); } catch {} }
const ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise(r => ws.addEventListener("open", r));
let id = 0; const pend = new Map();
ws.addEventListener("message", e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } });
const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
await send("Page.enable");
await send("Page.navigate", { url: "file:///" + HTML }); await sleep(3000);
const chk = await send("Runtime.evaluate", { awaitPromise: true, returnByValue: true, expression: `document.fonts.ready.then(() => ({
  sections: document.querySelectorAll('section').length,
  brokenImgs: [...document.images].filter(i => !i.complete || !i.naturalWidth).map(i => i.src),
  fonts: [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family).filter((v, i, a) => a.indexOf(v) === i) }))` });
console.log(JSON.stringify(chk.result.result.value));
const pdf = await send("Page.printToPDF", { preferCSSPageSize: true, printBackground: true, marginTop: 0, marginBottom: 0, marginLeft: 0, marginRight: 0 });
writeFileSync(OUT_PDF, Buffer.from(pdf.result.data, "base64"));
console.log("wrote", OUT_PDF);
ws.close(); chrome.kill(); process.exit(0);
