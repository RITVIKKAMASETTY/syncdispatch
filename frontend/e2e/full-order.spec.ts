// One order across all four screens with road maps, checking LIVE updates (no reloads).
// Run twice: with live OSRM, and with live routing forced down (matching matrix fallback).
import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";

const API = process.env.E2E_API_URL ?? "http://127.0.0.1:8100";
const LIVE = { timeout: 10_000 }; // shorter than every polling fallback: proves WebSocket updates

async function signIn(page: Page, path: string, testId: string) {
  await page.goto(path);
  await page.getByTestId(testId).click();
  await expect(page.getByTestId("live-status")).toHaveAttribute("data-status", "live", { timeout: 15_000 });
}

async function opsToken(request: APIRequestContext): Promise<string> {
  return (await (await request.post(`${API}/api/v1/auth/demo-login`, { data: { role: "ops", subject_id: "ops" } })).json()).token;
}

async function setRoutingFault(request: APIRequestContext, mode: "none" | "fail") {
  const r = await request.post(`${API}/api/v1/ops/dev/routing-fault`, {
    data: { mode },
    headers: { Authorization: `Bearer ${await opsToken(request)}`, "Idempotency-Key": `e2e-${mode}-${Date.now()}` },
  });
  expect(r.ok()).toBeTruthy();
}

async function mapReady(page: Page, testId: string) {
  const m = page.getByTestId(testId);
  await expect(m).toHaveAttribute("data-ready", "true", { timeout: 20_000 });
  return m;
}

async function flow(browser: Browser, request: APIRequestContext, o: { rider: string; customer: string; delivered: string; fallback: boolean }) {
  const ctx = await browser.newContext();
  const ops = await ctx.newPage();
  const rider = await ctx.newPage();
  const customer = await ctx.newPage();
  const store = await ctx.newPage();

  await signIn(ops, "/ops", "login-ops");
  await signIn(rider, "/rider", `login-${o.rider}`);
  await rider.getByTestId("go-on-duty").click();
  await expect(rider.getByTestId("rider-status")).toHaveText("Available");

  await signIn(customer, "/customer", `login-${o.customer}`);
  await customer.getByTestId("search").fill("Toned Milk");
  await customer.locator("[data-testid^=add-]").first().click();
  await customer.getByTestId("go-cart").click();
  await customer.getByTestId("place-order").click();
  const detail = customer.getByTestId("order-detail");
  await expect(detail).toHaveAttribute("data-status", "CONFIRMED");
  await expect(customer.getByTestId("eta")).toContainText(o.fallback ? "saved road matrix" : "live road routing");

  // customer map: own store -> delivery point, planned road route (or honestly unavailable)
  const cm = await mapReady(customer, "road-map-customer");
  if (o.fallback) {
    await expect(customer.getByTestId("route-unavailable")).toBeVisible();
  } else {
    await expect(cm).toHaveAttribute("data-routes", "1");
  }
  await expect(customer.getByText("© OpenStreetMap contributors").first()).toBeVisible();

  const tok = await opsToken(request);
  const ov = await (await request.get(`${API}/api/v1/ops/overview`, { headers: { Authorization: `Bearer ${tok}` } })).json();
  const order = ov.orders.find((x: { customer_id: string; status: string }) => x.customer_id === o.customer && x.status !== "DELIVERED");
  const storeId: string = order.store_id;
  await expect(ops.getByTestId(`ops-order-${order.id}`)).toBeVisible(LIVE);

  // rider: offer live, accept, own route on the map
  await expect(rider.getByTestId("offer-card")).toBeVisible(LIVE);
  await rider.getByTestId("accept-offer").click();
  await expect(rider.getByTestId("active-task")).toHaveAttribute("data-status", "ACCEPTED");
  const rm = await mapReady(rider, "road-map-rider");
  if (!o.fallback) await expect(rm).toHaveAttribute("data-routes", "2");

  // store: queue + map with the assigned rider
  await signIn(store, "/store", `login-${storeId}`);
  const ticket = store.getByTestId(`ticket-${order.id}`);
  await expect(ticket).toBeVisible(LIVE);
  await store.getByTestId("tab-map").click();
  const sm = await mapReady(store, "road-map-store");
  await expect(store.locator(`.hs-marker-rider[data-id="${o.rider}"]`)).toHaveCount(1);
  if (!o.fallback) await expect(sm).toHaveAttribute("data-routes", "2");
  await store.getByRole("button", { name: "Order queue" }).click();
  await ticket.getByTestId("start-picking").click();
  await expect(customer.locator('[data-key="PICKING"]')).toHaveAttribute("data-state", "done", LIVE);

  await rider.getByTestId("mark-arrived").click();
  await expect(rider.getByTestId("collect")).toBeDisabled();
  const boxes = ticket.locator("[data-testid^=pick-] input");
  const n = await boxes.count();
  for (let i = 0; i < n; i++) {
    await boxes.nth(i).check();
    await expect(boxes.nth(i)).toBeChecked();
  }
  await ticket.getByTestId("mark-packed").click();
  await expect(rider.getByTestId("collect")).toBeEnabled(LIVE);
  await rider.getByTestId("collect").click();
  await expect(detail).toHaveAttribute("data-status", "PICKED_UP", LIVE);
  await rider.getByTestId("mark-delivered").click();
  await expect(rider.getByTestId("rider-status")).toHaveText("Available");
  await expect(detail).toHaveAttribute("data-status", "DELIVERED", LIVE);
  await expect(ops.getByTestId("kpi-delivered")).toHaveText(o.delivered, LIVE);

  // ops map: everything, plus routing status
  await ops.getByText("Location view").click();
  await mapReady(ops, "road-map-ops");
  await expect(ops.getByTestId("routing-status")).toContainText("routing preview");
  await ctx.close();
}

test.describe.serial("one order, four screens, road maps", () => {
  test("with live OSRM", async ({ browser, request }) => {
    await setRoutingFault(request, "none");
    await flow(browser, request, { rider: "R01", customer: "C01", delivered: "1", fallback: false });
  });

  test("with live routing down (matching matrix fallback)", async ({ browser, request }) => {
    // R01 from the first run is now the longest-idle rider; take it off duty so R02 gets the offer
    const tok = (await (await request.post(`${API}/api/v1/auth/demo-login`, { data: { role: "rider", subject_id: "R01" } })).json()).token;
    const off = await request.post(`${API}/api/v1/rider/duty/off`, { data: {}, headers: { Authorization: `Bearer ${tok}`, "Idempotency-Key": `e2e-off-${Date.now()}` } });
    expect(off.ok()).toBeTruthy();
    await setRoutingFault(request, "fail");
    try {
      await flow(browser, request, { rider: "R02", customer: "C02", delivered: "2", fallback: true });
    } finally {
      await setRoutingFault(request, "none");
    }
  });
});
