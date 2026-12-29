// End-to-end check of company setup (/setup): create a setup, add stores on the map, import a catalogue,
// edit a store layout, send a test order on those stores, read the go-live plan, then a phone-width pass.
// Usage: node e2e/setup_flow.mjs [base-url]      (default http://localhost:5180, the dev server)
// Each run creates one setup; the API allows 10 new setups per 10 minutes from one address.
// Screenshots go to e2e/out/setup/. Exits with code 1 if any step fails or any API call or console reports an error.
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import fs from "node:fs";

const BASE = process.argv[2] ?? "http://localhost:5180";
const OUT = fileURLToPath(new URL("./out/setup/", import.meta.url));
fs.mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
await ctx.grantPermissions(["clipboard-read", "clipboard-write"], { origin: BASE });
const page = await ctx.newPage();
const problems = [];
let expect4xx = false;
page.on("console", (m) => { if (m.type() === "error" && !(expect4xx && /status of 40[134]/.test(m.text()))) problems.push("console: " + m.text()); });
page.on("pageerror", (e) => problems.push("pageerror: " + e.message));
page.on("response", (r) => { if (r.url().includes("/api/") && r.status() >= 400 && !(expect4xx && [401, 403, 404].includes(r.status()))) problems.push(`http ${r.status()} ${r.request().method()} ${r.url()}`); });
page.on("dialog", (d) => d.accept());
const log = (...a) => console.log(...a);
const shot = async (n) => { await page.evaluate(() => scrollTo(0, 0)); await page.waitForTimeout(1300); await page.screenshot({ path: `${OUT}/${n}.png`, fullPage: true }); };
const saved = () => page.getByText("All changes saved").waitFor({ timeout: 15000 });
const t0 = Date.now();
const step = async (name, fn) => { const t = Date.now(); try { await fn(); log(`ok   ${name} (${Date.now() - t} ms)`); } catch (e) { log(`FAIL ${name}: ${e.message.split("\n").slice(0, 14).join("\n      ")}`); problems.push(`step ${name}: ${e.message.split("\n")[0]}`); await shot(`fail-${name.replace(/\W+/g, "-")}`); } };

let key = "";
await step("start panel", async () => {
  await page.goto(BASE + "/setup");
  await page.getByText("New setup").waitFor();
  await shot("01-start");
});

await step("wrong key is refused", async () => {
  expect4xx = true;
  await page.getByLabel("Your API key").fill("hsk_ws_0123456789_notarealkeyatall");
  await page.getByRole("button", { name: "Open", exact: true }).click();
  await page.getByText("That key doesn't open a setup").waitFor();
  await page.getByLabel("Your API key").fill("");
  expect4xx = false;
});

await step("create empty setup", async () => {
  await page.getByPlaceholder("e.g. QuickBasket").fill("Test Grocer");
  await page.getByRole("button", { name: /Create setup/ }).click();
  await page.getByText("Setup created. This is your API key.").waitFor();
  key = (await page.locator("p.font-mono").first().textContent()).trim();
  log("     key", key.slice(0, 18) + "…", "url", page.url());
  const stored = await page.evaluate(() => localStorage.getItem("hs.setup"));
  if (!stored?.includes(key)) throw new Error("key not saved in this browser");
  await page.getByRole("button", { name: "Copy key" }).click();
  await page.getByRole("button", { name: "Copied" }).waitFor();
  const clip = await page.evaluate(() => navigator.clipboard.readText());
  if (clip !== key) throw new Error("clipboard holds something else");
});

await step("add 3 stores by clicking the map", async () => {
  const map = page.locator(".leaflet-container").first();
  await map.waitFor();
  await page.waitForTimeout(900);
  for (const [dx, dy] of [[0, 0], [130, -70], [-150, 80]]) {
    const b = await map.boundingBox();
    await map.click({ position: { x: b.width / 2 + dx, y: b.height / 2 + dy } });
    await page.waitForTimeout(1000);
  }
  await page.getByText("3 stores").first().waitFor();
  await page.getByLabel("Store 1 name").fill("Koramangala");
  await page.getByLabel("Koramangala riders").fill("12");
  await saved();
  await shot("02-stores");
});

await step("save before leaving the page (keepalive)", async () => {
  await page.getByLabel("Store 2 name").fill("Indiranagar");
  await page.locator("aside").getByRole("link", { name: "Plug in" }).click();   // within the 0.7 s wait
  await page.waitForURL("**/integrate");
  await page.waitForTimeout(800);
  await page.goto(BASE + "/setup");
  await page.getByText("Setup for").waitFor();
  const v = await page.getByLabel("Store 2 name").inputValue();
  if (v !== "Indiranagar") throw new Error(`store 2 is "${v}" after coming back`);
});

await step("catalogue CSV import", async () => {
  await page.getByRole("button", { name: /Next: Catalogue/ }).click();
  await page.getByRole("button", { name: "Import CSV" }).click();
  const csv = [
    "sku,name,category,price,popularity",
    "MLK-1L,Toned milk 1 L,Dairy,56,10", "CRD-400,Curd 400 g,Dairy,45,7", "PNR-200,Paneer 200 g,Dairy,90,5",
    "BRD-400,Sandwich bread,Bakery,45,8", "BUN-4,Burger buns,Bakery,40,3",
    "CHP-52,Potato chips 52 g,Snacks,20,6", "NMK-150,\"Namkeen, spicy 150 g\",Snacks,35,4",
    "COK-750,Cola 750 ml,Drinks,40,6", "WTR-1L,Water 1 L,Drinks,20,9",
    "BAN-6,Bananas (6),Fruit,48,9", "APL-4,Apples (4),Fruit,120,4", "ONI-1K,Onions 1 kg,Vegetables,40,8",
  ].join("\n");
  await page.locator('[role="dialog"] textarea').fill(csv);
  await page.getByText("12 rows read").waitFor();
  await page.getByRole("button", { name: "Replace the list" }).click();
  await page.getByText("12 products").first().waitFor();
  await saved();
  await shot("03-catalogue");
});

await step("layout preview and edit", async () => {
  await page.getByRole("button", { name: /Next: Store layout/ }).click();
  await page.locator("svg .walk-draw").first().waitFor({ timeout: 10000 });
  const walk = async () => (await page.getByText("SyncDispatch walk").locator("xpath=..").textContent());
  const before = await walk();
  await page.getByLabel("Aisles", { exact: true }).fill("4");
  await page.getByLabel("Bays per aisle", { exact: true }).fill("10");
  await page.getByRole("radio", { name: "Centre" }).or(page.getByRole("button", { name: "Centre" })).first().click();
  await page.waitForTimeout(1200);
  const after = await walk();
  log("     walk before:", before.replace(/\s+/g, " "), "| after:", after.replace(/\s+/g, " "));
  await saved();
  await shot("04-layout");
});

await step("test order on our own stores", async () => {
  await page.getByRole("button", { name: /Next: Connect/ }).click();
  const [resp] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith("/api/v1/decide")),
    page.getByRole("button", { name: "Send test order" }).click(),
  ]);
  const body = await resp.json();
  log("     decide", resp.status(), JSON.stringify(body.workspace), "store:", body.decisions?.store?.name, "eta:", body.decisions?.eta?.promisedAt,
    "walk:", Math.round(body.decisions?.picking?.walkM), "m vs list", Math.round(body.decisions?.picking?.listOrderWalkM), "m");
  if (resp.status() !== 200) throw new Error("decide " + resp.status());
  if (body.workspace?.name !== "Test Grocer") throw new Error("not run on the workspace");
  if (!["Koramangala", "Indiranagar", "Store 3"].includes(body.decisions?.store?.name)) throw new Error("store is not one of ours");
  log("     pick order:", body.decisions.picking.sequence.join(" > "), "| skus:", body.decisions.picking.skus.join(", "), "| format:", body.decisions.picking.storeFormat);
  if (!body.decisions.picking.skus.every((s) => /^[A-Z]{3}-/.test(s))) throw new Error("picking used SKUs outside our catalogue");
  await page.getByText("What SyncDispatch decided for").waitFor();
  await shot("05-connect");
});

await step("go-live plan", async () => {
  await page.getByRole("button", { name: /Next: Go-live plan/ }).click();
  await page.getByText("Ready to start?").waitFor();
  const ready = await page.getByText("Everything the pilot needs is in place.").isVisible();
  log("     all checks ok:", ready);
  if (!ready) throw new Error("readiness checklist not complete");
  await shot("06-plan");
});

await step("back and forward buttons move between steps", async () => {
  await page.goBack();
  await page.getByText("Connect your apps").waitFor();
  await page.goForward();
  await page.getByText("Ready to start?").waitFor();
});

await step("reload keeps the setup and the step", async () => {
  await page.reload();
  await page.getByText("Ready to start?").waitFor();
  const name = await page.locator("h1").first().textContent();
  if (name !== "Test Grocer") throw new Error("h1 is " + name);
});

await step("phone width: every step fits", async () => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const s of ["stores", "catalog", "layout", "connect", "plan"]) {
    await page.goto(`${BASE}/setup?step=${s}`);
    await page.getByText("Setup for").waitFor();
    await page.waitForTimeout(900);
    const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    log(`     ${s}: overflow ${over}px`);
    if (over > 0) problems.push(`phone overflow on ${s}: ${over}px`);
    await shot(`07-phone-${s}`);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
});

await step("sign out, then open with the key", async () => {
  await page.goto(BASE + "/setup");
  await page.getByText("Setup for").waitFor();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByText("New setup").waitFor();
  if (await page.evaluate(() => localStorage.getItem("hs.setup"))) throw new Error("login still stored");
  await page.getByLabel("Your API key").fill(key);
  await page.getByRole("button", { name: "Open", exact: true }).click();
  await page.getByText("Setup for").waitFor();
  await page.getByText("3 stores").first().waitFor();
});

await step("integrate page links", async () => {
  await page.goto(BASE + "/integrate");
  await page.getByRole("link", { name: /Set up your stores/ }).click();
  await page.waitForURL("**/setup");
  await page.getByText("Setup for").waitFor();
});

log(`\n${problems.length ? "PROBLEMS:\n  " + problems.join("\n  ") : "no console errors, no failed API calls"}  (${((Date.now() - t0) / 1000).toFixed(1)} s)`);
await browser.close();
if (problems.length) process.exitCode = 1;
