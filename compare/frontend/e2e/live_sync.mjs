// Live check of the hosted site: a desktop screen and a phone screen on one run share the clock.
// Usage: node e2e/live_sync.mjs https://syncdispatch.vercel.app run-id
import { fileURLToPath } from "node:url";
import { chromium, devices } from "playwright";
const [base, runId] = process.argv.slice(2);
const out = fileURLToPath(new URL("./out/", import.meta.url));
const b = await chromium.launch();
const errors = [];
const watch = (p, name) => { p.on("pageerror", (e) => errors.push(`${name}: ${e.message}`)); p.on("console", (m) => m.type() === "error" && errors.push(`${name}: ${m.text()}`)); };

const phone = await (await b.newContext({ ...devices["iPhone 13"] })).newPage(); watch(phone, "phone");
const t0 = Date.now();
await phone.goto(`${base}/m/${runId}`, { waitUntil: "networkidle" });
console.log(`phone page ready in ${Date.now() - t0} ms`);

const desk = await (await b.newContext({ viewport: { width: 1440, height: 900 } })).newPage(); watch(desk, "desktop");
await desk.goto(`${base}/track/${runId}`, { waitUntil: "networkidle" }).catch(() => {});
await desk.waitForTimeout(1500);
const btn = desk.getByRole("button", { name: /follow on phone/i });
if (await btn.count()) { await btn.first().click(); await desk.waitForTimeout(2500); }
const connected = await desk.getByText(/phone connected|phones connected/i).first().textContent().catch(() => null);
console.log("desktop says:", connected);
const qr = await desk.locator("text=syncdispatch.vercel.app").count();
console.log("QR link shows vercel address:", qr > 0);
await desk.screenshot({ path: `${out}live-desktop.png` });

const clock = async () => (await phone.locator("body").innerText()).match(/\b\d{2}:\d{2}\b/g)?.slice(0, 3).join(" ");
console.log("phone clock before:", await clock());
const play = phone.getByRole("button", { name: /play/i });
if (await play.count()) await play.first().click();
await phone.waitForTimeout(6000);
console.log("phone clock after play:", await clock());
await phone.screenshot({ path: `${out}live-phone.png` });
console.log(errors.length ? "ERRORS:\n" + errors.join("\n") : "no page or console errors");
await b.close();
