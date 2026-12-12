"""Notificaciones por correo.

- Alertas de empleo: SMTP (si no hay SMTP configurado, no envía y lo informa).
- Avisos de leads del formulario: API HTTPS de Resend cuando hay `RESEND_API_KEY`
  (Render Free bloquea los puertos SMTP); si no hay clave, se intenta por SMTP.
"""

import asyncio
import html
import logging
import smtplib
from email.message import EmailMessage

import httpx

from app.config import Settings, get_settings

log = logging.getLogger("nodosur.notifier")
RESEND_URL = "https://api.resend.com/emails"
RESEND_TEST_FROM = "NodoSur <onboarding@resend.dev>"  # remitente de prueba de Resend (sin dominio propio)
# Transporte HTTP inyectable en tests (httpx.MockTransport). En producción queda en None.
_resend_transport: httpx.AsyncBaseTransport | None = None


def _send(settings: Settings, to: str, subject: str, html_body: str, text_body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from or settings.smtp_user
    msg["To"] = to
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
        smtp.starttls()
        smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)


async def send_email(to: str, subject: str, html_body: str, text_body: str) -> bool:
    settings = get_settings()
    if not settings.smtp_enabled or not to:
        log.info("SMTP no configurado o sin destinatario: correo omitido (%s)", subject)
        return False
    try:
        await asyncio.to_thread(_send, settings, to, subject, html_body, text_body)
        return True
    except (smtplib.SMTPException, OSError) as exc:
        log.warning("Error enviando correo: %s", exc)
        return False


async def _send_resend(
    settings: Settings, to: str, subject: str, html_body: str, text_body: str, reply_to: str
) -> bool:
    payload = {
        # CONTACT_FROM propio; si falta, el mismo remitente del informe Excel; si no, el de prueba.
        "from": settings.contact_from.strip() or settings.resend_from.strip() or RESEND_TEST_FROM,
        "to": [to],
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }
    if reply_to:
        payload["reply_to"] = reply_to
    try:
        async with httpx.AsyncClient(timeout=15, transport=_resend_transport) as client:
            response = await client.post(
                RESEND_URL,
                headers={"Authorization": f"Bearer {settings.resend_api_key.strip()}"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        log.warning("No se pudo enviar el aviso de lead por Resend: %s", type(exc).__name__)
        return False
    if response.is_success:
        return True
    log.warning("Resend no aceptó el aviso de lead (HTTP %s).", response.status_code)
    return False


async def send_lead_email(to: str, subject: str, html_body: str, text_body: str, reply_to: str = "") -> bool:
    """Avisa un lead nuevo. Nunca lanza excepciones: un fallo del correo no afecta al lead guardado."""
    settings = get_settings()
    if not to:
        log.info("Sin destinatario para avisos de leads (CONTACT_TO): correo omitido (%s)", subject)
        return False
    try:
        if settings.resend_api_key.strip():
            return await _send_resend(settings, to, subject, html_body, text_body, reply_to)
        return await send_email(to, subject, html_body, text_body)
    except Exception:  # noqa: BLE001 - el aviso es secundario al guardado del lead
        log.exception("Error inesperado enviando el aviso de lead")
        return False


def render_jobs_digest(jobs: list[dict], base_url: str) -> tuple[str, str, str]:
    subject = f"NodoSur · {len(jobs)} nuevas ofertas TI que calzan con tu búsqueda"
    rows, lines = [], []
    for job in jobs:
        title = html.escape(job["title"])
        company = html.escape(job.get("company") or "—")
        where = html.escape(job.get("location") or job.get("modality") or "")
        rows.append(
            f"<tr><td style='padding:10px 0;border-bottom:1px solid #e5e7eb'>"
            f"<a href='{html.escape(job['url'])}' style='color:#0f766e;font-weight:600;text-decoration:none'>{title}</a>"
            f"<div style='color:#475569;font-size:13px'>{company} · {where} · vía {html.escape(job['source'])}</div></td>"
            f"<td style='text-align:right;font-weight:700;color:#0f172a'>{job['score']}</td></tr>"
        )
        lines.append(f"[{job['score']}] {job['title']} — {job.get('company', '')} — {job['url']}")
    html_body = (
        "<div style='font-family:Inter,Arial,sans-serif;max-width:640px;margin:auto'>"
        "<h2 style='color:#0f172a'>Nuevas ofertas encontradas por tu agente</h2>"
        "<table style='width:100%;border-collapse:collapse'>"
        "<tr><th style='text-align:left'>Oferta</th><th style='text-align:right'>Puntaje</th></tr>"
        + "".join(rows)
        + f"</table><p><a href='{html.escape(base_url)}/admin'>Abrir dashboard</a></p>"
        "<p style='color:#94a3b8;font-size:12px'>Fuentes: APIs públicas de cada portal. "
        "Cada aviso enlaza a su publicación original.</p></div>"
    )
    return subject, html_body, "\n".join(lines)
