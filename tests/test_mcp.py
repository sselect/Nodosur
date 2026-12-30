"""Criterios de aceptación del MCP interno (docs/mcp.md)."""

import asyncio

import pytest

from app.config import Settings, get_settings
from app.main import app
from app.mcp.privacy import mask_sensitive
from app.models import AgentRun, ChangeRequest, Job, Lead
from app.routers import admin as admin_router

TOKEN = "clave-mcp-de-prueba-0123456789-abcdef"
READ_TOOLS = {"list_services", "search_jobs", "list_prospects", "list_leads", "get_agent_status", "list_requests"}
PROPOSE_TOOLS = {"propose_lead_status", "propose_job_status", "propose_agent_run"}


@pytest.fixture
def mcp_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "mcp_token", TOKEN)


@pytest.fixture
def rpc(client, mcp_token):
    """Llama al endpoint real por HTTP, igual que un cliente MCP."""

    def call(method, params=None, token=TOKEN, **headers):
        return client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers={
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-06-18",
                **({"Authorization": f"Bearer {token}"} if token else {}),
                **headers,
            },
        )

    return call


@pytest.fixture
def tool(rpc):
    def call(name, **arguments):
        r = rpc("tools/call", {"name": name, "arguments": arguments})
        assert r.status_code == 200, r.text
        return r.json()["result"]

    return call


@pytest.fixture
def lead(db):
    row = Lead(name="Ana", email="ana@example.com", company="Andes", service="SOP-01", message="Mi RUT es 12.345.678-5")
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def job(db):
    row = Job(
        source="remotive",
        external_id="1",
        fingerprint="f1",
        url="https://example.com/1",
        title="Soporte TI N2",
        company="Retail",
        remote=True,
        score=80,
    )
    db.add(row)
    db.commit()
    return row


# ---------- Acceso ----------
def test_apagado_sin_clave(client):
    assert client.post("/mcp", json={}).status_code == 404


@pytest.mark.parametrize("token", ["", "mala", "token-de-prueba-123", "ñandú"])
def test_rechaza_claves_invalidas(rpc, token):
    r = rpc("tools/list", token=token.encode() if token == "ñandú" else token)
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_rechaza_origen_web_ajeno(rpc):
    assert rpc("tools/list", Origin="https://malo.example").status_code == 403


def test_clave_mcp_no_abre_el_panel_ni_el_agente(client, mcp_token):
    headers = {"Authorization": f"Bearer {TOKEN}", "X-NodoSur": "1"}
    assert client.get("/admin/api/change-requests", headers=headers).status_code == 401
    assert client.post("/admin/api/change-requests/1/approve", headers=headers).status_code == 401
    assert client.post("/api/agent/run", headers=headers).status_code == 401


def test_prod_exige_clave_mcp_fuerte_y_propia():
    strong = "x" * 40
    base = {"env": "prod", "secret_key": strong, "admin_password": strong, "agent_token": "a" * 40}
    Settings(**base, mcp_token="").validate_for_prod()
    Settings(**base, mcp_token="m" * 40).validate_for_prod()
    for bad in ("corta", "a" * 40):
        with pytest.raises(RuntimeError, match="MCP_TOKEN"):
            Settings(**base, mcp_token=bad).validate_for_prod()


# ---------- Lectura ----------
def test_inicializa_y_lista_herramientas(rpc):
    init = rpc(
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
    ).json()["result"]
    assert init["serverInfo"]["name"] == "nodosur"
    tools = {t["name"]: t for t in rpc("tools/list").json()["result"]["tools"]}
    assert set(tools) == READ_TOOLS | PROPOSE_TOOLS
    for name, spec in tools.items():
        assert spec["annotations"]["readOnlyHint"] is (name in READ_TOOLS)
        assert spec["description"]


def test_catalogo(tool):
    services = tool("list_services")["structuredContent"]["services"]
    assert len(services) == 25 and services[0]["price_from_clp"] > 0
    only_ia = tool("list_services", area="ia")["structuredContent"]["services"]
    assert {s["code"] for s in only_ia} == {"IA-01", "IA-02", "IA-03", "IA-04"}
    assert tool("list_services", area="nada")["isError"]


def test_busca_ofertas_prospectos_y_agente(tool, job):
    found = tool("search_jobs", query="soporte", min_score=70, remote=True)["structuredContent"]
    assert found["total"] == 1 and found["items"][0]["url"] == job.url
    assert tool("search_jobs", remote=False)["structuredContent"]["total"] == 0
    assert tool("search_jobs", status="inventado")["isError"]
    assert tool("list_prospects")["structuredContent"]["companies"][0]["company"] == "Retail"
    status = tool("get_agent_status")["structuredContent"]
    assert status["agent"]["active"] is True and status["sources"] and status["runs"] == []


def test_leads_enmascarados_y_filtrados(tool, lead):
    leads = tool("list_leads", status="new")["structuredContent"]["leads"]
    assert leads[0]["email"] == "ana@example.com"
    assert "12.345.678" not in leads[0]["message"] and "[RUT oculto]" in leads[0]["message"]
    assert tool("list_leads", status="won")["structuredContent"]["leads"] == []


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("rut 12345678-K", "12345678"),
        ("rut 9.876.543-2.", "9.876.543"),
        ("tarjeta 4111 1111 1111 1111", "4111"),
        ("mi contraseña es: Hola123!", "Hola123"),
        ("password=abc123", "abc123"),
    ],
)
def test_enmascara_datos_sensibles(text, hidden):
    assert hidden not in mask_sensitive(text)


def test_no_enmascara_texto_normal():
    text = "Somos 45 personas, fono +56 9 1234 5678, presupuesto 1.500.000. ¿Cambian la contraseña del wifi?"
    assert mask_sensitive(text) == text


# ---------- Propuestas y aprobación ----------
def pending(admin):
    return [r for r in admin.get("/admin/api/change-requests").json() if r["status"] == "pending"]


def test_lead_cambia_solo_al_aprobar(tool, admin, db, lead):
    out = tool("propose_lead_status", lead_id=lead.id, status="contacted", reason="Ya respondió")["structuredContent"]
    assert out["status"] == "pending"
    db.refresh(lead)
    assert lead.status == "new"
    assert admin.get("/admin/api/stats").json()["pending_requests"] == 1

    row = pending(admin)[0]
    assert "Nuevo → Contactado" in row["summary"] and row["reason"] == "Ya respondió"
    url = f"/admin/api/change-requests/{row['id']}/approve"
    assert admin.post(url, headers={"X-NodoSur": ""}).status_code == 403
    assert admin.post(url).json()["status"] == "approved"
    db.refresh(lead)
    assert lead.status == "contacted"
    assert admin.post(url).status_code == 409  # una sola vez
    assert tool("list_requests")["structuredContent"]["requests"][0]["status"] == "approved"


def test_rechazar_no_aplica(tool, admin, db, job):
    tool("propose_job_status", job_id=job.id, status="applied")
    row = pending(admin)[0]
    assert admin.post(f"/admin/api/change-requests/{row['id']}/reject").json()["status"] == "rejected"
    db.refresh(job)
    assert job.status == "new"
    assert admin.post(f"/admin/api/change-requests/{row['id']}/approve").status_code == 409


def test_aprobar_oferta(tool, admin, db, job):
    tool("propose_job_status", job_id=job.id, status="saved")
    admin.post(f"/admin/api/change-requests/{pending(admin)[0]['id']}/approve")
    db.refresh(job)
    assert job.status == "saved"


def test_solicitud_desactualizada_no_pisa_el_valor(tool, admin, db, lead):
    tool("propose_lead_status", lead_id=lead.id, status="contacted")
    admin.patch(f"/admin/api/leads/{lead.id}", json={"status": "won"})
    row = pending(admin)[0]
    assert admin.post(f"/admin/api/change-requests/{row['id']}/approve").json()["status"] == "stale"
    db.refresh(lead)
    assert lead.status == "won"


def test_ejecutar_agente_requiere_aprobacion(tool, admin, db, monkeypatch):
    calls = []

    async def fake_run(session, **kwargs):
        calls.append(kwargs)
        return AgentRun(status="ok")

    monkeypatch.setattr(admin_router, "run_agent", fake_run)
    tool("propose_agent_run")
    assert calls == []
    admin.post(f"/admin/api/change-requests/{pending(admin)[0]['id']}/approve")
    assert calls == [{"trigger": "manual", "force": True}]


def test_propuestas_repetidas_o_invalidas(tool, db, lead):
    first = tool("propose_lead_status", lead_id=lead.id, status="contacted")["structuredContent"]
    again = tool("propose_lead_status", lead_id=lead.id, status="contacted")["structuredContent"]
    assert first["id"] == again["id"] and db.query(ChangeRequest).count() == 1
    assert tool("propose_lead_status", lead_id=lead.id, status="new")["isError"]  # ya está así
    assert tool("propose_lead_status", lead_id=999, status="won")["isError"]
    assert tool("propose_lead_status", lead_id=lead.id, status="borrado")["isError"]
    assert tool("propose_job_status", job_id=999, status="saved")["isError"]


def test_solicitud_inexistente(admin):
    assert admin.post("/admin/api/change-requests/99/approve").status_code == 404


def test_aprobacion_concurrente_aplica_una_vez(db, lead):
    from app import change_requests as cr
    from app.db import SessionLocal

    req = cr.propose_status(db, "lead_status", lead.id, "won")
    with SessionLocal() as a, SessionLocal() as b:
        assert a.get(ChangeRequest, req.id).status == b.get(ChangeRequest, req.id).status == "pending"
        assert cr.decide(a, req.id, approve=True).status == "approved"
        with pytest.raises(cr.AlreadyDecided):
            cr.decide(b, req.id, approve=True)


def test_cliente_oficial_del_sdk(mcp_token, job):
    """El cliente MCP oficial conecta, lista y llama contra la app completa."""
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def scenario():
        async with app.router.lifespan_context(app):
            http = httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), headers={"Authorization": f"Bearer {TOKEN}"}
            )
            async with http, streamable_http_client("http://testserver/mcp", http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    names = {t.name for t in (await session.list_tools()).tools}
                    result = await session.call_tool("search_jobs", {"query": "soporte"})
                    return names, result

    names, result = asyncio.run(scenario())
    assert names == READ_TOOLS | PROPOSE_TOOLS
    assert result.structured_content["total"] == 1
