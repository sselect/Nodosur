from datetime import timedelta

from app.agent.geography import place_key
from app.models import Job, utcnow


def test_only_declared_geography_is_grouped():
    assert place_key("Chile", "Santiago") == "CL"
    assert place_key("", "Valparaíso, Chile") == "CL"
    assert place_key("", "Santiago") == "UNKNOWN"
    assert place_key("", "Remoto") == "UNKNOWN"
    assert place_key("", "remote") == "UNKNOWN"
    assert place_key("", "Anywhere") == "WORLD"
    assert place_key("", "Latin America Only") == "LATAM"
    assert place_key("", "Chile, Mexico") == "MULTIPLE"
    assert place_key("Brasil", "Latin America") == "MULTIPLE"
    assert place_key("", "Santiago, CA") == "UNKNOWN"


def _job(idx, country="", location="", remote=False, days_ago=1, url="https://example.org/job"):
    return Job(
        source="getonboard",
        external_id=str(idx),
        fingerprint=f"geo-{idx}",
        title=f"Cloud Engineer {idx}",
        country=country,
        location=location,
        remote=remote,
        modality="Remoto" if remote else "Híbrido",
        url=url,
        collected_at=utcnow() - timedelta(days=days_ago),
    )


def test_geography_tab_and_endpoint_are_private(admin):
    html = admin.get("/admin").text
    assert 'id="tab-geography"' in html and 'aria-controls="tab-geography"' in html
    admin.post("/admin/logout", follow_redirects=False)
    assert admin.get("/admin/api/geography", follow_redirects=False).status_code in {401, 403}


def test_filter_and_original_links_use_matching_geography(admin, db):
    db.add_all(
        [
            _job(1, "Chile", "Santiago"),
            _job(2, "Chile", "Valparaíso", url="javascript:alert(1)"),
            _job(3, location="LATAM", remote=True),
            _job(4, location="Remoto", remote=True),
            _job(5, location="Chile, Mexico"),
            _job(6, "Chile", "Santiago", days_ago=50),
        ]
    )
    db.commit()
    reply = admin.get("/admin/api/geography?days=30&place=CL")
    assert reply.status_code == 200
    assert reply.headers["cache-control"] == "private, no-store"
    data = reply.json()
    assert data["total"] == 5 and data["count"] == 2 and data["selected"] == "Chile"
    assert {g["key"]: (g["count"], g["scope"]) for g in data["groups"]} == {
        "CL": (2, "country"),
        "LATAM": (1, "region"),
        "MULTIPLE": (1, "unknown"),
        "UNKNOWN": (1, "unknown"),
    }
    assert {row["url"] for row in data["items"]} == {"https://example.org/job", None}
    remote = admin.get("/admin/api/geography?days=90&remote=1").json()
    assert remote["total"] == 2 and not remote["items"]
    assert admin.get("/admin/api/geography?place=invalid").status_code == 422


def test_geography_drilldown_paginates_matching_offers(admin, db):
    db.add_all([_job(i, "Chile", "Santiago") for i in range(25)])
    db.commit()
    first = admin.get("/admin/api/geography?place=CL&page=1").json()
    second = admin.get("/admin/api/geography?place=CL&page=2").json()
    assert first["count"] == second["count"] == 25
    assert len(first["items"]) == 20 and len(second["items"]) == 5
    assert not {item["title"] for item in first["items"]} & {item["title"] for item in second["items"]}
