import asyncio

import httpx
import pytest
from defusedxml.common import DTDForbidden

from app.agent.sources import REGISTRY
from app.agent.sources.weworkremotely import FEED, WeWorkRemotelySource
from app.routers import admin


def _item(region, slug, link=None, expires=""):
    link = link if link is not None else f"https://weworkremotely.com/remote-jobs/{slug}"
    return f"""<item><title>Empresa: SRE</title><region>{region}</region><link>{link}</link>
    <guid>{slug}</guid><category>DevOps and Sysadmin</category>
    <description>&lt;p&gt;Oracle OCI&lt;/p&gt;</description>
    <pubDate>Fri, 04 Dec 2026 19:20:04 +0000</pubDate><expires_at>{expires}</expires_at></item>"""


def _rss(*items):
    return ('<?xml version="1.0"?><rss version="2.0"><channel>' + "".join(items) + "</channel></rss>").encode()


def test_only_explicitly_eligible_remote_offers_and_original_links():
    payload = _rss(
        _item("Anywhere in the World", "world"),
        _item("Europe Only", "europe"),
        _item("Puerto Rico Only", "pr"),
        _item("Costa Rica", "cr"),
        _item("Panamá", "pa"),
        _item("Latin America", "latam"),
        _item("Chile", "cl"),
        _item("South America Only", "south"),
        _item("Spain Only", "sp"),
        _item("USA Only", "us"),
        _item("Europe except Spain", "unknown"),
        _item("", "missing"),
        _item("Worldwide", "bad-link", "https://example.org/remote-jobs/action"),
        _item("Worldwide", "expired", expires="Sat, 01 Jan 2000 00:00:00 +0000"),
    )
    jobs = WeWorkRemotelySource.parse(payload)
    assert len(jobs) == 4
    assert {job.location for job in jobs} == {
        "Anywhere in the World",
        "Latin America",
        "Chile",
        "South America Only",
    }
    assert all(job.remote and job.url.startswith("https://weworkremotely.com/remote-jobs/") for job in jobs)
    assert jobs[0].title == "SRE" and jobs[0].company == "Empresa"
    assert jobs[0].description == "Oracle OCI"
    assert jobs[0].published_at.isoformat() == "2026-12-04T19:20:04"
    assert len({job.external_id for job in jobs}) == 4


def test_dtd_and_malformed_rss_are_rejected():
    with pytest.raises(DTDForbidden):
        WeWorkRemotelySource.parse(b"<!DOCTYPE rss><rss><channel/></rss>")
    with pytest.raises(ValueError, match="no es un RSS"):
        WeWorkRemotelySource.parse(b"<html/>")


def test_official_feed_fetched_once_and_available_in_admin():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=_rss(_item("Chile", "cl")))

    async def fetch():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await REGISTRY["weworkremotely"].fetch(client, ["oracle", "devops"])

    assert len(asyncio.run(fetch())) == 1
    assert seen == [FEED]
    assert admin.ConfigIn.valid_sources(["weworkremotely"]) == ["weworkremotely"]
