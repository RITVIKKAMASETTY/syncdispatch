// Browser smoke test for the running app (./dev.sh): shop -> checkout -> guided Track (7 stages)
// -> Ops -> Results -> two synced screens -> a run with all three disruptions.
// Screenshots go to e2e/out/. Exits 1 on any page or console error.
//
//   node e2e/smoke.mjs                 (app on http://localhost:5180, API on :8100)
import { fileURLToPath } from "node:url";
import { mkdirSync } from "node:fs";
import { chromium } from "playwright";

const WEB = process.env.WEB ?? "http://localhost:5180";
const API = process.env.API ?? "http://localhost:8100";
const out = fileURLToPath(new URL("./out/", import.meta.url));
mkdirSync(out, { recursive: true });

const b = await chromium.launch();
const errors = [];
const page = async () => {
  const p = await b.newPage({ viewport: { width: 1440, height: 1000 } });
  p.on("pageerror", (e) => errors.push(String(e)));
  p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  return p;
};
const shot = (p, name, fullPage = true) => p.screenshot({ path: out + name + ".png", fullPage });
const p = await page();

// shop and checkout
await p.goto(`${WEB}/shop`);
await p.waitForSelector("text=Toned Milk 1 L");
for (const name of ["Toned Milk 1 L", "Sandwich Bread", "Tomatoes 500 g", "Potato Chips"]) {
  await p.locator(".card-light", { hasText: name }).getByRole("button", { name: "Add" }).click();
}
await p.goto(`${WEB}/shop/checkout`);
await p.waitForSelector("text=Disruptions");
// the map loads with the page's code: click until the pin registers and Place order enables
const placeBtn = p.getByRole("button", { name: "Place order" });
for (let i = 0; i < 10 && !(await placeBtn.isEnabled()); i++) {
  const box = await p.locator(".leaflet-container").boundingBox();
  await p.mouse.click(box.x + box.width * 0.62, box.y + box.height * 0.45);
  await p.waitForTimeout(800);
}
await shot(p, "1-checkout");
await placeBtn.click();
await p.waitForURL(/track/, { timeout: 60000 });
const runId = p.url().split("/track/")[1];

// guided Track: stays on a stage until Next
await p.waitForSelector("text=Stage 1 of 7");
for (let i = 2; i <= 7; i++) {
  await p.locator("main button", { hasText: /Next:/ }).first().click();
  await p.waitForSelector("text=Moving to the stage", { state: "detached", timeout: 15000 });
  await p.waitForSelector(`text=Stage ${i} of 7`);
  await p.waitForTimeout(500);
  await shot(p, `2-track-${i}`);
}

// dashboards
await p.goto(`${WEB}/ops/${runId}`);
await p.waitForSelector("text=Status overview");
await p.locator('input[type="range"]').fill("1500");
await p.waitForTimeout(1200);
await shot(p, "3-ops");
await p.goto(`${WEB}/results/${runId}`);
await p.waitForSelector("text=All metrics");
await p.waitForTimeout(1000);
await shot(p, "4-results");

// plan tomorrow: forecast, accuracy and staffing render, and rain changes the forecast
await p.goto(`${WEB}/plan`);
await p.waitForSelector("text=Staff per hour");
await p.getByRole("button", { name: "Rain all day" }).click();
await p.waitForSelector("text=Rain hours expect more orders");
await shot(p, "4b-plan");
await p.getByRole("link", { name: "Stock" }).click();
await p.waitForSelector("text=Stock per item");
// rain must change the forecast; the "plan a restock" warning depends on the day, so don't require it
const storeLine = () => p.locator("text=/units wanted, in/").first().textContent();
const dry = await storeLine();
await p.getByRole("button", { name: "Rain 5–10 pm" }).click();
await p.waitForFunction((before) => [...document.querySelectorAll("p")].some((e) => e.textContent.includes("units wanted, in") && e.textContent !== before), dry, { timeout: 30000 });
await shot(p, "4c-stock");

// ETA learning: precomputed weeks render and the metric switch works
await p.goto(`${WEB}/learn`);
await p.waitForSelector("text=Day by day");
await p.getByRole("button", { name: "ETA too early by" }).click();
await p.waitForSelector("text=the alarm watches this");
await shot(p, "4d-learn");

// two screens, synced
const p2 = await page();
await p.goto(`${WEB}/ops/${runId}`); await p.waitForSelector("text=Status overview");
await p2.goto(`${WEB}/track/${runId}`); await p2.waitForSelector("text=Stage 1 of 7");
await p2.getByRole("button", { name: "Free play" }).click();
await p.getByRole("button", { name: /Sync screens/ }).click();
await p2.getByRole("button", { name: /Sync screens/ }).click();
await p.waitForTimeout(1200);
await p.locator('input[type="range"]').fill("2520");
await p.waitForTimeout(1500);
const c1 = await p.locator("span.num.w-\\[70px\\]").textContent();
const c2 = await p2.locator("span.num.w-\\[70px\\]").textContent();
console.log("synced clocks:", c1, c2, c1 === c2 ? "(match)" : "(DIFFERENT)");
if (c1 !== c2) errors.push(`sync clocks differ: ${c1} vs ${c2}`);

// all three disruptions
const res = await fetch(`${API}/api/runs`, {
  method: "POST", headers: { "content-type": "application/json" },
  body: JSON.stringify({
    seed: 4242,
    customer_order: { lat: 12.975, lng: 77.605, items: [{ sku: "DY01", qty: 1 }, { sku: "FV02", qty: 1 }, { sku: "SN03", qty: 1 }] },
    disruptions: [{ type: "rain" }, { type: "riders" }, { type: "stockout" }],
  }),
});
const dis = (await res.json()).runId;
await p.goto(`${WEB}/track/${dis}`);
await p.waitForSelector("text=Stage 1 of 7");
for (let i = 2; i <= 5; i++) {
  await p.locator("main button", { hasText: /Next:/ }).first().click();
  await p.waitForSelector("text=Moving to the stage", { state: "detached", timeout: 15000 });
}
await shot(p, "5-disrupted-track");
await p.goto(`${WEB}/ops/${dis}`);
await p.waitForSelector("text=Status overview");
await p.locator('input[type="range"]').fill("2200");
await p.waitForTimeout(1500);
await shot(p, "6-disrupted-ops", false);

await b.close();
console.log("runs", runId, dis, "| screenshots in", out);
console.log(errors.length ? `ERRORS: ${JSON.stringify(errors.slice(0, 10))}` : "no page or console errors");
process.exit(errors.length ? 1 : 0);
