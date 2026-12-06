"""Elegibilidad desde Chile, aplicada únicamente al informe Excel por correo."""

import re

from app.agent.sources.base import normalize
from app.models import Job

CHILE_LOCATIONS = {"chile", "cl", "chl", "santiago de chile", "region metropolitana de santiago"}
ELIGIBLE_REMOTE_REGIONS = CHILE_LOCATIONS | {
    "anywhere",
    "anywhere in the world",
    "worldwide",
    "global",
    "world",
    "todo el mundo",
    "cualquier parte del mundo",
    "latam",
    "latin america",
    "latin america and the caribbean",
    "latinoamerica",
    "america latina",
    "south america",
    "sudamerica",
    "america del sur",
}
REMOTE_MODALITIES = {
    "",
    "full remote",
    "fully remote",
    "remote",
    "remoto",
    "remoto (pais)",
    "100% remoto",
    "teletrabajo",
}
COUNTRY_RESTRICTION = re.compile(r"\b(?:except(?:o)?|excluding|excluy\w*|fuera de|not in|sin|no)\s+chile\b")


def _region_parts(value: str) -> set[str]:
    return {part.strip().removesuffix(" only").strip() for part in re.split(r"[,;/|•]", value) if part.strip()}


def eligible_from_chile(job: Job) -> bool:
    """No infiere elegibilidad de que el anuncio diga solo «Remoto»."""
    country = normalize(job.country)
    location = normalize(job.location)
    locations = _region_parts(location)
    if COUNTRY_RESTRICTION.search(location):
        return False

    if (country in CHILE_LOCATIONS or locations & CHILE_LOCATIONS) and not (
        job.remote and location.endswith(" only") and not locations & ELIGIBLE_REMOTE_REGIONS
    ):
        return True

    return (
        bool(job.remote) and normalize(job.modality) in REMOTE_MODALITIES and bool(locations & ELIGIBLE_REMOTE_REGIONS)
    )
