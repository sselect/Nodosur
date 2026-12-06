"""Lectura acotada de alertas por Gmail API; no sigue enlaces ni guarda los mensajes."""

import asyncio
import base64
import binascii
import re
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr

import httpx

_OAUTH = "https://oauth2.googleapis.com/token"
_GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
_SENDERS = {
    "jobalerts-noreply@linkedin.com": "linkedin.com",
    "donotreply@match.indeed.com": "indeed.com",
    "trabajos_cl@computrabajo.com": "computrabajo.com",
}
_QUERY = "in:inbox newer_than:3d {" + " ".join("from:" + sender for sender in _SENDERS) + "}"
_MAX_RAW = 700_000
_MAX_HTML = 350_000


class AlertMailboxError(RuntimeError):
    """Error apto para registrar: no contiene mensajes ni credenciales."""


@dataclass(frozen=True)
class AlertEmail:
    sender: str
    html: str


@dataclass(frozen=True)
class AlertMailbox:
    email: str
    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)

    async def fetch(self, client: httpx.AsyncClient) -> list[AlertEmail]:
        if not all((self.email, self.client_id, self.client_secret, self.refresh_token)):
            raise AlertMailboxError("Falta configurar la casilla dedicada de alertas.")
        auth = await _json(
            client,
            "POST",
            _OAUTH,
            data={
                "grant_type": "refresh_token",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
            },
        )
        token = auth.get("access_token")
        if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]{1,8192}", token):
            raise AlertMailboxError("Gmail no devolvió un token válido.")
        headers = {"Authorization": f"Bearer {token}"}
        profile = await _json(client, "GET", _GMAIL + "/profile", headers=headers)
        if str(profile.get("emailAddress", "")).casefold() != self.email.strip().casefold():
            raise AlertMailboxError("La cuenta OAuth no coincide con la casilla dedicada.")
        messages = await _json(
            client,
            "GET",
            _GMAIL + "/messages",
            headers=headers,
            params={"q": _QUERY, "maxResults": 30},
        )
        items = messages.get("messages", [])
        if not isinstance(items, list):
            raise AlertMailboxError("Respuesta inesperada al listar alertas.")
        limit = asyncio.Semaphore(4)

        async def read(item) -> AlertEmail | None:
            identifier = item.get("id") if isinstance(item, dict) else None
            if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
                return None
            async with limit:
                data = await _json(
                    client, "GET", f"{_GMAIL}/messages/{identifier}", headers=headers, params={"format": "raw"}
                )
            return _parse_message(data.get("raw"))

        results = await asyncio.gather(*(read(item) for item in items[:30]))
        return [alert for alert in results if alert is not None]


async def _json(client: httpx.AsyncClient, method: str, url: str, **kwargs) -> dict:
    try:
        response = await client.request(method, url, follow_redirects=False, **kwargs)
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError):
        raise AlertMailboxError("No se pudo leer la API de Gmail. Revisa la autorización OAuth.") from None
    if not isinstance(data, dict):
        raise AlertMailboxError("Respuesta inesperada de Gmail.")
    return data


def _parse_message(raw) -> AlertEmail | None:
    if not isinstance(raw, str) or not raw or len(raw) > _MAX_RAW:
        return None
    try:
        decoded = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
        msg = BytesParser(policy=policy.default).parsebytes(decoded)
        from_headers = msg.get_all("From", [])
        if len(from_headers) != 1:
            return None
        sender = parseaddr(str(from_headers[0]), strict=True)[1].casefold()
        provider = _SENDERS.get(sender)
        if not provider or not _authenticated(msg, provider):
            return None
        part = msg.get_body(preferencelist=("html",))
        if part is None:
            return None
        content = part.get_content()
    except (ValueError, LookupError, binascii.Error):
        return None
    return AlertEmail(sender, content) if isinstance(content, str) and 0 < len(content) <= _MAX_HTML else None


def _authenticated(msg, provider: str) -> bool:
    # Solo el primer Authentication-Results de Gmail, no cabeceras de reenvíos
    # transparentes ni resultados introducidos en el cuerpo del mensaje.
    results = msg.get_all("Authentication-Results", [])
    if not results:
        return False
    issuer, *clauses = str(results[0]).split(";")
    if issuer.strip().casefold() != "mx.google.com":
        return False
    domains = []
    for clause in clauses:
        if not re.match(r"\s*dmarc=pass(?:\s|$)", clause, re.I):
            continue
        value = re.search(r"(?:^|\s)header\.from=([a-z0-9.-]+)(?:\s|$)", clause, re.I)
        if value:
            domains.append(value[1].casefold())
    return any(domain == provider or domain.endswith("." + provider) for domain in domains)
