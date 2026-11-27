// Friendly aliases over the types generated from the FastAPI OpenAPI schema.
import type { components } from "./schema";

type S = components["schemas"];
export type Role = "customer" | "store" | "rider" | "ops";
export type LoginResponse = S["LoginResponse"];
export type DemoSubjects = S["DemoSubjects"];
export type Product = S["ProductOut"];
export type Catalog = S["CatalogOut"];
export type Location = S["LocationOut"];
export type CheckoutIn = S["CheckoutIn"];
export type Order = S["OrderOut"];
export type OrderItem = S["OrderItemOut"];
export type OrderList = S["OrderList"];
export type TimelineEntry = S["TimelineEntry"];
export type StoreQueue = S["StoreQueue"];
export type InventoryOut = S["InventoryOut"];
export type InventoryLine = S["InventoryLine"];
export type RiderMe = S["RiderMe"];
export type Task = S["TaskOut"];
export type AcceptOut = S["AcceptOut"];
export type OpsOverview = S["OpsOverview"];
export type OpsHealth = S["OpsHealth"];
export type AlertOut = S["AlertOut"];
// Step 3 live replay
export type SimClock = S["SimClockOut"];
export type SimStatus = S["SimStatusOut"];
export type SimKpis = S["SimKpisOut"];
export type SimPositions = S["SimPositionsOut"];
