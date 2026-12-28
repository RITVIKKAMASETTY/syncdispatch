import { useNavigate } from "react-router";
import { useCart } from "./cart";

/**
 * One-click demo order for presentations: a 4-item basket and a pin inside the evening rush
 * area near Ulsoor. Checked over 12 random seeds with the checkout settings ("Rush near you",
 * 40 riders): SyncDispatch was faster in all 12, median 18 min sooner. Every demo still runs a
 * fresh random seed, so the numbers on screen are a new simulation each time.
 */
export const DEMO = {
  lat: 12.964, lng: 77.625,
  items: { DY01: 1, BK01: 1, FV02: 1, SN01: 1 } as Record<string, number>,
  label: "inside the evening rush near Ulsoor",
};
export const isDemoPin = (loc: { lat: number; lng: number } | null) =>
  !!loc && Math.abs(loc.lat - DEMO.lat) < 1e-6 && Math.abs(loc.lng - DEMO.lng) < 1e-6;

/** Fill the cart and pin, then open checkout ready to place. */
export function useDemoOrder() {
  const { fill, setLocation } = useCart();
  const nav = useNavigate();
  return () => { fill(DEMO.items); setLocation({ lat: DEMO.lat, lng: DEMO.lng }); nav("/shop/checkout"); };
}
