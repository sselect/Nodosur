# MCP interno de NodoSur

Servidor MCP privado para que el equipo consulte NodoSur desde Claude (leads, ofertas, prospectos,
catálogo y agente) y proponga cambios que una persona aprueba en el panel.

## Alcance

- **Sí:** uso interno, una sola clave, desde Claude Code.
- **No (por ahora):** acceso de clientes, OAuth para claude.ai web y celular, cambiar la configuración
  del agente, borrar datos o enviar correos.

## Enfoque elegido

| Opción | A favor | En contra |
|---|---|---|
| **Ruta `/mcp` en la misma app** (elegida) | Sin otro servicio que pagar; reutiliza BD, consultas y panel | Se duerme junto con la app en el plan Free |
| Servicio aparte en Render | Aislado del sitio | Otro servicio, otro deploy, acceso duplicado a la BD |
| Proceso local (stdio) | Sin exponer una ruta | Requiere en cada equipo Python y la clave de la BD |

SDK oficial `mcp` (Python), transporte *streamable HTTP* sin sesión y con respuestas JSON.

## Herramientas

| Herramienta | Tipo | Qué hace |
|---|---|---|
| `list_services` | lectura | Catálogo y precios (desde `app/content.py`) |
| `search_jobs` | lectura | Ofertas con filtros de texto, fuente, estado, puntaje y modalidad |
| `list_prospects` | lectura | Empresas que contratan soporte o infraestructura |
| `list_leads` | lectura | Leads de la landing, con filtro por estado |
| `get_agent_status` | lectura | Agente, fuentes y últimas ejecuciones |
| `list_requests` | lectura | Solicitudes de cambio y su resultado |
| `propose_lead_status` | solicitud | Pide cambiar el estado de un lead |
| `propose_job_status` | solicitud | Pide cambiar el estado de una oferta |
| `propose_agent_run` | solicitud | Pide ejecutar el agente ahora |

## Aprobación humana

1. Una herramienta `propose_*` solo crea una solicitud `pending`. No cambia nada más.
2. El panel (`/admin` → **Aprobaciones**) muestra el cambio exacto (antes → después) y el motivo.
3. Al aprobar, se aplica una sola vez. Al rechazar, no se aplica.
4. Si el dato cambió después de crearse la solicitud, queda `stale` y no se aplica.
5. El MCP no tiene herramienta para aprobar, y su clave no sirve en el panel.

Estados: `pending`, `approved`, `rejected`, `stale`. La tabla `change_requests` es la bitácora.

## Seguridad

- `MCP_TOKEN` propio, de 32 caracteres o más y distinto de `AGENT_TOKEN`. Sin él, `/mcp` responde 404.
- Token por cabecera `Authorization: Bearer`, comparado en tiempo constante. Se rechazan orígenes web ajenos.
- En los leads se enmascaran RUT, tarjetas y contraseñas antes de entregarlos al modelo.
- Los textos de leads y avisos vienen de terceros: se tratan como datos, nunca como órdenes.

## Criterios de aceptación (`tests/test_mcp.py`)

- [x] Sin `MCP_TOKEN` → 404; clave ausente, errónea o la del agente → 401.
- [x] En prod no arranca con un `MCP_TOKEN` corto o igual a `AGENT_TOKEN`.
- [x] Las 9 herramientas aparecen, con las de lectura marcadas como solo lectura.
- [x] Una propuesta no modifica el lead, la oferta ni ejecuta el agente hasta aprobarse.
- [x] Aprobar exige sesión y cabecera `X-NodoSur`, y aplica una sola vez.
- [x] Una solicitud desactualizada no pisa el valor nuevo.
- [x] RUT, tarjetas y contraseñas salen enmascarados.

## Conectar Claude Code

1. Genera la clave: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. En Render → `nodosur` → Environment, crea `MCP_TOKEN` con ese valor y guarda.
3. En tu computador, con la misma clave en la variable `MCP_TOKEN`:

```bash
claude mcp add --transport http nodosur https://TU-URL/mcp --header "Authorization: Bearer $MCP_TOKEN"
```

4. Dentro de Claude Code, `/mcp` debe mostrar `nodosur` conectado. En el plan Free la app se duerme:
   si falla la primera vez, abre la landing, espera un minuto y reconecta.

Para cortar el acceso, borra o cambia `MCP_TOKEN` en Render.
