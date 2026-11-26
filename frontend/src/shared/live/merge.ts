// Gap-free live updates: subscribe first, buffer events, fetch a snapshot, then apply only
// events whose entity version is newer than what the snapshot (or an earlier event) showed.

export interface LiveEvent {
  event_id: string;
  type: string;
  entity_type: string;
  entity_id: string;
  version: number;
  occurred_at?: string;
  order_id?: string | null;
  rider_id?: string | null;
  store_id?: string | null;
  customer_id?: string | null;
  payload?: Record<string, unknown>;
}

export interface EntityVersion {
  entity_type: string;
  entity_id: string;
  version: number;
}

export const entityKey = (t: string, id: string) => `${t}:${id}`;

export class LiveMerger {
  private versions = new Map<string, number>();
  private seen = new Set<string>();
  private buffer: LiveEvent[] = [];
  private buffering = true;

  /** Call when a (re)connection is ready: start buffering until the snapshot arrives. */
  startBuffering() {
    this.buffering = true;
    this.buffer = [];
  }

  get isBuffering() {
    return this.buffering;
  }

  /** Returns the event if it should be applied now, or null (buffered, duplicate or stale). */
  push(ev: LiveEvent): LiveEvent | null {
    if (this.buffering) {
      this.buffer.push(ev);
      return null;
    }
    return this.accept(ev);
  }

  /** Record snapshot versions, stop buffering, return buffered events that are newer. */
  applySnapshot(entities: EntityVersion[]): LiveEvent[] {
    for (const e of entities) this.note(e.entity_type, e.entity_id, e.version);
    this.buffering = false;
    const out: LiveEvent[] = [];
    for (const ev of this.buffer) {
      const a = this.accept(ev);
      if (a) out.push(a);
    }
    this.buffer = [];
    return out;
  }

  known(t: string, id: string): number | undefined {
    return this.versions.get(entityKey(t, id));
  }

  private note(t: string, id: string, v: number) {
    const k = entityKey(t, id);
    const cur = this.versions.get(k);
    if (cur === undefined || v > cur) this.versions.set(k, v);
  }

  private accept(ev: LiveEvent): LiveEvent | null {
    if (this.seen.has(ev.event_id)) return null;
    this.seen.add(ev.event_id);
    if (this.seen.size > 5000) this.seen = new Set([...this.seen].slice(-2500));
    const k = entityKey(ev.entity_type, ev.entity_id);
    const cur = this.versions.get(k);
    if (cur !== undefined && ev.version <= cur) return null; // older or equal: never undo newer state
    this.versions.set(k, ev.version);
    return ev;
  }
}
