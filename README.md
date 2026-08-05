# Cron Job MCP

Servidor MCP para integrar [cron-job.org](https://cron-job.org) en opencode (o cualquier cliente MCP). Expone herramientas para consultar y gestionar cron jobs y carpetas a través de la [REST API](https://docs.cron-job.org/rest-api.html).

## Instalación

```bash
cd ~/Proyectos/cronjob-mcp
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Genera una API key en [console.cron-job.org](https://console.cron-job.org/) → Settings → API keys (opcional: restringirla a tu IP).

## Configuración en opencode

Añade al bloque `mcp` de `~/.config/opencode/opencode.jsonc`:

```jsonc
"cronjob": {
  "type": "local",
  "command": ["/home/vencejo/Proyectos/cronjob-mcp/.venv/bin/python3", "/home/vencejo/Proyectos/cronjob-mcp/mcp_server.py"],
  "enabled": true,
  "environment": { "CRONJOB_API_KEY": "{env:CRONJOB_API_KEY}" }
}
```

Y define `CRONJOB_API_KEY=...` en `~/.config/opencode/.env`. Reinicia opencode.

## Herramientas

Lectura:

- `cronjob_list_jobs` — lista todos los jobs con estado y horario.
- `cronjob_job_details(job_id)` — configuración completa (auth, notificaciones, headers/body).
- `cronjob_job_history(job_id, limit)` — logs de ejecuciones + predicciones.
- `cronjob_job_history_detail(job_id, identifier)` — headers y body de una ejecución.
- `cronjob_list_folders` — carpetas de la cuenta.

Escritura:

- `cronjob_create_job(url, ...)` — crea un job (solo `url` es obligatorio).
- `cronjob_update_job(job_id, ...)` — actualiza campos concretos.
- `cronjob_delete_job(job_id)` — borra un job.
- `cronjob_create_folder(title)` / `cronjob_rename_folder(folder_id, title)` / `cronjob_delete_folder(folder_id)`.

## Notas

- Los horarios se expresan como arrays: `[-1]` = "todos" (p. ej. `minutes=[-1]` = cada minuto).
- `cronjob_job_history_detail` solo devuelve headers/body si el job tiene `saveResponses` activado.
- Límite por defecto: **100 peticiones al día** (5000 para sustaining members). Cada llamada de lectura cuenta como 1; escrituras algo menos frecuentes (5/s en lecturas, 1/s en creaciones).
