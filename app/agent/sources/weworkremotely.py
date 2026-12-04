"""We Work Remotely: su RSS público, atribuyendo cada enlace a la publicación original."""

import hashlib
from datetime import UTC
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx
from defusedxml.ElementTree import fromstring

from app.agent.sources.base import JobPosting, JobSource, normalize, strip_html
from app.models import utcnow

FEED = "https://weworkremotely.com/remote-jobs.rss"
MAX_FEED_BYTES = 2 * 1024 * 1024
REGIONS = {
    "anywhere",
    "anywhere in the world",
    "worldwide",
    "global",
    "latin america",
    "latin america and the caribbean",
    "latam",
    "south america",
    "central america",
    "caribbean",
    "europe",
    "european union",
    "eu",
    "chile",
    "spain",
    "espana",
    "puerto rico",
    "costa rica",
    "panama",
    "mexico",
    "colombia",
    "peru",
    "argentina",
    "uruguay",
    "ecuador",
    "guatemala",
    "brazil",
    "brasil",
    "dominican republic",
}


def _date(text: str):
    try:
        value = parsedate_to_datetime(text)
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo is not None else value
    except (TypeError, ValueError, OverflowError):
        return None


def _original_link(url: str) -> bool:
    try:
        u = urlsplit(url)
        return (
            u.scheme == "https"
            and u.netloc.lower() in {"weworkremotely.com", "www.weworkremotely.com"}
            and u.path.startswith("/remote-jobs/")
        )
    except ValueError:
        return False


class WeWorkRemotelySource(JobSource):
    name = "weworkremotely"
    label = "We Work Remotely"
    homepage = "https://weworkremotely.com"
    min_interval_minutes = 60

    async def fetch(self, client: httpx.AsyncClient, keywords: list[str]) -> list[JobPosting]:
        body = bytearray()
        async with client.stream("GET", FEED, headers={"Accept": "application/rss+xml, application/xml"}) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                body.extend(chunk)
                if len(body) > MAX_FEED_BYTES:
                    raise ValueError("RSS de We Work Remotely excede el tamaño permitido")
        return self.parse(bytes(body))

    @staticmethod
    def parse(payload: bytes) -> list[JobPosting]:
        root = fromstring(payload, forbid_dtd=True)
        channel = root.find("channel")
        if root.tag != "rss" or channel is None:
            raise ValueError("Respuesta de We Work Remotely no es un RSS válido")
        jobs = []
        for item in channel.findall("item"):
            raw_title = (item.findtext("title") or "").strip()
            region = (item.findtext("region") or "").strip()
            eligibility = normalize(region).removesuffix(" only").strip()
            link = (item.findtext("link") or "").strip()
            if not raw_title or eligibility not in REGIONS or not _original_link(link):
                continue
            expires = _date(item.findtext("expires_at") or "")
            if expires and expires < utcnow():
                continue
            company, separator, title = raw_title.partition(": ")
            if not separator or not title.strip():
                title, company = raw_title, ""
            guid = (item.findtext("guid") or link).strip() or link
            tags = [v for k in ("category", "type") if (v := (item.findtext(k) or "").strip())]
            jobs.append(
                JobPosting(
                    source="weworkremotely",
                    external_id=hashlib.sha256(guid.encode()).hexdigest()[:32],
                    url=link,
                    title=title,
                    company=company,
                    location=region,
                    country=(item.findtext("country") or "").strip(),
                    remote=True,
                    modality="Remoto",
                    tags=tags,
                    description=strip_html(item.findtext("description"), 2500),
                    published_at=_date(item.findtext("pubDate") or ""),
                )
            )
        return jobs
