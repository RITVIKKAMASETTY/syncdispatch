"""Demo login (clearly labelled; NOT production authentication)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.db.models import Customer, Rider, Store
from app.api.auth import issue_token
from app.api.deps import get_ctx, get_session
from app.api.schemas import DemoSubjects, LoginRequest, LoginResponse
from app.domain.errors import Forbidden, NotFound

router = APIRouter(prefix="/auth", tags=["auth"])
NOTICE = "Demo login for a simulation with synthetic data. This is not production authentication."


@router.get("/demo-subjects", response_model=DemoSubjects)
def demo_subjects(session: Session = Depends(get_session)):
    return {
        "customers": [{"id": c.id, "name": c.name, "detail": c.area} for c in
                      session.execute(select(Customer).order_by(Customer.id)).scalars()],
        "stores": [{"id": s.id, "name": s.name} for s in session.execute(select(Store).order_by(Store.id)).scalars()],
        "riders": [{"id": r.id, "name": r.name, "detail": r.status} for r in
                   session.execute(select(Rider).order_by(Rider.id)).scalars()],
        "notice": NOTICE,
    }


@router.post("/demo-login", response_model=LoginResponse)
def demo_login(body: LoginRequest, session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    if body.role == "ops":
        if not ctx.settings.demo_ops_login_enabled:
            raise Forbidden("The operations demo login is turned off on this server.")
        name, sid = "Operations", "ops"
    else:
        model = {"customer": Customer, "store": Store, "rider": Rider}[body.role]
        row = session.get(model, body.subject_id)
        if row is None:
            raise NotFound(f"Unknown {body.role}.")
        name, sid = row.name, row.id
    token, exp = issue_token(body.role, sid)
    return {"token": token, "role": body.role, "subject_id": sid, "display_name": name,
            "expires_at": exp.isoformat(), "dev_controls": ctx.settings.dev_controls, "demo_notice": NOTICE}
