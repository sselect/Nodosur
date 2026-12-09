import re
from html import unescape

from app.agent.scoring import score_job
from app.agent.sources.base import JobPosting


def test_radar_cloud_profile_preserves_configuration_when_loading(admin):
    before = admin.get("/admin/api/config").json()
    html = admin.get("/admin").text
    assert "<title>Radar NodoSur" in html
    match = re.search(r'id="cfg-cloud-profile".*?data-keywords="([^"]+)"', html, re.S)
    assert match
    complete = [x.strip() for x in unescape(match[1]).split(",")]
    assert complete[:8] == [
        "oracle cloud",
        "cloud engineer",
        "cloud architect",
        "cloud support",
        "cloud devops",
        "devops cloud",
        "soporte oracle",
        "oracle support",
    ]
    assert admin.get("/admin/api/config").json() == before
    saved = admin.put("/admin/api/config", json=dict(before, keywords=complete)).json()
    assert saved.pop("keywords") == complete
    assert {k: v for k, v in saved.items() if k != "updated_at"} == {
        k: v for k, v in before.items() if k not in {"keywords", "updated_at"}
    }


def test_profile_scores_requested_roles_and_ignores_unrelated_job(admin):
    html = admin.get("/admin").text
    value = re.search(r'id="cfg-cloud-profile".*?data-keywords="([^"]+)"', html, re.S)
    assert value
    terms = [x.strip() for x in unescape(value[1]).split(",")]
    for title in ["Oracle Cloud Engineer", "Oracle Cloud Architect", "Soporte Oracle", "Cloud DevOps"]:
        job = JobPosting(source="test", external_id="1", title=title, url="https://example.org", location="Chile")
        score, matched = score_job(job, terms, ["Chile"])
        assert score >= 55 and matched
    missed = JobPosting(source="test", external_id="2", title="Product Designer", url="https://example.org")
    assert score_job(missed, terms, ["Chile"]) == (0, [])
