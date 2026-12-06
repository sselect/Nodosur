"""Prueba la casilla dedicada sin guardar avisos, enviar correos ni abrir enlaces."""

import asyncio
from collections import Counter

import httpx

from app.agent.gmail_alert_mailbox import AlertMailboxError
from app.agent.sources.official_email import OfficialEmailSource


async def check() -> None:
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
        try:
            jobs = await OfficialEmailSource().fetch(client, [])
        except AlertMailboxError as exc:
            raise SystemExit(str(exc)) from None
    print(f"Lectura correcta. Ofertas elegibles: {len(jobs)}.")
    for source, count in sorted(Counter(job.source for job in jobs).items()):
        print(f"{source}: {count}")
    if not jobs:
        print("No se validó ningún aviso apto. Prueba con una alerta reciente de cada portal.")


if __name__ == "__main__":
    asyncio.run(check())
