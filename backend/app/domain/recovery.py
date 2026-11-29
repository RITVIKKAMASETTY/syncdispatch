"""Step 6 stock-out recovery (ruleset v2). Pure rules shared by the simulator and the live store/checkout services.

Missing or damaged during picking (after the shelf check confirmed it and the stock line was blocked):
  3. pre-approved named substitute available here (SUBSTITUTE) -> reserve and use it
  4. another single store with the WHOLE order whose trip passes capacity, Safety Guard and the 30-minute ETA
     -> reserve there BEFORE releasing the old items (picked items go back only after checking)
  5. no single store: a two-store split, only with the customer's consent and only when BOTH trips pass
  6. ASK_ME: show only valid options for up to 2 minutes; no reply -> the saved backup
     otherwise the saved choice (SEND_REST / CANCEL) or the substitute's backup
If sending the rest cannot be done safely the order is held and the customer is offered a later time or cancellation
(no reply within 2 minutes -> cancel). Replies are idempotent; a late reply never undoes a completed timeout.
"""
from __future__ import annotations

from dataclasses import dataclass, field

SEND_REST, CANCEL, SUBSTITUTE, ASK_ME = "SEND_REST", "CANCEL", "SUBSTITUTE", "ASK_ME"
MOVE, SPLIT, HOLD_LATER = "MOVE", "SPLIT", "LATER_TIME"


@dataclass(frozen=True)
class StoreOption:
    store_id: str
    passes: bool  # capacity + Safety Guard + capacity ETA <= 30 min for the new trip
    eta_s: float | None = None
    why: str = ""


@dataclass(frozen=True)
class SplitOption:
    store_id: str  # second store, takes the missing lines
    lines: dict  # sku -> qty moved to the second store
    passes: bool  # BOTH trips pass stock, safety, capacity and the 30-minute ETA
    eta_s: float | None = None


@dataclass(frozen=True)
class Situation:
    mode: str  # saved choice
    backup: str | None  # saved backup (SUBSTITUTE / ASK_ME)
    basket: dict  # sku -> qty (current store's lines)
    missing: dict  # sku -> qty confirmed missing
    substitutes: dict  # sku -> named substitute sku (pre-approved only with SUBSTITUTE)
    substitute_available: dict  # substitute sku -> unreserved units at the CURRENT store
    other_stores: tuple[StoreOption, ...] = ()  # stores that can reserve the WHOLE order (ranked by the policy)
    split: SplitOption | None = None
    rest_passes: bool = True  # sending the rest from the current store still passes the checks


@dataclass(frozen=True)
class Plan:
    action: str  # SUBSTITUTE | MOVE | SPLIT | SEND_REST | CANCEL | ASK | LATER_TIME
    detail: dict = field(default_factory=dict)
    consent: str | None = None  # "pre-approved" | "customer reply" | "timeout backup" | None
    reasons: tuple[str, ...] = ()


def _rest_or_cancel(s: Situation, choice: str, consent: str | None, why: str) -> Plan:
    rest = {k: v - s.missing.get(k, 0) for k, v in s.basket.items() if v - s.missing.get(k, 0) > 0}
    if choice == SEND_REST and rest:
        if not s.rest_passes:
            return Plan(HOLD_LATER, {"rest": rest, "default": CANCEL}, None,
                        (why, "sending the rest cannot be done safely now: offer a later time or cancellation"))
        return Plan(SEND_REST, {"rest": rest, "dropped": dict(s.missing)}, consent, (why,))
    return Plan(CANCEL, {}, consent, (why, "nothing left to send") if choice == SEND_REST else (why,))


def options(s: Situation) -> list[str]:
    """Only VALID options are shown to an ASK_ME customer."""
    out = []
    if next((o for o in s.other_stores if o.passes), None) is not None:
        out.append(MOVE)
    if s.split is not None and s.split.passes:
        out.append(SPLIT)
    if any(v - s.missing.get(k, 0) > 0 for k, v in s.basket.items()) and s.rest_passes:
        out.append(SEND_REST)
    out.append(CANCEL)
    return out


def plan(s: Situation) -> Plan:
    """First decision once the missing lines are confirmed. Returns ASK when a customer decision is needed."""
    if s.mode == SUBSTITUTE and all(
            (sub := s.substitutes.get(k)) is not None and s.substitute_available.get(sub, 0) >= q
            for k, q in s.missing.items()):
        return Plan(SUBSTITUTE, {"lines": {k: s.substitutes[k] for k in sorted(s.missing)}}, "pre-approved",
                    ("named substitute chosen at checkout is in stock here",))
    move = next((o for o in s.other_stores if o.passes), None)
    if move is not None:
        return Plan(MOVE, {"store_id": move.store_id, "eta_s": move.eta_s}, None,
                    (f"store {move.store_id} can fill the whole order and the new trip passes the checks",))
    fallback = s.backup if s.mode in (SUBSTITUTE, ASK_ME) else s.mode
    if s.mode == ASK_ME:
        return Plan("ASK", {"options": options(s), "default": fallback,
                            "split": None if s.split is None or not s.split.passes else
                            {"store_id": s.split.store_id, "lines": dict(s.split.lines)}},
                    None, ("customer asked to choose",))
    if s.split is not None and s.split.passes and fallback == SEND_REST:
        # the customer wants the items: ask for consent to a two-store split; no reply -> the saved choice
        return Plan("ASK", {"options": [SPLIT, fallback], "default": fallback,
                            "split": {"store_id": s.split.store_id, "lines": dict(s.split.lines)}},
                    None, ("no single store has every item: split needs consent",))
    return _rest_or_cancel(s, fallback, "saved choice", f"saved choice {fallback}")


def resolve(s: Situation, asked: Plan, reply: str | None) -> Plan:
    """Apply a reply (None = no reply within the timeout -> saved default). Invalid replies count as no reply."""
    opts = asked.detail["options"]
    default = asked.detail["default"]
    if reply is None or reply not in opts:
        choice, consent = default, "timeout backup"
    else:
        choice, consent = reply, "customer reply"
    if choice == MOVE:
        mv = next(o for o in s.other_stores if o.passes)
        return Plan(MOVE, {"store_id": mv.store_id, "eta_s": mv.eta_s}, consent, ("customer chose another store",))
    if choice == SPLIT:
        return Plan(SPLIT, dict(asked.detail["split"]), consent, ("customer consented to a two-store split",))
    return _rest_or_cancel(s, choice, consent, f"{consent}: {choice}")


@dataclass
class ReplyBox:
    """Idempotent replies with a timeout: the first of (reply, timeout) wins; later and duplicate replies are
    recorded but change nothing."""
    deadline_t: float
    decided: str | None = None  # "reply:<choice>" | "timeout"
    log: list = field(default_factory=list)

    def reply(self, t: float, choice: str) -> bool:
        if self.decided is not None or t > self.deadline_t:
            self.log.append((t, "ignored", choice))
            return False
        self.decided = f"reply:{choice}"
        self.log.append((t, "accepted", choice))
        return True

    def timeout(self, t: float) -> bool:
        if self.decided is not None:
            return False
        self.decided = "timeout"
        self.log.append((t, "timeout", None))
        return True

    @property
    def choice(self) -> str | None:
        return self.decided.split(":", 1)[1] if self.decided and self.decided.startswith("reply:") else None
