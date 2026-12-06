# NodoSur

**Tecnología que no se cae. IA que sí trabaja.** Sitio y plataforma de NodoSur, empresa chilena de
soporte TI N2/N3, infraestructura cloud, web, ERP para pymes e IA aplicada.

| Pieza | Ruta | Qué hace |
|---|---|---|
| Landing | `/` | Servicios y precios, escenas con scroll, catálogo Excel, chatbot "Nodo", formulario de leads |
| Catálogo | `/descargas/catalogo-servicios-nodosur.xlsx` | 25 servicios en 6 áreas, IVA calculado y cotizador |
| Panel admin | `/admin` | Motor de búsqueda de empleo TI: dashboard en vivo, ofertas, configuración del agente y leads |
| Agente 24/7 | `POST /api/agent/run` | Busca en 6 portales con API pública, puntúa, deduplica, guarda y avisa por correo |

## Arquitectura

```
GitHub Actions (cada 30 min) ──POST /api/agent/run──▶ ┌──────────────── Render ────────────────┐
                                                      │ FastAPI (web service)                  │
Visitantes ──▶ Landing / chatbot / contacto ─────────▶│  ├─ agente: fuentes → puntaje → BD     │──▶ Postgres
Ely ──▶ /admin (sesión) ◀── SSE en vivo ──────────────│  ├─ panel admin + API + SSE            │
                                                      │  └─ correo SMTP (alertas y leads)      │──▶ Gmail
                                                      └────────────────────────────────────────┘
Fuentes (APIs públicas): Get on Board · Remotive · Remote OK · Arbeitnow · Himalayas · Jobicy
```

## Desarrollo local

```bash
pip install -r requirements-dev.txt
cp .env.example .env                 # en dev puedes dejar los valores por defecto
uvicorn app.main:app --reload        # http://localhost:8000  ·  admin: admin@nodosur.cl / admin
pytest                               # 50 tests, cobertura ≥ 80 %
docker compose up --build            # app + Postgres, con el planificador interno activo
```

## Despliegue

- `main` → Render despliega automáticamente (`render.yaml`). CI: lint, tests en SQLite y Postgres, build Docker y smoke test.
- Secrets del repo para el agente 24/7: `NODOSUR_URL` y `AGENT_TOKEN` (el mismo valor que en Render).
- Operación, variables y runbook: [`docs/operacion.md`](docs/operacion.md).

## Equipo

Trabajan juntos Claude (arquitectura, DevOps, QA) y Codex (desarrollo), con reglas compartidas en
[`AGENTS.md`](AGENTS.md) y el flujo en [`docs/equipo-ia.md`](docs/equipo-ia.md). Specs de los agentes IA
que vendemos: [`docs/agentes/`](docs/agentes/). Diseño: [`DESIGN.md`](DESIGN.md).


## Informe Excel de ofertas

En el panel de administración, **Ofertas → Descargar Excel** exporta hasta 5.000 ofertas guardadas
(las más recientes). La hoja **Dashboard** muestra totales, fuentes y ofertas remotas; **Ofertas**
incluye filtros y el enlace original de cada aviso. La descarga no requiere configurar correo.

Para recibir el mismo formato por correo sin usar el puerto SMTP bloqueado en Render Free:

1. Configura en Resend un remitente de un dominio verificado y crea una API key con permiso de envío.
2. En **Render → nodosur → Environment**, configura `RESEND_FROM` con el remitente, `RESEND_API_KEY`
   con la clave y `JOBS_REPORT_TO` con la casilla autorizada. No pegues la clave en GitHub, el chat ni
   capturas. Deja `JOBS_REPORT_TO` vacío hasta que el destinatario apruebe la activación.
3. Guarda y despliega. Comprueba la recepción del primer adjunto en la bandeja, no solo la respuesta
   de GitHub. `notified` cuenta las ofertas del lote aceptado por el proveedor, no confirma la
   entrega final del correo.

El primer lote incorpora las ofertas históricas que siguen guardadas. Se envía un lote de hasta
1.000 ofertas por ejecución, ordenado desde la más antigua pendiente; no se envían lotes vacíos.
Si el proveedor falla, el lote queda en la base para reintento con el mismo adjunto y la misma clave
de idempotencia. Si cambian destinatario o remitente, los lotes pendientes se detienen y no se
redirigen automáticamente. La clave de idempotencia depende de la ventana del proveedor.
Al activar el modo Excel por correo deja de enviarse el resumen de ofertas antiguo por SMTP,
pero el correo del formulario de contacto no cambia.

### Fuentes adicionales de trabajo remoto

**We Work Remotely** se puede habilitar en el panel de administración, en la configuración de
fuentes. La fuente se añade como opción, no altera las seis fuentes que ya estén seleccionadas.
Usa su [RSS oficial](https://weworkremotely.com/remote-job-rss-feed) y conserva el enlace al aviso
original. Solo importa vacantes remotas con elegibilidad declarada para Chile, toda América Latina,
Sudamérica o todo el mundo. Omite anuncios restringidos a países o regiones que no incluyen
Chile, incluso si son remotos; las condiciones definitivas se comprueban en el aviso original.
La ubicación del empleador no se confunde con la región desde la que se puede postular.
Las modalidades y los filtros de las fuentes existentes quedan intactos.

El filtro del correo Excel es independiente de las búsquedas y de la descarga del panel:
se incluyen avisos de Chile de cualquier modalidad y vacantes extranjeras solo si son remotas
y la elegibilidad declarada incluye Chile (directamente, por región o mundial). Si no hay datos
suficientes para confirmarlo, el aviso no se envía por correo y sigue en el panel. Los datos
guardados y la estructura del Excel no se modifican.

### Alertas oficiales por correo (opcional)

`official_email` no está en las fuentes activas por defecto. Consume solo notificaciones
de empleo de LinkedIn, Computrabajo Chile e Indeed que lleguen a una **casilla Gmail
dedicada** a esas alertas. No conectes tu casilla personal; OAuth de Gmail es de solo lectura,
pero su alcance incluye la casilla completa. Configura las alertas en cada portal (con
envío por correo a la cuenta dedicada), habilita la API de Gmail en un proyecto de Google
Cloud, y autoriza esa cuenta con el alcance `https://www.googleapis.com/auth/gmail.readonly`
y acceso offline. En Render → Environment configura:

- `JOB_ALERTS_GMAIL_EMAIL`: dirección de la casilla dedicada.
- `JOB_ALERTS_GMAIL_CLIENT_ID`: ID de cliente OAuth de Google.
- `JOB_ALERTS_GMAIL_CLIENT_SECRET`: secreto de cliente OAuth.
- `JOB_ALERTS_GMAIL_REFRESH_TOKEN`: token de actualización de esa cuenta.

Guarda las credenciales solo en Render. No uses contraseñas ni reenvíos desde el
correo personal. Ejecuta `python -m scripts.check_job_alerts` en un entorno de
pruebas que tenga esas variables. Solo muestra conteos, sin generar correos ni
guardar avisos. Activa **Alertas oficiales (correo)** en el panel una vez
validada una prueba real con esa casilla. La fuente verifica el remitente y el
resultado DMARC de Gmail, no visita enlaces del correo y omite ofertas sin enlace
directo seguro o sin ubicación/modalidad suficiente. Algunas alertas de Indeed
solo traen un enlace opaco de seguimiento: estas no entran al informe.
