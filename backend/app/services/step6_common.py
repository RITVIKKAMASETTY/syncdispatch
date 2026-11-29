"""Step 6 live helpers: the ruleset v2 settings (sim/rules-v2.json, the SAME file the benchmark uses), the shared
domain rule objects built from it, and 'Why this decision?' records (step6_decisions)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from sqlalchemy.orm import Session

from app.adapters.db.models import Step6Decision
from app.domain import closures as CL
from app.domain import intake as IN
from app.domain import rain as RN
from app.domain import shortage as SH

ROOT = Path(__file__).resolve().parents[3]
RULES_FILE = ROOT / "sim" / "rules-v2.json"


@lru_cache
def rules() -> dict:
    return json.loads(RULES_FILE.read_text())


@lru_cache
def rain_rules() -> RN.RainRules:
    return RN.RainRules.from_config(rules()["rain"])


@lru_cache
def shortage_rules() -> SH.ShortageRules:
    return SH.ShortageRules.from_config(rules()["shortage"])


@lru_cache
def intake_rules() -> IN.IntakeRules:
    return IN.IntakeRules.from_config(rules()["capacity"])


@lru_cache
def sections() -> dict:
    return CL.sections_from_config(rules()["closures"])


def decision(session: Session, ctx, kind: str, summary: str, why: dict, *, entity_type: str | None = None,
             entity_id=None, effect: dict | None = None, detected_at=None) -> None:
    session.add(Step6Decision(at=ctx.clock.now(), kind=kind, entity_type=entity_type,
                              entity_id=str(entity_id) if entity_id is not None else None, summary=summary[:300],
                              why=why, effect=effect or {}, detected_at=detected_at))
