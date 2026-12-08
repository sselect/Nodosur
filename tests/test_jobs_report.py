import asyncio
import base64
import json
from io import BytesIO

import httpx
from openpyxl import load_workbook
from sqlalchemy import select

from app.agent import digest_delivery, runner
from app.agent.report import XLSX_TYPE, build_jobs_xlsx
from app.config import get_settings
from app.models import Job, JobReportBatch


def _offer(idx=1, title="Ingeniero OCI", url="https://example.org/empleos/oci"):
    return Job(
        source="Portal", external_id=str(idx), fingerprint=f"job-{idx}", title=title, url=url, score=82, country="Chile"
    )


def test_xlsx_contains_dashboard_table_and_only_safe_links(db):
    valid = _offer(title="=1+1")
    invalid = _offer(2, url="javascript:alert(1)")
    db.add_all([valid, invalid])
    db.commit()
    book = load_workbook(BytesIO(build_jobs_xlsx([valid, invalid])))
    assert book.sheetnames == ["Dashboard", "Ofertas"]
    assert book["Dashboard"]["A6"].value == 2
    assert book["Dashboard"]["C6"].value == 1
    offers = book["Ofertas"]
    assert offers.tables["TablaOfertas"].ref == "A3:N5"
    assert offers.freeze_panes == "C4"
    assert offers["B4"].value == "=1+1" and offers["B4"].data_type == "s"
    assert offers["N4"].hyperlink.target == valid.url
    assert offers["N5"].hyperlink is None


def test_descarga_privada_excel(admin, db):
    db.add(_offer())
    db.commit()
    reply = admin.get("/admin/api/jobs.xlsx")
    assert reply.status_code == 200
    assert reply.headers["content-type"] == XLSX_TYPE
    assert reply.headers["cache-control"] == "private, no-store"
    assert load_workbook(BytesIO(reply.content))["Ofertas"]["B4"].value == "Ingeniero OCI"


def test_descarga_requiere_sesion(client):
    assert client.get("/admin/api/jobs.xlsx").status_code in {401, 403}


def test_report_retries_same_attachment_and_sender_then_marks_batch(db, monkeypatch):
    settings = get_settings().model_copy(
        update={"jobs_report_to": "owner@example.org", "resend_from": "reports@example.org", "resend_api_key": "fake"}
    )
    batches = []

    async def fake_post(batch, key):
        batches.append((batch.id, batch.attachment, batch.recipient, key))
        return len(batches) == 2

    monkeypatch.setattr(digest_delivery, "_post_report", fake_post)
    offer = _offer()
    db.add(offer)
    db.commit()
    assert asyncio.run(digest_delivery.deliver_jobs_report(db, settings)) == 0
    assert not offer.notified
    pending = db.scalar(select(JobReportBatch))
    assert pending.accepted_at is None
    assert asyncio.run(digest_delivery.deliver_jobs_report(db, settings)) == 1
    assert offer.notified and pending.accepted_at and pending.attachment is None
    assert batches[0] == batches[1]
    assert asyncio.run(digest_delivery.deliver_jobs_report(db, settings)) == 0
    assert len(batches) == 2


def test_https_request_carries_workbook_and_only_recipient(db, monkeypatch):
    offer = _offer()
    db.add(offer)
    db.commit()
    batch = digest_delivery._get_or_queue(db, "owner@example.org", "reports@example.org")
    original_client = httpx.AsyncClient

    def handler(request):
        payload = json.loads(request.content)
        assert str(request.url) == digest_delivery.RESEND_URL
        assert request.headers["Idempotency-Key"] == f"nodosur-report/{batch.id}"
        assert request.headers["Authorization"] == "Bearer fake"
        assert payload["to"] == ["owner@example.org"]
        attached = payload["attachments"][0]
        assert attached["filename"] == "ofertas-nodosur.xlsx"
        wb = load_workbook(BytesIO(base64.b64decode(attached["content"])))
        assert wb["Ofertas"]["N4"].hyperlink.target == offer.url
        return httpx.Response(200, json={"id": "mail-1"})

    monkeypatch.setattr(
        digest_delivery.httpx,
        "AsyncClient",
        lambda **kw: original_client(
            transport=httpx.MockTransport(handler),
            **kw,
        ),
    )
    assert asyncio.run(digest_delivery._post_report(batch, "fake")) is True


def test_first_report_recovers_saved_offers_even_without_new_ingestion(db, mock_client, monkeypatch):
    options = get_settings()
    monkeypatch.setattr(options, "jobs_report_to", "owner@example.org")
    monkeypatch.setattr(options, "resend_from", "reports@example.org")
    db.add(_offer())
    db.commit()

    async def accepted(batch, key):
        return True

    monkeypatch.setattr(options, "resend_api_key", "fake")
    monkeypatch.setattr(digest_delivery, "_post_report", accepted)
    cfg = runner.get_config(db)
    cfg.sources = []
    db.commit()
    result = asyncio.run(runner.run_agent(db, force=True, client=mock_client()))
    assert result.new_jobs == 0
    assert result.notified == 1


def test_excel_only_sends_chile_any_modality_or_foreign_remote_open_to_chile(db, monkeypatch):
    from app.agent.report_eligibility import eligible_from_chile

    samples = [
        ("Chile presencial", "Chile", "Santiago", "Presencial", False, True),
        ("Chile híbrida", "", "Valparaíso, Chile", "Híbrido", False, True),
        ("Chile remota", "CL", "Remoto", "Remoto", True, True),
        ("Puerto Rico LATAM", "Puerto Rico", "LATAM Only", "Remoto", True, True),
        ("España mundial", "España", "Worldwide", "Fully remote", True, True),
        ("España presencial", "España", "Madrid", "Presencial", False, False),
        ("Panamá híbrida", "Panamá", "LATAM", "Híbrido", True, False),
        ("España remota solo Europa", "España", "Europe Only", "Remoto", True, False),
        ("Solo Canadá", "Canadá", "Canada Only", "Remoto", True, False),
        ("Remoto sin elegibilidad", "", "Remote", "Remoto", True, False),
        ("LATAM excluye Chile", "", "LATAM, excepto Chile", "Remoto", True, False),
        ("Remoto temporal", "", "Worldwide", "Remoto temporal", True, False),
    ]
    expected = set()
    for idx, (name, country, loc, modality, remote, wanted) in enumerate(samples, 1):
        job = _offer(idx, name)
        job.country, job.location, job.modality, job.remote = country, loc, modality, remote
        assert eligible_from_chile(job) == wanted
        db.add(job)
        if wanted:
            expected.add(name)
    db.commit()

    async def inspect(batch, key):
        workbook = load_workbook(BytesIO(batch.attachment))
        assert workbook.sheetnames == ["Dashboard", "Ofertas"]
        rows = list(workbook["Ofertas"].iter_rows(min_row=4))
        assert {row[1].value for row in rows} == expected
        assert all(row[13].hyperlink.target.startswith("https://") for row in rows)
        return True

    settings = get_settings().model_copy(
        update={"jobs_report_to": "owner@example.org", "resend_from": "reports@example.org", "resend_api_key": "fake"}
    )
    monkeypatch.setattr(digest_delivery, "_post_report", inspect)
    assert asyncio.run(digest_delivery.deliver_jobs_report(db, settings)) == len(expected)
    assert len(list(db.scalars(select(Job)))) == len(samples)
    assert asyncio.run(digest_delivery.deliver_jobs_report(db, settings)) == 0


def test_old_pending_unfiltered_workbook_is_replaced_without_deleting_jobs(db, monkeypatch):
    offers = [_offer(1, "En Chile"), _offer(2, "Presencial en Madrid")]
    offers[1].country = "España"
    db.add_all(offers)
    db.commit()

    from app.models import JobReportItem

    batch = JobReportBatch(
        id="before",
        recipient="owner@example.org",
        sender="reports@example.org",
        attachment=build_jobs_xlsx(offers),
    )
    db.add(batch)
    db.flush()
    db.add_all(JobReportItem(job_id=job.id, batch_id=batch.id) for job in offers)
    db.commit()

    async def inspect(new_batch, key):
        assert new_batch.id != "before"
        workbook = load_workbook(BytesIO(new_batch.attachment))
        assert workbook["Ofertas"].max_row == 4
        assert workbook["Ofertas"]["B4"].value == "En Chile"
        return True

    settings = get_settings().model_copy(
        update={"jobs_report_to": "owner@example.org", "resend_from": "reports@example.org", "resend_api_key": "fake"}
    )
    monkeypatch.setattr(digest_delivery, "_post_report", inspect)
    assert asyncio.run(digest_delivery.deliver_jobs_report(db, settings)) == 1
    assert db.get(Job, offers[1].id) is not None
    assert not offers[1].notified


def test_country_restriction_overrides_aggregator_tag_in_sent_workbook(db, monkeypatch):
    cases = [
        ("Country Manager, Brazil", "remoteok", "Latin America", "We are growing our LATAM business.", False),
        ("Remote LATAM but Brazil only", "remoteok", "Latin America", "Hiring location: Brazil.", False),
        ("Chile portal tag conflicts", "remoteok", "Chile", "Location: Brazil.", False),
        ("Global tag with a residency limit", "jobicy", "Worldwide", "Candidates must be based in Mexico.", False),
        ("Remote LATAM confirmed", "remoteok", "Latin America", "Open to candidates based in LATAM.", True),
        ("Brazil territory hired in Chile", "remoteok", "Latin America", "Hiring location: Chile.", True),
        ("Global confirmed without country in title", "remoteok", "Worldwide", "Hiring location: Worldwide.", True),
        (
            "Two conflicting criteria",
            "remoteok",
            "Worldwide",
            "Hiring location: Worldwide. Candidates must be based in Brazil.",
            False,
        ),
    ]
    already = set()
    for idx, (title, source, location, description, expected) in enumerate(cases, 1):
        job = _offer(idx, title)
        job.source, job.country, job.location, job.description = source, "", location, description
        job.remote, job.modality = True, "Remoto"
        db.add(job)
        if expected:
            already.add(title)
    db.commit()

    async def inspect(batch, key):
        workbook = load_workbook(BytesIO(batch.attachment))
        assert {row[1].value for row in workbook["Ofertas"].iter_rows(min_row=4)} == already
        return True

    settings = get_settings().model_copy(
        update={"jobs_report_to": "owner@example.org", "resend_from": "reports@example.org", "resend_api_key": "fake"}
    )
    monkeypatch.setattr(digest_delivery, "_post_report", inspect)
    assert asyncio.run(digest_delivery.deliver_jobs_report(db, settings)) == len(already)
    assert len(list(db.scalars(select(Job)))) == len(cases)
