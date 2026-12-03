# Cron Job MCP

Servidor MCP para integrar [cron-job.org](https://cron-job.org) en opencode (o cualquier cliente MCP). Expone herramientas para consultar y gestionar cron jobs y carpetas a través de la [REST API](https://docs.cron-job.org/rest-api.html).

Requiere **Python 3.10+**.

## Instalación

```bash
git clone https://github.com/vrieraj/cronjob-mcp.git
cd cronjob-mcp
python3 -m venv .venv
.venv/bin/pip install .            # o: .venv/bin/pip install -r requirements.txt
```

También se puede ejecutar sin clonar: `uvx --from git+https://github.com/vrieraj/cronjob-mcp cronjob-mcp`.

Genera una API key en [console.cron-job.org](https://console.cron-job.org/) → Settings → API keys (opcional: restringirla a tu IP).

## Configuración en opencode

Añade al bloque `mcp` de `~/.config/opencode/opencode.jsonc` (sustituye `<ruta>` por la ruta del repositorio):

```jsonc
"cronjob": {
  "type": "local",
  "command": ["<ruta>/cronjob-mcp/.venv/bin/cronjob-mcp"],
  "enabled": true,
  "environment": { "CRONJOB_API_KEY": "{env:CRONJOB_API_KEY}" }
}
```

(`["<ruta>/.venv/bin/python3", "<ruta>/mcp_server.py"]` sigue funcionando.)

Define `CRONJOB_API_KEY=...` en `~/.config/opencode/.env` y reinicia opencode.

## Configuración en Claude Code

```bash
claude mcp add --scope user cronjob \
  -e CRONJOB_API_KEY=<tu-api-key> \
  -- <ruta>/cronjob-mcp/.venv/bin/cronjob-mcp
```

## Varias cuentas

Cada API key es una "cuenta" con nombre:

| Variable                     | Cuenta      |
|------------------------------|-------------|
| `CRONJOB_API_KEY`            | `default`   |
| `CRONJOB_API_KEY_<NOMBRE>`   | `<nombre>` (en minúsculas) |
| `CRONJOB_ACCOUNT`            | cuenta usada por defecto (si no se indica, `default`) |

Todas las herramientas aceptan un parámetro opcional `account`, y `cronjob_list_accounts` lista los nombres configurados (nunca las claves).

Ejemplo con una segunda cuenta `trabajo` en Claude Code:

```bash
claude mcp add --scope user cronjob \
  -e CRONJOB_API_KEY=<clave-personal> \
  -e CRONJOB_API_KEY_TRABAJO=<clave-trabajo> \
  -- <ruta>/cronjob-mcp/.venv/bin/cronjob-mcp
```

**Elegir la cuenta por proyecto** sin tocar la configuración global: en el proyecto, crea `.claude/settings.local.json` (Claude Code no lo sube a git) con

```json
{ "env": { "CRONJOB_ACCOUNT": "trabajo" } }
```

Claude Code pasa ese entorno al servidor MCP, así que en ese proyecto todas las llamadas usan la cuenta `trabajo` sin indicar `account`. La clave también puede vivir solo en ese proyecto: `{ "env": { "CRONJOB_API_KEY_TRABAJO": "...", "CRONJOB_ACCOUNT": "trabajo" } }`.

En opencode funciona igual: añade las variables al bloque `environment` del servidor.

## Herramientas

Todas aceptan `account` (opcional) para elegir la cuenta.

Lectura (marcadas `readOnlyHint`):

- `cronjob_list_accounts` — cuentas configuradas y cuál es la de por defecto (sin llamar a la API).

- `cronjob_list_jobs` — lista todos los jobs con estado y horario.
- `cronjob_job_details(job_id)` — configuración completa (auth, notificaciones, headers/body).
- `cronjob_job_history(job_id, limit)` — logs de ejecuciones + predicciones.
- `cronjob_job_history_detail(job_id, identifier)` — headers y body de una ejecución.
- `cronjob_list_folders` — carpetas de la cuenta.

Escritura:

- `cronjob_create_job(url, minutes, hours, ...)` — crea un job. `minutes` y `hours` son obligatorios.
- `cronjob_update_job(job_id, ...)` — actualiza solo los campos indicados, incluido el horario, headers/body, auth y notificaciones.
- `cronjob_create_folder(title)` / `cronjob_rename_folder(folder_id, title)`.

Destructivas (marcadas `destructiveHint`, el cliente debería pedir confirmación):

- `cronjob_delete_job(job_id)`, `cronjob_delete_folder(folder_id)`.

## Notas

- **Horario**: listas de enteros, `[-1]` = "todos". Rangos: `minutes` 0-59, `hours` 0-23, `mdays` 1-31, `months` 1-12, `wdays` 0-6 (0 = domingo). Ejemplo: `minutes=[0], hours=[9], wdays=[1,2,3,4,5]` = laborables a las 9:00. Se muestra en formato cron: `0 9 * * 1-5`.
- **Método HTTP**: se indica por nombre (`"GET"`, `"POST"`, `"PUT"`, `"PATCH"`...); para POST/PUT/PATCH usa `headers` y `body`.
- **Actualizar horario, headers/body o notificaciones** hace un GET previo del job para combinar los cambios con la configuración actual (una petición extra).
- **Privacidad**: en las respuestas, los valores de headers con credenciales (`Authorization`, `*token*`, `*key*`, `Cookie`/`Set-Cookie`...) se sustituyen por `***` para no exponerlos al modelo.
- **Horas**: los jobs muestran fechas en su zona horaria; el historial, en UTC.
- `cronjob_job_history_detail` solo devuelve headers/body si el job tiene `saveResponses` activado.
- **Cuota de la API**: 100 peticiones al día por defecto (5000 para sustaining members), y además límites por segundo según el endpoint (p. ej. 5/s para lecturas y 1/s para crear jobs).

## Tests

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```
