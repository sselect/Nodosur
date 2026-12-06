from urllib.parse import quote

from app.agent.official_alerts import parse_official_alert

LI = "LinkedIn <jobalerts-noreply@linkedin.com>"
CT = "Computrabajo <trabajos_cl@computrabajo.com>"
INDEED = "Indeed <donotreply@match.indeed.com>"


def _linkedin(ident, location):
    return f"""
    <table><tr>
    <td><a href="https://www.linkedin.com/comm/jobs/view/{ident}/?midToken=fake"><img alt="Compañía"></a></td>
    <td><a href="https://www.linkedin.com/comm/jobs/view/{ident}/?otpToken=fake">Consultor Oracle</a>
    <p class="foo line-clamp-1">Compañía S.A. · {location}</p></td>
    </tr></table>
    """


def _computrabajo(url, location, badge=""):
    return f"""
    <a href="https://go.computrabajo.com/go/app/o_detail?url={quote(url, safe="")}&amp;eml=fake">
    <table><tr><td><span>{badge}</span></td></tr>
    <tr><td class="title_oferta"><strong>Consultor OIC</strong></td></tr>
    <tr><td class="texto_oferta"><span><img alt="verificada">Otra Empresa</span></td></tr>
    <tr><td class="texto_oferta">{location}</td></tr></table></a>
    """


def test_linkedin_allows_chile_all_modes_and_abroad_only_confirmed_remote():
    html = "".join(
        _linkedin(ident, loc)
        for ident, loc in enumerate(
            (
                "Santiago, Chile (Presencial)",
                "Valparaíso, Chile (Híbrido)",
                "Chile (En remoto)",
                "Europa (En remoto)",
                "España (En remoto)",
                "Estados Unidos (Presencial)",
                "LATAM (En remoto)",
                "Worldwide (Fully remote)",
                "LATAM (Híbrido)",
                "Remoto",
                "LatAm, excepto Chile (Remote)",
            ),
            5000,
        )
    )
    rows = parse_official_alert(LI, html + _linkedin(5000, "Chile"))
    assert [row.external_id for row in rows] == ["5000", "5001", "5002", "5006", "5007"]
    assert rows[0].url == "https://www.linkedin.com/jobs/view/5000/"
    assert rows[0].company == "Compañía S.A."
    assert rows[0].country == "Chile"
    assert not rows[0].remote
    assert rows[1].modality == "híbrido"
    assert rows[2].remote


def test_computrabajo_extracts_public_path_without_private_redirect_parameters():
    key = "ab" * 16
    path = f"/ofertas-de-trabajo/consultor-oic-{key}"
    url = f"https://cl.computrabajo.com{path}"
    rows = parse_official_alert(CT, _computrabajo(url + "?utm_campaign=fake", "Santiago Centro, R.Metropolitana"))
    assert [row.url for row in rows] == [url]
    assert rows[0].external_id == key
    assert rows[0].country == "Chile"
    assert rows[0].title == "Consultor OIC"
    assert rows[0].company == "Otra Empresa"
    assert not parse_official_alert(CT, _computrabajo(f"https://pa.computrabajo.com{path}", "Panamá", "Teletrabajo"))
    remote = parse_official_alert(CT, _computrabajo(f"https://pa.computrabajo.com{path}", "LATAM", "Teletrabajo"))
    assert [row.remote for row in remote] == [True]
    assert not parse_official_alert(CT, _computrabajo(f"https://cl.computrabajo.com.evil.example{path}", "Chile"))


def test_indeed_uses_only_direct_public_job_key_and_structured_card():
    def card(url, location):
        return f"""
        <div><a href="{url}">Oracle Cloud Engineer</a>
        <div data-testid="company-name">Ejemplo</div>
        <div data-testid="text-location">{location}</div></div>
        """

    key = "0123456789abcdef"
    link = f"https://cl.indeed.com/rc/clk?jk={key}&amp;token=fake"
    html = card(link, "Chile") + card("https://cts.indeed.com/v1/opaque", "Chile")
    rows = parse_official_alert(INDEED, html)
    assert [row.url for row in rows] == [f"https://cl.indeed.com/viewjob?jk={key}"]
    assert not parse_official_alert(INDEED, card(link, "España (En remoto)"))
    assert not parse_official_alert(INDEED, f'<a href="{link}">Chile</a>')


def test_rejects_suspect_unverified_senders_untrusted_links_and_large_html():
    html = _linkedin(5000, "Chile")
    assert not parse_official_alert("LinkedIn <jobalerts-noreply@linkedin.com.fake.example>", html)
    assert not parse_official_alert(LI, html.replace("www.linkedin.com", "www.linkedin.com@evil.example"))
    assert not parse_official_alert(LI, html + "x" * 750_000)
