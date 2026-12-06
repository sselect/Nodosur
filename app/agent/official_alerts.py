"""Parse job cards in official alert email; never fetch or follow a link."""

import re
from dataclasses import dataclass, field
from email.utils import parseaddr
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from app.agent.report_eligibility import CHILE_LOCATIONS, eligible_from_chile
from app.agent.sources.base import JobPosting, normalize

SENDERS = {
    "jobalerts-noreply@linkedin.com": "linkedin_alerts",
    "donotreply@match.indeed.com": "indeed_alerts",
    "jobs@indeed.com": "indeed_alerts",
    "trabajos_cl@computrabajo.com": "computrabajo_alerts",
}
CT_HOSTS = frozenset({"cl.computrabajo.com", "cr.computrabajo.com", "pa.computrabajo.com"})
LI_HOSTS = frozenset({"www.linkedin.com", "linkedin.com", "cl.linkedin.com", "es.linkedin.com"})
INDEED_HOSTS = frozenset({"www.indeed.com", "cl.indeed.com", "es.indeed.com", "cr.indeed.com", "pa.indeed.com"})
CHILE_CITIES = re.compile(
    r"\b(?:r\.?\s*metropolitana|region metropolitana|las condes|nunoa|providencia|puente alto|santiago centro)\b"
)
MODES = {
    "en remoto": "remoto",
    "remoto": "remoto",
    "remote": "remoto",
    "100% remoto": "remoto",
    "full remote": "remoto",
    "fully remote": "remoto",
    "teletrabajo": "remoto",
    "hibrido": "híbrido",
    "hibrida": "híbrido",
    "hybrid": "híbrido",
    "presencial": "presencial",
    "en persona": "presencial",
    "on-site": "presencial",
    "onsite": "presencial",
}
VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
IGNORED_TAGS = frozenset({"style", "script", "head", "template"})


@dataclass(eq=False)
class _Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    parent: "_Node | None" = None
    children: list["_Node | str"] = field(default_factory=list)

    def nodes(self):
        stack = list(reversed(self.children))
        while stack:
            item = stack.pop()
            if isinstance(item, _Node) and item.tag not in IGNORED_TAGS:
                yield item
                stack.extend(reversed(item.children))

    def text(self) -> str:
        stack = list(reversed(self.children))
        out = []
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                out.append(item)
            elif item.tag not in IGNORED_TAGS:
                stack.extend(reversed(item.children))
        return " ".join(" ".join(out).split())

    def has_class(self, name: str) -> bool:
        return name in self.attrs.get("class", "").split()


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, dict((k, v or "") for k, v in attrs), self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _url(href: str):
    try:
        parts = urlsplit(href)
        if parts.scheme == "https" and parts.hostname == parts.netloc:
            return parts
    except ValueError:
        pass
    return None


def _canonical(source: str, href: str) -> tuple[str, str] | None:
    url = _url(href)
    if url is None:
        return None
    if source == "linkedin_alerts" and url.hostname in LI_HOSTS:
        match = re.fullmatch(r"/(?:comm/)?jobs/view/([0-9]{1,20})/?", url.path)
        if match:
            key = match[1]
            return key, f"https://www.linkedin.com/jobs/view/{key}/"
    if source == "computrabajo_alerts":
        if url.hostname == "go.computrabajo.com" and url.path == "/go/app/o_detail":
            url = _url(parse_qs(url.query).get("url", [""])[0])
        if url is not None and url.hostname in CT_HOSTS:
            match = re.fullmatch(r"/ofertas-de-trabajo/[a-z0-9-]+-([a-f0-9]{32})/?", url.path, re.IGNORECASE)
            if match:
                return match[1].lower(), f"https://{url.hostname}{url.path.rstrip('/')}"
    if source == "indeed_alerts" and url.hostname in INDEED_HOSTS and url.path in {"/viewjob", "/rc/clk"}:
        key = parse_qs(url.query).get("jk", [""])[0].lower()
        if re.fullmatch(r"[a-f0-9]{16}", key):
            return key, f"https://{url.hostname}/viewjob?jk={key}"
    return None


def _linkedin(anchor: _Node) -> tuple[str, str, str, str] | None:
    if not anchor.text():
        return None
    parent = anchor.parent
    for _ in range(4):
        if parent is None or parent.tag in {"td", "tr", "table"}:
            break
        parent = parent.parent
    if parent is None or parent.tag != "td":
        return None
    # This cell contains exactly one title and the adjacent metadata paragraph.
    for node in parent.nodes():
        if node.tag == "p" and node.has_class("line-clamp-1"):
            company, sep, location = node.text().partition(" · ")
            if sep:
                return anchor.text(), company, location, ""
    return None


def _computrabajo(anchor: _Node) -> tuple[str, str, str, str] | None:
    nodes = list(anchor.nodes())
    titles = [node.text() for node in nodes if node.has_class("title_oferta")]
    info = [node.text() for node in nodes if node.has_class("texto_oferta")]
    if len(titles) == 1 and len(info) == 2:
        modes = {MODES[mode] for node in nodes if node.tag == "span" and (mode := normalize(node.text())) in MODES}
        return titles[0], info[0], info[1], next(iter(modes)) if len(modes) == 1 else ""
    return None


def _indeed(anchor: _Node) -> tuple[str, str, str, str] | None:
    # Only accept descriptive cards with a usable official direct job link.
    parent = anchor.parent
    for _ in range(4):
        if parent is None:
            return None
        nodes = list(parent.nodes())
        if (
            sum(
                node.tag == "a" and _canonical("indeed_alerts", node.attrs.get("href", "")) is not None
                for node in nodes
            )
            != 1
        ):
            return None
        company = [node.text() for node in nodes if node.attrs.get("data-testid") == "company-name"]
        location = [node.text() for node in nodes if node.attrs.get("data-testid") == "text-location"]
        if len(company) == len(location) == 1:
            return anchor.text(), company[0], location[0], ""
        parent = parent.parent
    return None


def parse_official_alert(sender: str, html: str) -> list[JobPosting]:
    """Extract eligible, de-identified job cards from a caller-authenticated message.

    The caller validates delivery authenticity before giving this parser the sender and
    text/html MIME part. Unknown layouts, links and locations fail closed.
    """
    source = SENDERS.get(parseaddr(sender)[1].lower())
    if source is None or len(html) > 750_000:
        return []
    tree = _Tree()
    tree.feed(html)
    tree.close()
    parse = {"linkedin_alerts": _linkedin, "computrabajo_alerts": _computrabajo, "indeed_alerts": _indeed}[source]
    seen = set()
    offers = []
    for node in tree.root.nodes():
        if node.tag != "a" or not (canonical := _canonical(source, node.attrs.get("href", ""))):
            continue
        key, url = canonical
        if key in seen or not (card := parse(node)):
            continue
        title, company, location, modality = card
        if not title or not company or not location or max(len(title), len(company), len(location)) > 300:
            continue
        if match := re.fullmatch(r"(.+?)\s*\(([^()]+)\)", location):
            if mode := MODES.get(normalize(match[2])):
                if modality and modality != mode:
                    continue
                location, modality = match[1], mode
        loc = normalize(location)
        regions = {part.strip() for part in re.split(r"[,;/|•]", loc)}
        country = "Chile" if regions & CHILE_LOCATIONS else ""
        if (
            not country
            and source == "computrabajo_alerts"
            and url.startswith("https://cl.")
            and CHILE_CITIES.search(loc)
        ):
            country = "Chile"
        job = JobPosting(source, key, url, title, company, location, country, modality == "remoto", modality)
        if eligible_from_chile(job):
            offers.append(job)
            seen.add(key)
    return offers
