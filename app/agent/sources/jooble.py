"""API regional de Jooble. Una clave por país, sin scraping ni acceso a anuncios privados."""

import logging
import re
from urllib.parse import quote, urlsplit

import httpx

from app.agent.sources.base import JobPosting, JobSource, normalize, parse_datetime, strip_html
from app.config import get_settings

_ELIGIBLE = {
    "chile",
    "latam",
    "latin america",
    "latinoamerica",
    "america latina",
    "south america",
    "sudamerica",
    "america del sur",
    "worldwide",
    "anywhere",
    "anywhere in the world",
    "todo el mundo",
    "cualquier parte del mundo",
}
_REMOTE = r"(?:100\s*%\s*remoto|full(?:y)? remote|100\s*%\s*remote|remoto|remote|teletrabajo)"
_LOCATION = re.compile(rf"(?:{_REMOTE}\s*[:–—-]\s*(?P<region>.+)|(?P<plain>.+))")
_TITLE_REMOTE = re.compile(rf"(?:^\s*{_REMOTE}\s*[:–—-]|\(\s*{_REMOTE}\s*\)|\[\s*{_REMOTE}\s*\])")
_RESTRICTION = re.compile(
    r"\b(?:hybrid|h[ií]brid[oa]|on[ -]?site|presencial|office|oficina|except\w*|excluding|"
    r"excluy\w*|restriction\w*|restricci[oó]n\w*|only|solo|s[oó]lamente|"
    r"required residency|residen\w*|based in|must be located|debe\w* vivir|not|no|sin)\b"
)
_SECRET_URL_PATH = re.compile(r"(https://(?:es|cr)\.jooble\.org/api/)[^\s\"'<>?#]+")


class _JoobleURLLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _SECRET_URL_PATH.sub(r"\1[redacted]", message)
        if redacted != message:
            record.msg, record.args = redacted, ()
        return True


# Jooble exige la clave en la ruta; httpx registra la URL completa a nivel INFO.
logging.getLogger("httpx").addFilter(_JoobleURLLogFilter())


def _clean(value, limit=4000) -> str:
    return strip_html(value, limit) if isinstance(value, str) else ""


def _safe_link(link: str, host: str) -> bool:
    try:
        url = urlsplit(link)
        return url.scheme == "https" and url.netloc == host and url.path.startswith("/jdp/") and len(url.path) > 5
    except ValueError:
        return False


class JoobleSource(JobSource):
    # Máximo cuatro consultas por país/día, incluso si se fuerza el agente.
    min_interval_minutes = 360

    def __init__(self, market: str, country: str):
        self.name = f"jooble_{market}"
        self.label = f"Jooble {country}"
        self.country = country
        self.host = f"{market}.jooble.org"
        self.homepage = f"https://{self.host}"
        self.key_setting = f"jooble_{market}_api_key"

    async def fetch(self, client: httpx.AsyncClient, keywords: list[str]) -> list[JobPosting]:
        key = getattr(get_settings(), self.key_setting).get_secret_value().strip()
        if not key:
            raise ValueError(f"Falta configurar {self.key_setting.upper()}")
        if not keywords:
            return []

        # No se siguen redirecciones ni se propagan excepciones que contengan la URL con la clave.
        try:
            response = await client.post(
                f"{self.homepage}/api/{quote(key, safe='')}",
                json={"keywords": ", ".join(keywords), "page": "1"},
                follow_redirects=False,
            )
        except (httpx.HTTPError, httpx.InvalidURL):
            raise ValueError(f"No se pudo conectar con {self.label}") from None
        if response.status_code != 200:
            raise ValueError(f"{self.label} respondió HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise ValueError(f"{self.label} no devolvió JSON válido") from None
        return self.parse(payload)

    def parse(self, payload) -> list[JobPosting]:
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise ValueError("Respuesta de Jooble sin lista de ofertas")
        jobs = []
        for item in payload["jobs"]:
            if not isinstance(item, dict):
                continue
            title = _clean(item.get("title"), 300)
            company = _clean(item.get("company"), 200)
            snippet = _clean(item.get("snippet"))
            location = _clean(item.get("location"), 200)
            link = item.get("link")
            identifier = item.get("id")
            if (
                not title
                or not isinstance(link, str)
                or len(link) > 1000
                or not _safe_link(link, self.host)
                or type(identifier) not in (str, int)
                or not str(identifier).strip()
            ):
                continue
            # El extracto no basta para confirmar elegibilidad. Solo se acepta una región explícita
            # en la ubicación, junto con modalidad remota explícita en la ubicación o el título.
            match = _LOCATION.fullmatch(normalize(location))
            if not match:
                continue
            region = match["region"] or match["plain"]
            if region not in _ELIGIBLE or not (match["region"] or _TITLE_REMOTE.search(normalize(title))):
                continue
            if _RESTRICTION.search(normalize(f"{title} {snippet}")):
                continue
            jobs.append(
                JobPosting(
                    source=self.name,
                    external_id=str(identifier),
                    url=link,
                    title=title,
                    company=company,
                    location=region,
                    country=self.country,
                    remote=True,
                    modality="Remoto",
                    description=snippet,
                    published_at=parse_datetime(item.get("updated")),
                )
            )
        return jobs
