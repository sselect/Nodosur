"""Entrega del informe Excel por HTTPS, con lotes persistentes y reintento."""

import base64
import logging
from uuid import uuid4

import httpx
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent.report import XLSX_FILENAME, build_jobs_xlsx
from app.config import Settings
from app.models import Job, JobReportBatch, JobReportItem, utcnow

log = logging.getLogger("nodosur.report")
RESEND_URL = "https://api.resend.com/emails"
BATCH_SIZE = 1000
SUBJECT = "NodoSur | Informe de ofertas de empleo"
BODY = (
    "Hola,\n\nAdjunto el informe de ofertas detectadas por NodoSur. "
    "La hoja Dashboard resume el lote y la hoja Ofertas incluye filtros y los enlaces a cada aviso original.\n\n"
    "NodoSur"
)


def _get_or_queue(db: Session, recipient: str, sender: str) -> JobReportBatch | None:
    pending = db.scalars(
        select(JobReportBatch).where(JobReportBatch.accepted_at.is_(None)).order_by(JobReportBatch.created_at).limit(1)
    ).first()
    if pending is not None:
        # No se reenvía un lote anterior a una dirección distinta de la que se guardó.
        if pending.recipient != recipient or pending.sender != sender:
            log.warning("Informe en espera: cambió la configuración del destinatario o remitente.")
            return None
        return pending

    sent_or_pending = select(JobReportItem.job_id).where(JobReportItem.job_id == Job.id).exists()
    jobs = list(db.scalars(select(Job).where(~sent_or_pending).order_by(Job.id).limit(BATCH_SIZE)))
    if not jobs:
        return None
    batch = JobReportBatch(id=uuid4().hex, recipient=recipient, sender=sender, attachment=build_jobs_xlsx(jobs))
    db.add(batch)
    try:
        db.flush()
        db.add_all(JobReportItem(job_id=job.id, batch_id=batch.id) for job in jobs)
        db.commit()
    except IntegrityError:
        db.rollback()
        log.info("Otra ejecución ya reservó las ofertas para el informe.")
        return None
    return batch


async def _post_report(batch: JobReportBatch, api_key: str) -> bool:
    if batch.attachment is None:
        return False
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            response = await client.post(
                RESEND_URL,
                headers={"Authorization": f"Bearer {api_key}", "Idempotency-Key": f"nodosur-report/{batch.id}"},
                json={
                    "from": batch.sender,
                    "to": [batch.recipient],
                    "subject": SUBJECT,
                    "text": BODY,
                    "attachments": [
                        {"filename": XLSX_FILENAME, "content": base64.b64encode(batch.attachment).decode("ascii")}
                    ],
                },
            )
        if response.is_success and response.json().get("id"):
            return True
        log.warning("El servicio de correo no aceptó el informe (HTTP %s).", response.status_code)
    except (httpx.HTTPError, ValueError, AttributeError):
        log.warning("No se pudo confirmar el envío HTTPS. El informe quedó pendiente.")
    return False


async def deliver_jobs_report(db: Session, settings: Settings) -> int:
    """Informa cuántas ofertas contenía el lote aceptado, no cuántas llegaron a bandeja."""
    recipient, sender, api_key = (
        v.strip() for v in (settings.jobs_report_to, settings.resend_from, settings.resend_api_key)
    )
    if not (recipient and sender and api_key):
        log.info("Informe Excel sin activar: faltan datos del destinatario o proveedor.")
        return 0
    batch = _get_or_queue(db, recipient, sender)
    if batch is None or not await _post_report(batch, api_key):
        return 0
    job_ids = list(db.scalars(select(JobReportItem.job_id).where(JobReportItem.batch_id == batch.id)))
    db.execute(update(Job).where(Job.id.in_(job_ids)).values(notified=True))
    batch.accepted_at = utcnow()
    batch.attachment = None
    db.commit()
    return len(job_ids)
