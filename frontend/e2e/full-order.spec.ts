// One order across all four screens, checking that each screen updates LIVE (no reloads).
import { expect, test, type Page } from "@playwright/test";

const API = process.env.E2E_API_URL ?? "http://127.0.0.1:8100";
const LIVE = { timeout: 10_000 }; // shorter than every polling fallback: proves WebSocket updates

async function signIn(page: Page, path: string, testId: string) {
  await page.goto(path);
  await page.getByTestId(testId).click();
  await expect(page.getByTestId("live-status")).toHaveAttribute("data-status", "live", { timeout: 15_000 });
}

test("customer → store → rider → operations, all live", async ({ browser, request }) => {
  const ctx = await browser.newContext();
  const ops = await ctx.newPage();
  const rider = await ctx.newPage();
  const customer = await ctx.newPage();
  const store = await ctx.newPage();

  await signIn(ops, "/ops", "login-ops");
  await expect(ops.getByTestId("kpi-delivered")).toHaveText("0");

  await signIn(rider, "/rider", "login-R01");
  await rider.getByTestId("go-on-duty").click();
  await expect(rider.getByTestId("rider-status")).toHaveText("Available");

  // customer places an order
  await signIn(customer, "/customer", "login-C01");
  await customer.getByTestId("search").fill("Toned Milk");
  await customer.locator("[data-testid^=add-]").first().click();
  await customer.getByTestId("go-cart").click();
  await customer.getByTestId("place-order").click();
  const detail = customer.getByTestId("order-detail");
  await expect(detail).toHaveAttribute("data-status", "CONFIRMED");
  await expect(customer.getByTestId("eta")).toContainText("estimate");

  // find which store got the order (nearest with every item)
  const tok = (await (await request.post(`${API}/api/v1/auth/demo-login`, { data: { role: "ops", subject_id: "ops" } })).json()).token;
  const ov = await (await request.get(`${API}/api/v1/ops/overview`, { headers: { Authorization: `Bearer ${tok}` } })).json();
  const order = ov.orders[0];
  const storeId: string = order.store_id;

  // ops sees the order live
  await expect(ops.getByTestId(`ops-order-${order.id}`)).toBeVisible(LIVE);

  // rider gets the offer live and accepts
  await expect(rider.getByTestId("offer-card")).toBeVisible(LIVE);
  await rider.getByTestId("accept-offer").click();
  await expect(rider.getByTestId("active-task")).toHaveAttribute("data-status", "ACCEPTED");

  // store sees it and starts picking
  await signIn(store, "/store", `login-${storeId}`);
  const ticket = store.getByTestId(`ticket-${order.id}`);
  await expect(ticket).toBeVisible(LIVE);
  await ticket.getByTestId("start-picking").click();
  await expect(customer.locator('[data-key="PICKING"]')).toHaveAttribute("data-state", "done", LIVE);

  // rider arrives; collect is disabled with a reason until packed
  await rider.getByTestId("mark-arrived").click();
  await expect(rider.getByTestId("collect")).toBeDisabled();
  await expect(rider.getByTestId("collect-reason")).toContainText("not packed");

  // tick every item, pack
  const boxes = ticket.locator("[data-testid^=pick-] input");
  const n = await boxes.count();
  for (let i = 0; i < n; i++) {
    await boxes.nth(i).check();
    await expect(boxes.nth(i)).toBeChecked();
  }
  await ticket.getByTestId("mark-packed").click();
  await expect(store.getByTestId("lane-PACKED").getByTestId(`ticket-${order.id}`)).toBeVisible();

  // rider screen unlocks Collect live
  await expect(rider.getByTestId("collect")).toBeEnabled(LIVE);
  await rider.getByTestId("collect").click();
  await expect(customer.getByTestId("order-detail")).toHaveAttribute("data-status", "PICKED_UP", LIVE);
  await rider.getByTestId("mark-delivered").click();
  await expect(rider.getByTestId("rider-status")).toHaveText("Available");

  // customer and ops update live
  await expect(detail).toHaveAttribute("data-status", "DELIVERED", LIVE);
  await expect(customer.locator('[data-testid="timeline"] [data-state="done"]')).toHaveCount(6);
  await expect(ops.getByTestId("kpi-delivered")).toHaveText("1", LIVE);
  await ctx.close();
});
