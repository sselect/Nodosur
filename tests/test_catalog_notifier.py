import asyncio
import json

import httpx
from openpyxl import load_workbook

from app.agent import notifier
from app.catalog import build_catalog
from app.config import get_settings
from app.content import AREAS, all_services, format_clp


def test_build_catalog_formulas(tmp_path):
    path = build_catalog(tmp_path / "cat.xlsx")
    wb = load_workbook(path)
    cat = wb["Catálogo"]
    n = len(all_services())
    assert cat.cell(row=5, column=9).value == "=H5*Notas!$B$6"  # IVA desde la celda de supuestos
    assert cat.cell(row=5, column=10).value == "=H5+I5"
    assert wb["Notas"]["B6"].value == 0.19
    assert cat.auto_filter.ref == f"A4:K{4 + n}"
    quote = wb["Cotizador"]
    assert quote.cell(row=5, column=3).value.startswith("=INDEX(")
    assert wb["Resumen por área"].cell(row=4 + len(AREAS), column=1).value == "Total"


def test_formato_clp():
    assert format_clp(1234567) == "$1.234.567"


def test_digest_html_escapa_contenido():
    jobs = [
        {
            "title": "<script>x</script>",
            "company": "A&B",
            "location": "Chile",
            "url": "https://x/1",
            "source": "getonboard",
            "score": 90,
        }
    ]
    subject, html_body, text = notifier.render_jobs_digest(jobs, "https://nodosur.onrender.com")
    assert "1 nuevas ofertas" in subject
    assert "<script>" not in html_body and "&lt;script&gt;" in html_body
    assert "https://nodosur.onrender.com/admin" in html_body
    assert "[90]" in text


def test_envio_smtp(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent["host"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            sent["tls"] = True

        def login(self, user, pwd):
            sent["login"] = user

        def send_message(self, msg):
            sent["to"] = msg["To"]

    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.gmail.com")
    monkeypatch.setattr(settings, "smtp_user", "ely@gmail.com")
    monkeypatch.setattr(settings, "smtp_password", "app-pass")
    monkeypatch.setattr(notifier.smtplib, "SMTP", FakeSMTP)
    ok = asyncio.run(notifier.send_email("dest@x.cl", "Hola", "<p>hola</p>", "hola"))
    assert ok and sent == {"host": ("smtp.gmail.com", 587), "tls": True, "login": "ely@gmail.com", "to": "dest@x.cl"}


def test_sin_smtp_no_envia():
    assert asyncio.run(notifier.send_email("a@b.cl", "s", "h", "t")) is False


def _resend(monkeypatch, handler, key="re_test_key"):
    settings = get_settings()
    monkeypatch.setattr(settings, "resend_api_key", key)
    monkeypatch.setattr(notifier, "_resend_transport", httpx.MockTransport(handler))


def test_aviso_lead_por_resend(monkeypatch):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "email-1"})

    _resend(monkeypatch, handler)
    ok = asyncio.run(notifier.send_lead_email("owner@x.cl", "Lead", "<p>h</p>", "t", reply_to="ana@pyme.cl"))
    assert ok
    assert seen["url"] == notifier.RESEND_URL and seen["auth"] == "Bearer re_test_key"
    assert seen["body"] == {
        "from": "NodoSur <onboarding@resend.dev>",
        "to": ["owner@x.cl"],
        "subject": "Lead",
        "html": "<p>h</p>",
        "text": "t",
        "reply_to": "ana@pyme.cl",
    }


def test_aviso_lead_usa_resend_from_si_falta_contact_from(monkeypatch):
    seen = {}

    def handler(request):
        seen["from"] = json.loads(request.content)["from"]
        return httpx.Response(200, json={"id": "email-2"})

    _resend(monkeypatch, handler)
    monkeypatch.setattr(get_settings(), "resend_from", "reportes@nodosur.cl")
    assert asyncio.run(notifier.send_lead_email("owner@x.cl", "Lead", "h", "t"))
    assert seen["from"] == "reportes@nodosur.cl"
    monkeypatch.setattr(get_settings(), "contact_from", "NodoSur <avisos@nodosur.cl>")
    assert asyncio.run(notifier.send_lead_email("owner@x.cl", "Lead", "h", "t"))
    assert seen["from"] == "NodoSur <avisos@nodosur.cl>"


def test_aviso_lead_resend_rechaza_o_falla_sin_excepcion(monkeypatch):
    monkeypatch.setattr(get_settings(), "contact_from", "NodoSur <avisos@nodosur.cl>")
    _resend(monkeypatch, lambda request: httpx.Response(403, json={"message": "testing domain"}))
    assert asyncio.run(notifier.send_lead_email("owner@x.cl", "Lead", "h", "t")) is False

    def down(request):
        raise httpx.ConnectError("sin red", request=request)

    _resend(monkeypatch, down)
    assert asyncio.run(notifier.send_lead_email("owner@x.cl", "Lead", "h", "t")) is False


def test_aviso_lead_sin_destinatario_o_sin_clave_no_envia(monkeypatch):
    calls = []
    _resend(monkeypatch, lambda request: calls.append(request) or httpx.Response(200, json={"id": "x"}))
    assert asyncio.run(notifier.send_lead_email("", "Lead", "h", "t")) is False
    monkeypatch.setattr(get_settings(), "resend_api_key", "")
    # Sin clave de Resend intenta SMTP, que en tests no está configurado.
    assert asyncio.run(notifier.send_lead_email("owner@x.cl", "Lead", "h", "t")) is False
    assert calls == []
