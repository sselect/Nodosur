import base64
from email.message import EmailMessage

import httpx
import pytest

from app.agent.gmail_alert_mailbox import AlertMailbox, AlertMailboxError, _parse_message


def encode(sender, result, html="<p>Alerta de prueba</p>"):
    msg = EmailMessage()
    msg["From"] = sender
    msg["Authentication-Results"] = result
    msg.set_content("Vista de texto")
    msg.add_alternative(html, subtype="html")
    return base64.urlsafe_b64encode(msg.as_bytes()).decode().rstrip("=")


@pytest.mark.parametrize(
    ("sender", "result", "accepted"),
    [
        ("jobalerts-noreply@linkedin.com", "mx.google.com; dmarc=pass header.from=linkedin.com", True),
        ("donotreply@match.indeed.com", "mx.google.com; dmarc=pass header.from=match.indeed.com", True),
        ("trabajos_cl@computrabajo.com", "mx.google.com; dmarc=pass header.from=computrabajo.com", True),
        ("jobalerts-noreply@linkedin.com", "falso.example; dmarc=pass header.from=linkedin.com", False),
        ("jobalerts-noreply@linkedin.com", "mx.google.com; dmarc=fail header.from=linkedin.com", False),
        ("jobalerts-noreply@linkedin.com", "mx.google.com; dmarc=pass header.from=falselinkedin.com", False),
        ("otra@linkedin.com", "mx.google.com; dmarc=pass header.from=linkedin.com", False),
    ],
)
def test_message_matches_verified_sender(sender, result, accepted):
    alert = _parse_message(encode(sender, result))
    assert bool(alert) is accepted
    if alert:
        assert alert.sender == sender and alert.html.strip() == "<p>Alerta de prueba</p>"


@pytest.mark.asyncio
async def test_mailbox_only_reads_filtered_messages():
    mailbox = AlertMailbox("alertas@example.com", "fake-id", "fake-secret", "fake-refresh")
    calls = []

    def transport(req):
        calls.append((req.method, req.url.path))
        if req.url.host == "oauth2.googleapis.com":
            assert req.method == "POST"
            return httpx.Response(200, json={"access_token": "fake-token"})
        assert req.url.host == "gmail.googleapis.com"
        assert req.headers["Authorization"] == "Bearer fake-token"
        if req.url.path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "alertas@example.com"})
        if req.url.path.endswith("/messages"):
            assert "in:inbox" in req.url.params["q"]
            assert "from:jobalerts-noreply@linkedin.com" in req.url.params["q"]
            return httpx.Response(200, json={"messages": [{"id": "abc"}, {"id": "../x"}]})
        assert req.url.params["format"] == "raw"
        return httpx.Response(
            200,
            json={
                "raw": encode("jobalerts-noreply@linkedin.com", "mx.google.com; dmarc=pass header.from=linkedin.com")
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        assert len(await mailbox.fetch(client)) == 1
    assert calls == [
        ("POST", "/token"),
        ("GET", "/gmail/v1/users/me/profile"),
        ("GET", "/gmail/v1/users/me/messages"),
        ("GET", "/gmail/v1/users/me/messages/abc"),
    ]


@pytest.mark.asyncio
async def test_wrong_account_never_reads_messages():
    mailbox = AlertMailbox("alertas@example.com", "fake-id", "fake-secret", "fake-refresh")

    def transport(req):
        if req.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "fake-token"})
        assert req.url.path.endswith("/profile")
        return httpx.Response(200, json={"emailAddress": "otra@example.com"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        with pytest.raises(AlertMailboxError, match="no coincide"):
            await mailbox.fetch(client)


@pytest.mark.asyncio
async def test_source_reads_official_cards_without_following_links(monkeypatch):
    from app.agent.gmail_alert_mailbox import AlertEmail
    from app.agent.sources import REGISTRY

    async def fake_mailbox(self, client):
        return [
            AlertEmail(
                "jobalerts-noreply@linkedin.com",
                """
                <table>
                <tr><td><a href="https://www.linkedin.com/comm/jobs/view/42/?x=redacted">Oracle DBA</a>
                <p class="line-clamp-1">Empresa Prueba · Chile (Híbrido)</p></td></tr>
                <tr><td><a href="https://www.linkedin.com/comm/jobs/view/43/?x=redacted">Oracle DBA</a>
                <p class="line-clamp-1">Empresa Prueba · España (Presencial)</p></td></tr>
                </table>
                """,
            )
        ]

    monkeypatch.setattr(AlertMailbox, "fetch", fake_mailbox)

    def no_downloads(req):
        pytest.fail("No se deben visitar los enlaces de los avisos.")

    async with httpx.AsyncClient(transport=httpx.MockTransport(no_downloads)) as client:
        jobs = await REGISTRY["official_email"].fetch(client, ["Oracle"])
    assert [(job.external_id, job.country, job.modality, job.url) for job in jobs] == [
        ("42", "Chile", "híbrido", "https://www.linkedin.com/jobs/view/42/")
    ]
