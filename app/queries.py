"""Consultas de lectura compartidas por el panel admin y el MCP."""

from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.agent.runner import get_config, is_due, last_finished_run
from app.agent.sources import REGISTRY
from app.models import JOB_STATUSES, AgentRun, Job, Lead, SourceState

# Palabras que indican que la empresa busca cubrir soporte/infra: prospectos para outsourcing
PROSPECT_WORDS = [
    "soporte",
    "support",
    "helpdesk",
    "mesa de ayuda",
    "infraestructura",
    "sysadmin",
    "devops",
    "sre",
    "erp",
]


def search_jobs(
    db: Session,
    *,
    q: str = "",
    source: str = "",
    status: str = "",
    min_score: int = 0,
    remote: bool | None = None,
    page: int = 1,
    per_page: int = 25,
    sort: str = "recent",
) -> dict:
    stmt = select(Job)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Job.title.ilike(like), Job.company.ilike(like), Job.location.ilike(like)))
    if source:
        stmt = stmt.where(Job.source == source)
    if status in JOB_STATUSES:
        stmt = stmt.where(Job.status == status)
    if min_score:
        stmt = stmt.where(Job.score >= min_score)
    if remote is not None:
        stmt = stmt.where(Job.remote.is_(remote))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = (Job.score.desc(), Job.collected_at.desc()) if sort == "score" else (Job.collected_at.desc(),)
    rows = db.scalars(stmt.order_by(*order).offset((page - 1) * per_page).limit(per_page)).all()
    return {"total": total, "page": page, "per_page": per_page, "items": [j.to_dict() for j in rows]}


def find_prospects(db: Session, limit: int = 15) -> list[dict]:
    """Empresas que publican avisos de soporte/infra: candidatas a externalizar con NodoSur."""
    conditions = [Job.title.ilike(f"%{w}%") for w in PROSPECT_WORDS]
    rows = db.execute(
        select(Job.company, func.count(Job.id), func.max(Job.collected_at))
        .where(Job.company != "", or_(*conditions))
        .group_by(Job.company)
        .order_by(func.count(Job.id).desc())
        .limit(limit)
    ).all()
    return [{"company": c, "openings": n, "last_seen": d.isoformat() if d else None} for c, n, d in rows]


def list_leads(db: Session, limit: int = 50, status: str = "") -> list[dict]:
    stmt = select(Lead).order_by(Lead.created_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(Lead.status == status)
    return [lead.to_dict() for lead in db.scalars(stmt).all()]


def list_runs(db: Session, limit: int = 20) -> list[dict]:
    rows = db.scalars(select(AgentRun).order_by(AgentRun.started_at.desc()).limit(limit)).all()
    return [r.to_dict() for r in rows]


def agent_status(db: Session) -> dict:
    cfg = get_config(db)
    last = last_finished_run(db)
    return {
        "active": cfg.active,
        "interval_minutes": cfg.interval_minutes,
        "due": is_due(db, cfg),
        "last_run": last.to_dict() if last else None,
        "next_run": (last.started_at + timedelta(minutes=cfg.interval_minutes)).isoformat() if last else None,
    }


def source_status(db: Session) -> list[dict]:
    enabled = get_config(db).sources
    states = {s.source: s for s in db.scalars(select(SourceState)).all()}
    out = []
    for source in REGISTRY.values():
        state = states.get(source.name)
        out.append(
            {
                "name": source.name,
                "label": source.label,
                "enabled": source.name in enabled,
                "last_fetch_at": state.last_fetch_at.isoformat() if state and state.last_fetch_at else None,
                "last_status": state.last_status if state else "",
                "last_count": state.last_count if state else 0,
                "last_error": state.last_error if state else "",
            }
        )
    return out
