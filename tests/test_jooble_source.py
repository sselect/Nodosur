import asyncio
import json
import logging

import httpx
from sqlalchemy import select

from app.agent import runner
from app.agent.report_eligibility import eligible_from_chile
from app.agent.sources import REGISTRY
from app.config import get_settings
from app.models import Job, SourceState


def _offer(market, identifier, location, title="Oracle DevOps", snippet="En equipo de datos"):
    return {
        "id": identifier,
        "title": title,
        "location": location,
        "snippet": snippet,
        "link": f"https://{market}.jooble.org/jdp/{identifier}",
        "company": "Empresa de prueba",
    }


def test_jooble_accepts_only_explicit_chile_eligible_remote():
    source = REGISTRY["jooble_es"]
    jobs = source.parse(
        {
            "jobs": [
                _offer("es", 1, "100% Remoto - América Latina"),
                _offer("es", 2, "Worldwide", "Oracle DevOps (Remote)"),
                _offer("es", 3, "Madrid", "Oracle DevOps (Remote)"),
                _offer("es", 4, "Remoto"),
                _offer("es", 5, "Remote - Worldwide", snippet="Must be located in Spain"),
                _offer("es", 6, "Remote - LATAM", snippet="Trabajo híbrido"),
                _offer("es", 7, "Chile"),
                _offer("es", 8, "Remote - LATAM excepto Chile"),
                _offer("es", 9, "Remote - Worldwide", snippet="No se permite trabajar desde Chile"),
                _offer("cr", 10, "Remote - LATAM"),
                _offer("es", 11, "España", snippet="Hacemos teletrabajo en todo el mundo"),
                _offer("es", 12, "Remote - Worldwide", title="Oracle DevOps (Hybrid)"),
            ]
        }
    )
    assert [job.external_id for job in jobs] == ["1", "2"]
    assert all(eligible_from_chile(job) for job in jobs)
    assert all(job.url.startswith("https://es.jooble.org/jdp/") for job in jobs)


def test_jooble_through_runner_optional_throttled_and_country_specific(db, monkeypatch):
    keys = {"es": "test-key-one", "cr": "test-key-two"}
    for market, key in keys.items():
        monkeypatch.setenv(f"JOOBLE_{market.upper()}_API_KEY", key)
    get_settings.cache_clear()
    seen = []

    def handler(request):
        market = request.url.host.split(".")[0]
        seen.append(market)
        assert request.method == "POST"
        assert request.url.path == f"/api/{keys[market]}"
        assert json.loads(request.content) == {"keywords": "oracle, devops", "page": "1"}
        title = "Oracle DevOps" if market == "es" else "DevOps Oracle SRE"
        return httpx.Response(200, json={"jobs": [_offer(market, 1, "Remoto - LATAM", title)]})

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first = await runner.run_agent(db, force=True, client=client)
            repeat = await runner.run_agent(db, force=True, client=client)
            return first, repeat

    try:
        cfg = runner.get_config(db)
        assert not set(cfg.sources) & {"jooble_es", "jooble_cr"}
        cfg.sources = ["jooble_es", "jooble_cr"]
        cfg.keywords = ["oracle", "devops"]
        cfg.min_score = 0
        db.commit()
        first, repeat = asyncio.run(exercise())
        assert sorted(seen) == ["cr", "es"]
        assert first.status == "ok" and first.new_jobs == 2 and repeat.fetched == 0
        assert {job.source for job in db.scalars(select(Job))} == {"jooble_es", "jooble_cr"}
    finally:
        get_settings.cache_clear()


def test_http_redirect_not_followed_and_key_absent_in_logs_and_state(db, monkeypatch, caplog):
    secret = "test-key-hidden"
    monkeypatch.setenv("JOOBLE_ES_API_KEY", secret)
    get_settings.cache_clear()
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": f"https://example.org/{secret}"})

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
            return await runner.run_agent(db, force=True, client=client)

    try:
        cfg = runner.get_config(db)
        cfg.sources = ["jooble_es"]
        db.commit()
        with caplog.at_level(logging.INFO):
            result = asyncio.run(exercise())
        assert seen == ["es.jooble.org"]
        assert result.status == "error" and "HTTP 302" in db.get(SourceState, "jooble_es").last_error
        assert secret not in caplog.text
        assert "https://es.jooble.org/api/[redacted]" in caplog.text
    finally:
        get_settings.cache_clear()
