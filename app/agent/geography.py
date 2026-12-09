"""Agrupa ubicaciones declaradas para el panel, sin geocodificar ni inferir elegibilidad."""

import re
from collections import Counter
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.report import safe_url
from app.agent.sources.base import normalize
from app.models import Job, utcnow

PLACES = {
    "CL": ("Chile", "chile", "cl"),
    "AR": ("Argentina", "argentina", "ar"),
    "BR": ("Brasil", "brasil", "brazil", "br"),
    "CO": ("Colombia", "colombia", "co"),
    "CR": ("Costa Rica", "costa rica", "cr"),
    "EC": ("Ecuador", "ecuador", "ec"),
    "MX": ("México", "mexico", "mx"),
    "PA": ("Panamá", "panama", "pa"),
    "PE": ("Perú", "peru", "pe"),
    "PR": ("Puerto Rico", "puerto rico", "pr"),
    "UY": ("Uruguay", "uruguay", "uy"),
    "US": ("Estados Unidos", "united states", "estados unidos", "usa", "us", "ee. uu."),
    "CA": ("Canadá", "canada", "ca"),
    "DE": ("Alemania", "germany", "alemania", "de"),
    "ES": ("España", "spain", "espana", "es"),
    "GB": ("Reino Unido", "united kingdom", "reino unido", "uk", "gb"),
    "FR": ("Francia", "france", "francia", "fr"),
    "PT": ("Portugal", "portugal", "pt"),
    "LATAM": ("Latinoamérica", "latam", "latin america", "latinoamerica", "america latina", "latam only"),
    "SOUTH_AMERICA": ("Sudamérica", "south america", "sudamerica", "america del sur"),
    "NORTH_AMERICA": ("Norteamérica", "north america", "norteamerica", "america del norte"),
    "AMERICAS": ("Américas", "americas", "the americas", "america"),
    "EUROPE": ("Europa", "europe", "europa", "eu", "europe only"),
    "EMEA": ("EMEA", "emea"),
    "APAC": ("Asia-Pacífico", "apac", "asia pacific", "asia-pacific"),
    "WORLD": (
        "Mundial declarado",
        "worldwide",
        "global",
        "world",
        "anywhere",
        "todo el mundo",
        "remoto (global)",
    ),
}
REGIONS = {"LATAM", "SOUTH_AMERICA", "NORTH_AMERICA", "AMERICAS", "EUROPE", "EMEA", "APAC", "WORLD"}
ALIASES = {alias: code for code, (_, *aliases) in PLACES.items() for alias in aliases}
LABELS = {code: entry[0] for code, entry in PLACES.items()} | {
    "MULTIPLE": "Varias ubicaciones",
    "UNKNOWN": "Sin ubicación identificable",
}
_LOCATION_PARTS = re.compile(r"[,;/|•]")


def place_key(country: str, location: str) -> str:
    country = normalize(country)
    location = normalize(location)
    parts = _LOCATION_PARTS.split(location)
    # No se deduce un país desde el nombre de la ciudad ni desde el título.
    codes = {
        ALIASES[part.strip().removesuffix(" only").strip()]
        for part in parts
        if part.strip().removesuffix(" only").strip() in ALIASES
    }
    # Los códigos de dos letras no son fiables en fragmentos de ciudad (p. ej. "CA").
    codes = {
        code
        for code in codes
        if any(
            ALIASES.get(p.strip().removesuffix(" only").strip()) == code
            and len(p.strip().removesuffix(" only").strip()) > 2
            for p in parts
        )
    }
    if code := ALIASES.get(country):
        codes.add(code)
    if len(codes) > 1:
        return "MULTIPLE"
    return next(iter(codes), "UNKNOWN")


def geography_snapshot(db: Session, days: int, remote: str, place: str, page: int) -> dict:
    since = utcnow() - timedelta(days=days)
    filters = [Job.collected_at >= since]
    if remote:
        filters.append(Job.remote.is_(remote == "1"))

    totals: Counter[str] = Counter()
    pairs = []
    groups = db.execute(
        select(Job.country, Job.location, func.count(Job.id)).where(*filters).group_by(Job.country, Job.location)
    )
    for country, location, count in groups:
        code = place_key(country, location)
        totals[code] += count
        if code == place:
            pairs.append((country, location))

    items = []
    if place and pairs:
        # Un cursor y sólo las columnas necesarias: no cargar descripciones ni adjuntos.
        stmt = (
            select(Job.title, Job.company, Job.url, Job.location, Job.modality, Job.remote, Job.source)
            .add_columns(Job.country)
            .where(*filters)
            .order_by(Job.collected_at.desc(), Job.id.desc())
            .execution_options(yield_per=250)
        )
        matched_pairs = set(pairs)
        skip = (page - 1) * 20
        with db.execute(stmt) as result:
            for title, company, url, location, modality, is_remote, source, country in result:
                if (country, location) not in matched_pairs:
                    continue
                if skip:
                    skip -= 1
                    continue
                items.append(
                    {
                        "title": title,
                        "company": company,
                        "url": safe_url(url),
                        "location": location,
                        "modality": modality or ("Remoto" if is_remote else "No informada"),
                        "source": source,
                    }
                )
                if len(items) == 20:
                    break

    return {
        "total": totals.total(),
        "groups": [
            {
                "key": key,
                "label": LABELS[key],
                "count": count,
                "scope": "region" if key in REGIONS else "country" if key in PLACES else "unknown",
            }
            for key, count in sorted(
                totals.items(), key=lambda row: (row[0] in {"UNKNOWN", "MULTIPLE"}, -row[1], LABELS[row[0]])
            )
        ],
        "selected": LABELS.get(place),
        "count": totals[place],
        "page": page,
        "per_page": 20,
        "items": items,
    }
