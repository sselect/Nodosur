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

# Solo frases que declaran elegibilidad. El país del título o del mercado que
# atiende el cargo no demuestra dónde debe residir la persona.
_HIRING_GEO = re.compile(
    r"(?:^|[.!?;]\s+|\n\s*)(?:"
    r"(?:location|hiring (?:location|locations|region)|work location|candidate location|ubicacion de contratacion)\s*:\s*"
    r"|(?:candidates|applicants)\s+must\s+(?:be based|reside|live)\s+in\s+"
    r"|(?:open to|hiring)\s+(?:candidates|applicants)\s+(?:based\s+)?(?:in|from)\s+"
    r"|(?:solo|unicamente)\s+(?:candidatos|postulantes)\s+(?:en|de|desde)\s+"
    r"|(?:candidatos|postulantes)\s+(?:deben\s+)?(?:residir|vivir)\s+en\s+"
    r"|(?:fully remote|100% remote|100% remoto)\s+(?:from|desde)\s+"
    r")([^.!?;\n]{1,120})(?=[.!?;\n]|$)"
)


def _region_parts(value: str) -> set[str]:
    return {part.strip().removesuffix(" only").strip() for part in re.split(r"[,;/|•]", value) if part.strip()}


def eligible_from_chile(job: Job) -> bool:
    """No infiere elegibilidad de que el anuncio diga solo «Remoto»."""
    country = normalize(job.country)
    location = normalize(job.location)
    locations = _region_parts(location)
    if COUNTRY_RESTRICTION.search(location):
        return False

    in_chile = bool(country in CHILE_LOCATIONS or locations & CHILE_LOCATIONS)
    if not job.remote or normalize(job.modality) not in REMOTE_MODALITIES:
        return in_chile

    description = normalize(job.description)
    explicit_places = _HIRING_GEO.findall(description)
    if explicit_places:
        # Una restricción explícita del aviso no se amplía con la etiqueta del portal.
        return all(
            not COUNTRY_RESTRICTION.search(place) and bool(_region_parts(place) & ELIGIBLE_REMOTE_REGIONS)
            for place in explicit_places
        )
    if in_chile and not (location.endswith(" only") and not locations & ELIGIBLE_REMOTE_REGIONS):
        return True
    # Remote OK puede usar LATAM para un aviso cuya ubicación real es un país
    # distinto. Su etiqueta sola no basta: los casos sin respaldo quedan en el panel.
    return job.source != "remoteok" and bool(locations & ELIGIBLE_REMOTE_REGIONS)
