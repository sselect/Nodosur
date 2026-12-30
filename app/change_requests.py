"""Solicitudes de cambio: un agente IA propone y una persona aprueba en el panel."""

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.mcp.privacy import mask_sensitive
from app.models import JOB_STATUSES, LEAD_STATUSES, ChangeRequest, Job, Lead, utcnow

MAX_PENDING = 100

LEAD_LABELS = {"new": "Nuevo", "contacted": "Contactado", "proposal": "Propuesta", "won": "Ganado", "lost": "Perdido"}
JOB_LABELS = {"new": "Nueva", "saved": "Guardada", "applied": "Postulada", "discarded": "Descartada"}
TARGETS = {
    "lead_status": (Lead, LEAD_STATUSES, LEAD_LABELS, "Lead"),
    "job_status": (Job, JOB_STATUSES, JOB_LABELS, "Oferta"),
}


class InvalidRequest(ValueError):
    """La propuesta no se puede crear."""


class NotFound(LookupError):
    """La solicitud no existe."""


class AlreadyDecided(RuntimeError):
    """La solicitud ya se aprobó, rechazó o quedó desactualizada."""


def _create(db: Session, reason: str, **values) -> ChangeRequest:
    """Guarda la solicitud, o devuelve la pendiente idéntica si ya existe."""
    pending = select(ChangeRequest).where(ChangeRequest.status == "pending")
    same = db.scalars(
        pending.where(
            ChangeRequest.kind == values["kind"],
            ChangeRequest.target_id == values.get("target_id", 0),
            ChangeRequest.from_value == values.get("from_value", ""),
            ChangeRequest.to_value == values.get("to_value", ""),
        )
    ).first()
    if same:
        return same
    if (count_pending(db)) >= MAX_PENDING:
        raise InvalidRequest("Hay demasiadas solicitudes pendientes; revísalas en el panel")
    request = ChangeRequest(reason=reason.strip()[:500], **values)
    db.add(request)
    db.commit()
    return request


def propose_status(db: Session, kind: str, target_id: int, status: str, reason: str = "") -> ChangeRequest:
    model, statuses, labels, noun = TARGETS[kind]
    if status not in statuses:
        raise InvalidRequest("Estado inválido")
    target = db.get(model, target_id)
    if target is None:
        raise InvalidRequest(f"{noun} {target_id} no existe")
    if target.status == status:
        raise InvalidRequest(f"{noun} {target_id} ya está en estado {labels[status]}")
    name = mask_sensitive(target.name if kind == "lead_status" else target.title)
    company = f" ({target.company})" if target.company else ""
    return _create(
        db,
        reason,
        kind=kind,
        target_id=target_id,
        from_value=target.status,
        to_value=status,
        summary=f"{noun} #{target_id} · {name}{company}: {labels[target.status]} → {labels[status]}",
    )


def propose_agent_run(db: Session, reason: str = "") -> ChangeRequest:
    return _create(db, reason, kind="agent_run", summary="Ejecutar ahora el agente de empleos")


def list_requests(db: Session, status: str = "", limit: int = 50) -> list[dict]:
    stmt = select(ChangeRequest).order_by(ChangeRequest.created_at.desc(), ChangeRequest.id.desc()).limit(limit)
    if status:
        stmt = stmt.where(ChangeRequest.status == status)
    return [r.to_dict() for r in db.scalars(stmt).all()]


def count_pending(db: Session) -> int:
    return db.scalar(select(func.count(ChangeRequest.id)).where(ChangeRequest.status == "pending")) or 0


def decide(db: Session, request_id: int, approve: bool) -> ChangeRequest:
    """Resuelve la solicitud una sola vez. Quien llama ejecuta el agente si `kind == "agent_run"`."""
    request = db.get(ChangeRequest, request_id)
    if request is None:
        raise NotFound("Solicitud no encontrada")
    # UPDATE condicionado: con dos clics simultáneos, solo uno encuentra la fila pendiente.
    claimed = db.execute(
        update(ChangeRequest)
        .where(ChangeRequest.id == request_id, ChangeRequest.status == "pending")
        .values(status="approved" if approve else "rejected", decided_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise AlreadyDecided("La solicitud ya fue resuelta")
    if approve and request.kind in TARGETS:
        model = TARGETS[request.kind][0]
        applied = db.execute(
            update(model)
            .where(model.id == request.target_id, model.status == request.from_value)
            .values(status=request.to_value)
            .execution_options(synchronize_session=False)
        )
        if applied.rowcount != 1:
            db.execute(
                update(ChangeRequest)
                .where(ChangeRequest.id == request_id)
                .values(status="stale")
                .execution_options(synchronize_session=False)
            )
    db.commit()
    db.refresh(request)
    return request
