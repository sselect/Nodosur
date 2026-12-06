"""Fuente opcional: alertas de LinkedIn, Indeed y Computrabajo recibidas por Gmail."""

import httpx

from app.agent.gmail_alert_mailbox import AlertEmail, AlertMailbox
from app.agent.sources.base import JobPosting, JobSource
from app.config import get_settings


class OfficialEmailSource(JobSource):
    name = "official_email"
    label = "Alertas oficiales (correo)"
    homepage = "https://mail.google.com/"
    min_interval_minutes = 360

    @staticmethod
    def parse(payload) -> list[JobPosting]:
        from app.agent.official_alerts import parse_official_alert

        return [
            posting
            for alert in payload
            if isinstance(alert, AlertEmail)
            for posting in parse_official_alert(alert.sender, alert.html)
        ]

    async def fetch(self, client: httpx.AsyncClient, keywords: list[str]) -> list[JobPosting]:

        cfg = get_settings()
        mailbox = AlertMailbox(
            cfg.job_alerts_gmail_email,
            cfg.job_alerts_gmail_client_id,
            cfg.job_alerts_gmail_client_secret,
            cfg.job_alerts_gmail_refresh_token,
        )
        # Las alertas tienen sus propios criterios. El runner sigue aplicando el
        # puntaje y las exclusiones de NodoSur, sin cambiar las búsquedas actuales.
        return self.parse(await mailbox.fetch(client))
