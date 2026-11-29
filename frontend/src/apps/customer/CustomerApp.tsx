import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, api, newKey } from "../../shared/api/client";
import type { Catalog, Location, Order, OrderList, Product } from "../../shared/api/types";
import { useSession } from "../../shared/auth/session";
import { LoginGate } from "../../shared/components/LoginGate";
import { Shell, TabBar } from "../../shared/components/Shell";
import { Timeline } from "../../shared/components/Timeline";
import * as I from "../../shared/components/icons";
import { useToast } from "../../shared/components/toast";
import { Button, Chip, Empty, ErrorState, InlineError, Loading } from "../../shared/components/ui";
import { useLive } from "../../shared/live/useLive";
import { DASH, MODE_TEXT, clock, minutesUntil, money, orderLabel, orderTone, shortId } from "../../shared/util/format";
import { RoadMap, type RoadMapData } from "../../shared/map/RoadMap";
import { useCart, type Cart } from "./cart";
import { ConditionsBanner, HoldCard, RecoveryCard } from "../../shared/components/step6";

export default function CustomerApp() {
  return (
    <LoginGate role="customer">
      <CustomerHome />
    </LoginGate>
  );
}

type Tab = "shop" | "cart" | "orders";

function CustomerHome() {
  const s = useSession("customer")!;
  const cid = s.subjectId;
  const [tab, setTab] = useState<Tab>("shop");
  const [openOrder, setOpenOrder] = useState<string | null>(null);
  const cart = useCart(cid);
  const location = useLocation(cid);
  const toast = useToast();
  const ordersKey = ["customer", cid, "orders"];

  const live = useLive({
    role: "customer",
    enabled: true,
    snapshotKeys: [ordersKey],
    versionsFrom: (get) =>
      ((get(ordersKey) as OrderList | undefined)?.orders ?? []).map((o) => ({ entity_type: "order", entity_id: o.id, version: o.version })),
    invalidate: (ev) => [ordersKey, ["customer", cid, "order", ev.order_id ?? ev.entity_id]],
    onEvent: (ev) => {
      if (ev.type === "OrderStatusChanged" && ev.payload?.status) toast(`Order ${shortId(String(ev.order_id))}: ${orderLabel(String(ev.payload.status))}`);
      if (ev.type === "OrderRiderAssigned") toast("A rider is on the way to the store", "ok");
      if (ev.type === "OrderRunningLate") toast("Your order is running late. We updated the ETA.", "bad");
    },
  });

  return (
    <Shell
      role="customer"
      live={live.status}
      narrow
      tabbar={
        <TabBar
          value={tab}
          onChange={(t) => { setTab(t as Tab); setOpenOrder(null); }}
          items={[
            { id: "shop", label: "Shop", icon: <I.Bag size={20} /> },
            { id: "cart", label: "Cart", icon: <I.Cart size={20} />, badge: cart.count },
            { id: "orders", label: "Orders", icon: <I.Receipt size={20} /> },
          ]}
        />
      }
    >
      {tab === "shop" && <Shop location={location} cart={cart} onCart={() => setTab("cart")} />}
      {tab === "cart" && (
        <CartView cid={cid} location={location} cart={cart} onPlaced={(id) => { setTab("orders"); setOpenOrder(id); }} onShop={() => setTab("shop")} />
      )}
      {tab === "orders" &&
        (openOrder ? <OrderDetail cid={cid} id={openOrder} onBack={() => setOpenOrder(null)} /> : <Orders cid={cid} onOpen={setOpenOrder} />)}
    </Shell>
  );
}

// ------------------------------------------------------------------ location

function useLocation(cid: string) {
  const locs = useQuery({ queryKey: ["customer", "locations"], queryFn: () => api.get<Location[]>("/customer/locations", "customer") });
  const k = `hs.loc.${cid}`;
  const [loc, setLoc] = useState<string>(() => localStorage.getItem(k) ?? cid);
  useEffect(() => localStorage.setItem(k, loc), [k, loc]);
  return { locs, loc, setLoc };
}

type Loc = ReturnType<typeof useLocation>;

function LocationBar({ location }: { location: Loc }) {
  const { locs, loc, setLoc } = location;
  return (
    <label className="loc-bar">
      <I.Pin size={18} />
      <span className="sr-only">Delivery location</span>
      <select value={loc} onChange={(e) => setLoc(e.target.value)} data-testid="location-select">
        {(locs.data ?? []).map((l) => (
          <option key={l.id} value={l.id}>Deliver to {l.area} · {l.id}</option>
        ))}
        {!locs.data && <option>{locs.isError ? "Locations unavailable" : "Loading locations…"}</option>}
      </select>
    </label>
  );
}

// ------------------------------------------------------------------ shop

const CAT_HUE: Record<string, number> = {
  "Fruits & Vegetables": 120, "Dairy & Eggs": 200, Bakery: 30, Snacks: 15, Beverages: 260, Staples: 45, Household: 180, "Personal Care": 320,
};

function useDebounced<T>(v: T, ms = 250) {
  const [d, setD] = useState(v);
  useEffect(() => {
    const t = setTimeout(() => setD(v), ms);
    return () => clearTimeout(t);
  }, [v, ms]);
  return d;
}

function Shop({ location, cart, onCart }: { location: Loc; cart: Cart; onCart: () => void }) {
  const [q, setQ] = useState("");
  const [cat, setCat] = useState<string | null>(null);
  const [shown, setShown] = useState(40);
  const dq = useDebounced(q);
  useEffect(() => setShown(40), [dq, cat]);
  const catalog = useQuery({
    queryKey: ["customer", "catalog", dq, cat],
    queryFn: () => {
      const p = new URLSearchParams({ limit: "200" });
      if (dq) p.set("q", dq);
      if (cat) p.set("category", cat);
      return api.get<Catalog>(`/customer/catalog?${p}`, "customer");
    },
    placeholderData: (prev) => prev,
  });

  return (
    <div className="stack">
      <LocationBar location={location} />
      <div className="search">
        <I.Search size={16} />
        <input className="input" placeholder="Search 200 products" value={q} onChange={(e) => setQ(e.target.value)} data-testid="search" />
      </div>
      <div className="filter-chips" role="tablist">
        <button className={!cat ? "on" : ""} onClick={() => setCat(null)}>All</button>
        {(catalog.data?.categories ?? []).map((c) => (
          <button key={c} className={cat === c ? "on" : ""} onClick={() => setCat(c)}>{c}</button>
        ))}
      </div>
      {catalog.isPending && <Loading rows={4} label="Loading products" />}
      {catalog.isError && <ErrorState error={catalog.error} onRetry={() => catalog.refetch()} />}
      {catalog.data && catalog.data.items.length === 0 && (
        <Empty title="No products found" icon={<I.Search size={24} />}>No store has that in stock right now. Try another search.</Empty>
      )}
      {catalog.data && catalog.data.items.length > 0 && (
        <>
          <div className="row between small muted">
            <span>{catalog.data.total} products in stock in at least one store</span>
            {catalog.isFetching && <span className="spin" style={{ width: 14, height: 14, borderWidth: 2 }} />}
          </div>
          <div className="product-grid">
            {catalog.data.items.slice(0, shown).map((p) => (
              <ProductCard key={p.sku} p={p} qty={cart.qtyOf(p.sku)} onQty={(n) => cart.setQty(p, n)} />
            ))}
          </div>
          {catalog.data.items.length > shown && (
            <Button block onClick={() => setShown((n) => n + 40)}>
              Show more ({catalog.data.items.length - shown} left)
            </Button>
          )}
        </>
      )}
      {cart.count > 0 && (
        <div className="checkout-bar">
          <span className="grow"><b>{cart.count} item{cart.count > 1 ? "s" : ""}</b> · {money(cart.total)}</span>
          <Button variant="primary" onClick={onCart} data-testid="go-cart">View cart</Button>
        </div>
      )}
    </div>
  );
}

function ProductCard({ p, qty, onQty }: { p: Product; qty: number; onQty: (n: number) => void }) {
  const hue = CAT_HUE[p.category] ?? 230;
  const max = Math.min(20, p.max_available);
  const letters = p.name.split(" ").filter((w) => /^[A-Za-z]/.test(w)).slice(0, 2).map((w) => w[0]).join("");
  return (
    <div className="product" data-testid={`product-${p.sku}`}>
      <div className="thumb" style={{ background: `hsl(${hue} 80% 95%)`, color: `hsl(${hue} 55% 38%)` }}>{letters}</div>
      <div>
        <div className="name">{p.name}</div>
        <div className="meta">{p.stores_in_stock} store{p.stores_in_stock > 1 ? "s" : ""} · up to {p.max_available}</div>
      </div>
      <div className="row between">
        <span className="price">{money(p.price_paise)}</span>
        {qty === 0 ? (
          <button className="add-btn" onClick={() => onQty(1)} data-testid={`add-${p.sku}`}>ADD</button>
        ) : (
          <span className="stepper">
            <button onClick={() => onQty(qty - 1)} aria-label="Remove one">−</button>
            <span>{qty}</span>
            <button onClick={() => onQty(qty + 1)} disabled={qty >= max} aria-label="Add one">+</button>
          </span>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ cart & checkout

function CartView({ cid, location, cart, onPlaced, onShop }: {
  cid: string; location: Loc; cart: Cart; onPlaced: (id: string) => void; onShop: () => void;
}) {
  const qc = useQueryClient();
  const { loc } = location;
  const keyRef = useRef<string>(newKey());
  const c = cart.cart;
  const cats = [...new Set(c.lines.map((l) => l.category))];
  const subs = useQuery({
    queryKey: ["customer", "catalog-subs", cats.join("|")],
    queryFn: async () => {
      const res = await Promise.all(cats.map((cat) => api.get<Catalog>(`/customer/catalog?limit=200&category=${encodeURIComponent(cat)}`, "customer")));
      return res.flatMap((r) => r.items);
    },
    enabled: c.mode === "SUBSTITUTE" && cats.length > 0,
  });

  const body = {
    location_id: loc,
    items: c.lines.map((l) => ({ sku: l.sku, qty: l.qty, substitute_sku: c.mode === "SUBSTITUTE" ? l.substitute_sku ?? null : null })),
    missing_item_mode: c.mode,
    missing_item_backup: c.mode === "SUBSTITUTE" || c.mode === "ASK_ME" ? c.backup : null,
  };
  const place = useMutation({
    // Step 6 two-step checkout: hold the items and show the ETA and choices; the customer confirms on the next screen
    mutationFn: () => api.cmd<Order>("/customer/checkout/hold", "customer", body, keyRef.current),
    onSuccess: (o) => {
      keyRef.current = newKey();
      cart.clear();
      qc.invalidateQueries({ queryKey: ["customer", cid, "orders"] });
      qc.invalidateQueries({ queryKey: ["customer", "catalog"] });
      onPlaced(o.id);
    },
  });
  // a different cart is a different request: use a new idempotency key
  useEffect(() => {
    keyRef.current = newKey();
    place.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(body)]);

  const needSubs = c.mode === "SUBSTITUTE" && c.lines.some((l) => !l.substitute_sku);

  if (c.lines.length === 0)
    return (
      <Empty title="Your cart is empty" icon={<I.Cart size={24} />}>
        <div style={{ marginTop: 10 }}><Button variant="primary" onClick={onShop}>Browse products</Button></div>
      </Empty>
    );

  return (
    <div className="stack">
      <h1>Cart</h1>
      <ConditionsBanner role="customer" />
      <LocationBar location={location} />
      <section className="card">
        {c.lines.map((l) => (
          <div className="cart-line" key={l.sku}>
            <div className="grow">
              <div className="strong">{l.name}</div>
              <div className="small muted">{money(l.price_paise)} each</div>
            </div>
            <span className="stepper">
              <button onClick={() => cart.setQty(l, l.qty - 1)} aria-label="Remove one">−</button>
              <span>{l.qty}</span>
              <button onClick={() => cart.setQty(l, l.qty + 1)} disabled={l.qty >= l.max} aria-label="Add one">+</button>
            </span>
            <span className="strong nowrap" style={{ width: 70, textAlign: "right" }}>{money(l.price_paise * l.qty)}</span>
          </div>
        ))}
        <hr className="divider" />
        <div className="row between"><span className="strong">Total</span><span className="strong">{money(cart.total)}</span></div>
      </section>

      <section className="card stack-sm">
        <h2>If an item is missing</h2>
        <p className="small subtle">Saved with your order. The store uses it if something turns out to be unavailable.</p>
        {(Object.keys(MODE_TEXT) as (keyof typeof MODE_TEXT)[]).map((m) => (
          <label key={m} className={`choice ${c.mode === m ? "on" : ""}`}>
            <input type="radio" name="mode" checked={c.mode === m} onChange={() => cart.setMode(m as Cart["cart"]["mode"])} data-testid={`mode-${m}`} />
            <span><span className="t">{MODE_TEXT[m].title}</span><br /><span className="d">{MODE_TEXT[m].desc}</span></span>
          </label>
        ))}
        {c.mode === "SUBSTITUTE" && (
          <div className="stack-sm" style={{ marginTop: 6 }}>
            <div className="section-title">Substitute for each item</div>
            {subs.isPending && <Loading label="Loading options" />}
            {c.lines.map((l) => (
              <div className="field" key={l.sku}>
                <label>{l.name}</label>
                <select className="select" value={l.substitute_sku ?? ""} onChange={(e) => cart.setSubstitute(l.sku, e.target.value)}>
                  <option value="">Choose a substitute…</option>
                  {(subs.data ?? []).filter((p) => p.category === l.category && p.sku !== l.sku).map((p) => (
                    <option key={p.sku} value={p.sku}>{p.name} · {money(p.price_paise)}</option>
                  ))}
                </select>
              </div>
            ))}
          </div>
        )}
        {(c.mode === "SUBSTITUTE" || c.mode === "ASK_ME") && (
          <div className="field" style={{ marginTop: 6 }}>
            <label>Backup if that doesn't work</label>
            <div className="seg">
              {(["SEND_REST", "CANCEL"] as const).map((b) => (
                <button key={b} className={c.backup === b ? "on" : ""} onClick={() => cart.setBackup(b)}>{MODE_TEXT[b].title}</button>
              ))}
            </div>
          </div>
        )}
      </section>

      {place.error && <CheckoutError error={place.error} />}
      <div className="checkout-bar">
        <span className="grow"><b>{money(cart.total)}</b><span className="small" style={{ color: "#b9bcd6", display: "block" }}>Pay on delivery · simulation</span></span>
        <Button variant="primary" size="lg" loading={place.isPending} disabled={needSubs} onClick={() => place.mutate()} data-testid="place-order">
          Hold items & review
        </Button>
      </div>
      {needSubs && <p className="small muted">Choose a substitute for every item, or pick another option.</p>}
    </div>
  );
}

function CheckoutError({ error }: { error: unknown }) {
  if (error instanceof ApiError && error.code === "NO_SINGLE_STORE") {
    const shortages = (error.details.shortages ?? {}) as Record<string, Record<string, number>>;
    const names = (error.details.names ?? {}) as Record<string, string>;
    return (
      <div className="banner bad" role="alert" data-testid="no-single-store" style={{ alignItems: "flex-start" }}>
        <I.Alert size={18} />
        <div className="stack-sm">
          <b>No single store has your whole cart.</b>
          <span className="small">We deliver each order from one store. Reduce or remove these items:</span>
          {Object.entries(shortages).map(([store, lines]) => (
            <div key={store} className="small">
              <b>Store {store}</b> is short of:{" "}
              {Object.entries(lines).map(([sku, n]) => `${names[sku] ?? sku} (${n})`).join(", ")}
            </div>
          ))}
        </div>
      </div>
    );
  }
  if (error instanceof ApiError && (error.code === "LATER_SLOT_OFFERED" || error.code === "INTAKE_PAUSED")) {
    const at = error.details.later_slot_at as string | undefined;
    return (
      <div className="banner warn" role="alert" data-testid="later-slot" style={{ alignItems: "flex-start" }}>
        <I.Clock size={18} />
        <div className="stack-sm">
          <b>{error.message}</b>
          {at && <span className="small">A later slot from about {clock(at)} may be possible. It is <b>not confirmed</b> and nothing was reserved.</span>}
          <span className="small muted">{((error.details.reasons as string[]) ?? []).map((r) => r.replaceAll("_", " ")).join(" · ")}</span>
        </div>
      </div>
    );
  }
  return <InlineError error={error} />;
}

// ------------------------------------------------------------------ orders

function Orders({ cid, onOpen }: { cid: string; onOpen: (id: string) => void }) {
  const q = useQuery({ queryKey: ["customer", cid, "orders"], queryFn: () => api.get<OrderList>("/customer/orders", "customer"), refetchInterval: 30_000 });
  if (q.isPending) return <Loading rows={3} label="Loading orders" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (q.data.orders.length === 0) return <Empty title="No orders yet" icon={<I.Receipt size={24} />}>Your orders will show here with live status.</Empty>;
  return (
    <div className="stack">
      <h1>Your orders</h1>
      {q.data.orders.map((o) => (
        <button key={o.id} className="order-row" onClick={() => onOpen(o.id)} data-testid={`order-${o.id}`}>
          <span className="avatar"><I.Bag size={18} /></span>
          <span className="grow">
            <span className="row between"><span className="strong mono">{shortId(o.id)}</span><Chip tone={orderTone(o.status)}>{orderLabel(o.status)}</Chip></span>
            <span className="small muted">{o.items.length} item{o.items.length > 1 ? "s" : ""} · {money(o.total_paise)} · {clock(o.created_at)}</span>
          </span>
        </button>
      ))}
    </div>
  );
}

function EtaHero({ o }: { o: Order }) {
  if (o.status === "DELIVERED")
    return <div className="eta-hero done"><span className="label">Delivered</span><span className="big">{clock(o.delivered_at)}</span><span className="label">Enjoy! First ETA was {clock(o.first_eta_at)}.</span></div>;
  if (o.status === "CANCELLED")
    return <div className="eta-hero cancelled"><span className="label">Cancelled</span><span className="big">{clock(o.cancelled_at)}</span><span className="label">Reserved stock was released.</span></div>;
  if (!o.eta_at)
    return <div className="eta-hero unavailable" data-testid="eta"><span className="label">Arriving</span><span className="big">ETA unavailable</span><span className="label">Your order is saved. Routing is temporarily unavailable.</span></div>;
  // Step 5: the ETA shown at order time may come from the customer ETA model; later it changes only for updates of
  // 3 minutes or more, so the shown time does not jump just because the method differs.
  const model = o.customer_eta_at ?? null;
  const shown = model && Math.abs(new Date(o.eta_at).getTime() - new Date(model).getTime()) < 180_000 ? model : o.eta_at;
  const mins = minutesUntil(shown);
  return (
    <div className="eta-hero" data-testid="eta">
      <span className="label">{o.late ? "Running late · updated arrival" : "Arriving by"}</span>
      <span className="big">{clock(shown)}</span>
      <span className="label">
        {mins !== null && mins > 0 ? `about ${mins} min` : "any moment now"} · {o.eta_label === "estimate" ? "estimate" : "planned"} ({o.route_label})
      </span>
    </div>
  );
}

function OrderMap({ cid, id, version }: { cid: string; id: string; version: number }) {
  const q = useQuery({
    queryKey: ["customer", cid, "order", id, "map", version],
    queryFn: () => api.get<RoadMapData>(`/customer/orders/${id}/map`, "customer"),
    placeholderData: (prev) => prev,
  });
  return (
    <section className="card" data-testid="customer-map">
      <div className="card-head"><h2>Delivery route</h2><span className="tiny muted">planned road route</span></div>
      {q.isPending && <Loading label="Loading map" />}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Map unavailable" />}
      {q.data && <RoadMap role="customer" data={q.data} height={260} testId="road-map-customer" />}
    </section>
  );
}

function OrderDetail({ cid, id, onBack }: { cid: string; id: string; onBack: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [confirming, setConfirming] = useState(false);
  const key = useMemo(() => newKey(), [id]);
  const q = useQuery({
    queryKey: ["customer", cid, "order", id],
    queryFn: () => api.get<Order>(`/customer/orders/${id}`, "customer"),
    refetchInterval: 30_000,
  });
  const cancel = useMutation({
    mutationFn: () => api.cmd<Order>(`/customer/orders/${id}/cancel`, "customer", { reason: "customer_request" }, key),
    onSuccess: (o) => {
      qc.setQueryData(["customer", cid, "order", id], o);
      qc.invalidateQueries({ queryKey: ["customer", cid, "orders"] });
      setConfirming(false);
      toast("Order cancelled", "ok");
    },
  });
  if (q.isPending) return <Loading label="Loading order" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const o = q.data;
  return (
    <div className="stack" data-testid="order-detail" data-status={o.status}>
      <div className="row">
        <button className="btn btn-ghost btn-sm" onClick={onBack}><I.Back size={14} /> Orders</button>
        <span className="grow" />
        <Chip tone={orderTone(o.status)} dot>{orderLabel(o.status)}</Chip>
      </div>
      <HoldCard o={o} onDone={() => qc.invalidateQueries({ queryKey: ["customer", cid] })} />
      <RecoveryCard orderId={o.id} />
      {o.status !== "HELD" && <EtaHero o={o} />}
      {o.status !== "HELD" && <OrderMap cid={cid} id={o.id} version={o.version} />}
      {o.late && o.status !== "DELIVERED" && <div className="banner warn small"><I.Clock size={16} /> Later than first promised ({clock(o.first_eta_at)}). Sorry about that.</div>}
      <section className="card">
        <div className="card-head"><h2>Status</h2><span className="small muted mono">{shortId(o.id)}</span></div>
        <Timeline items={o.timeline} />
        {o.assignment && ["ACCEPTED", "AT_STORE", "COLLECTED"].includes(o.assignment.status) && (
          <p className="small subtle" style={{ marginTop: 4 }}><I.Bike size={14} /> {o.assignment.rider_name}</p>
        )}
      </section>
      <section className="card">
        <div className="card-head"><h2>Items</h2><span className="small muted">from {o.store_name}</span></div>
        {o.items.map((i) => (
          <div className="cart-line" key={i.id}>
            <span className="grow">
              {i.name} <span className="muted">× {i.qty}</span>
              {i.substitute_name && <span className="tiny muted" style={{ display: "block" }}>Substitute: {i.substitute_name}</span>}
            </span>
            <span>{money(i.price_paise * i.qty)}</span>
          </div>
        ))}
        <hr className="divider" />
        <div className="row between small"><span className="muted">If missing</span><span>{MODE_TEXT[o.missing_item_mode]?.title ?? o.missing_item_mode}{o.missing_item_backup ? ` · backup: ${MODE_TEXT[o.missing_item_backup]?.title}` : ""}</span></div>
        <div className="row between small"><span className="muted">Deliver to</span><span>{o.delivery_label}</span></div>
        <div className="row between small"><span className="muted">First ETA</span><span>{o.first_eta_at ? `${clock(o.first_eta_at)} (${o.first_eta_label})` : DASH}</span></div>
        <div className="row between" style={{ marginTop: 6 }}><span className="strong">Total</span><span className="strong">{money(o.total_paise)}</span></div>
      </section>
      {o.cancellable && !confirming && (
        <Button variant="danger" block onClick={() => setConfirming(true)} data-testid="cancel-order">Cancel order</Button>
      )}
      {confirming && (
        <div className="card stack-sm">
          <b>Cancel this order?</b>
          <span className="small subtle">Reserved items go back to the store.</span>
          <InlineError error={cancel.error} />
          <div className="row">
            <Button block onClick={() => setConfirming(false)}>Keep order</Button>
            <Button variant="danger" block loading={cancel.isPending} onClick={() => cancel.mutate()} data-testid="confirm-cancel">Yes, cancel</Button>
          </div>
        </div>
      )}
    </div>
  );
}
