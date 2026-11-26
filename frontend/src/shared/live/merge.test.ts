import { describe, expect, it } from "vitest";
import { LiveMerger, type LiveEvent } from "./merge";

const ev = (id: string, entity: string, version: number): LiveEvent => ({
  event_id: id,
  type: "OrderStatusChanged",
  entity_type: "order",
  entity_id: entity,
  version,
});

describe("LiveMerger", () => {
  it("buffers until the snapshot, then applies only newer versions", () => {
    const m = new LiveMerger();
    m.startBuffering();
    expect(m.push(ev("e1", "o1", 2))).toBeNull();
    expect(m.push(ev("e2", "o1", 4))).toBeNull();
    expect(m.push(ev("e3", "o2", 1))).toBeNull();
    const applied = m.applySnapshot([{ entity_type: "order", entity_id: "o1", version: 3 }]);
    expect(applied.map((e) => e.event_id)).toEqual(["e2", "e3"]);
  });

  it("ignores duplicates and older events after going live", () => {
    const m = new LiveMerger();
    m.startBuffering();
    m.applySnapshot([{ entity_type: "order", entity_id: "o1", version: 5 }]);
    expect(m.push(ev("a", "o1", 5))).toBeNull();
    expect(m.push(ev("b", "o1", 4))).toBeNull();
    expect(m.push(ev("c", "o1", 6))?.event_id).toBe("c");
    expect(m.push(ev("c", "o1", 6))).toBeNull();
    expect(m.known("order", "o1")).toBe(6);
  });

  it("re-buffers on reconnect without losing known versions", () => {
    const m = new LiveMerger();
    m.startBuffering();
    m.applySnapshot([{ entity_type: "order", entity_id: "o1", version: 2 }]);
    m.startBuffering();
    m.push(ev("x", "o1", 3));
    expect(m.applySnapshot([{ entity_type: "order", entity_id: "o1", version: 3 }])).toEqual([]);
  });
});
