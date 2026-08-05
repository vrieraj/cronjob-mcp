import json
import os
from datetime import datetime

import httpx
from mcp.server.fastmcp import FastMCP

ENDPOINT = "https://api.cron-job.org"
JOB_STATUS = {
    0: "Desconocido",
    1: "OK",
    2: "Falló (error DNS)",
    3: "Falló (no conectó)",
    4: "Falló (error HTTP)",
    5: "Falló (timeout)",
    6: "Falló (demasiada respuesta)",
    7: "Falló (URL inválida)",
    8: "Falló (error interno)",
    9: "Falló (motivo desconocido)",
}

mcp = FastMCP("cronjob")


def _headers() -> dict:
    key = os.environ.get("CRONJOB_API_KEY", "").strip()
    if not key:
        raise RuntimeError("CRONJOB_API_KEY no está definida en el entorno")
    return {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }


def _request(method: str, path: str, payload: dict | None = None) -> dict:
    with httpx.Client(base_url=ENDPOINT, headers=_headers(), timeout=30) as client:
        resp = client.request(method, path, json=payload)
    if resp.status_code >= 400:
        detail = ""
        try:
            detail = json.dumps(resp.json(), ensure_ascii=False)
        except Exception:
            detail = resp.text[:300]
        msg = {
            400: "Solicitud inválida / datos de entrada inválidos",
            401: "API key no válida",
            403: "API key no permitida desde este origen",
            404: "Recurso no encontrado",
            409: "Conflicto: el recurso ya existe",
            429: "Cuota o límite de peticiones excedido",
            500: "Error interno del servidor",
        }.get(resp.status_code, "Error")
        raise RuntimeError(f"HTTP {resp.status_code}: {msg}. {detail}")
    return resp.json() if resp.text else {}


def _fmt_ts(ts: int) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_duration(ms: int) -> str:
    if not ms:
        return "-"
    return f"{ms} ms"


def _fmt_job(job: dict) -> str:
    sched = job.get("schedule") or {}
    minutes = sched.get("minutes")
    if minutes == [-1]:
        cron = "cada minuto"
    else:
        parts = [
            ("min", sched.get("minutes")),
            ("h", sched.get("hours")),
            ("día", sched.get("wdays")),
            ("mes", sched.get("months")),
        ]
        cron = ", ".join(f"{name}={vals}" for name, vals in parts if vals not in (None, [], [-1]))
        if not cron:
            cron = "-"
    return (
        f"  ID: {job.get('jobId')}\n"
        f"  Título: {job.get('title') or '(sin título)'}\n"
        f"  URL: {job.get('url')}\n"
        f"  Activo: {'sí' if job.get('enabled') else 'no'}\n"
        f"  Método: {job.get('requestMethod')} | Timeout: {job.get('requestTimeout')} s\n"
        f"  Último estado: {JOB_STATUS.get(job.get('lastStatus'), job.get('lastStatus'))} "
        f"({_fmt_duration(job.get('lastDuration'))})\n"
        f"  Última ejecución: {_fmt_ts(job.get('lastExecution'))}\n"
        f"  Próxima ejecución: {_fmt_ts(job.get('nextExecution'))}\n"
        f"  Caducidad SSL: {_fmt_ts(job.get('sslCertExpiry'))}\n"
        f"  Carpeta: {job.get('folderId')} | Guardar respuestas: "
        f"{'sí' if job.get('saveResponses') else 'no'}\n"
        f"  Horario: {cron} (tz {sched.get('timezone', 'UTC')})"
    )


@mcp.tool()
def cronjob_list_jobs() -> str:
    """Lista todos los cron jobs de la cuenta cron-job.org (título, estado, horario, próximas ejecuciones)."""
    data = _request("GET", "/jobs")
    jobs = data.get("jobs", [])
    if not jobs:
        return "No hay cron jobs en la cuenta."
    lines = [f"{len(jobs)} cron job(s):", ""]
    for job in jobs:
        lines.append(_fmt_job(job))
        lines.append("")
    if data.get("someFailed"):
        lines.append("Nota: algunos jobs no pudieron recuperarse (respuesta incompleta).")
    return "\n".join(lines)


@mcp.tool()
def cronjob_job_details(job_id: int) -> str:
    """Devuelve la configuración completa de un cron job: auth, notificaciones, headers/body, schedule."""
    data = _request("GET", f"/jobs/{job_id}")
    job = data.get("jobDetails", {})
    if not job:
        return f"No se encontró el job {job_id}."
    lines = [_fmt_job(job), ""]
    auth = job.get("auth") or {}
    lines.append(f"Auth HTTP: {'activada' if auth.get('enable') else 'no'} "
                 f"(usuario: {auth.get('user') or '-'})")
    notif = job.get("notification") or {}
    lines.append(
        "Notificaciones: "
        f"al fallar={notif.get('onFailure')} (n={notif.get('onFailureCount')}), "
        f"al recuperar={notif.get('onSuccess')}, "
        f"al desactivar={notif.get('onDisable')}, "
        f"caducidad SSL={notif.get('onSslCertExpiry')}"
    )
    ext = job.get("extendedData") or {}
    headers = ext.get("headers") or {}
    if headers:
        lines.append(f"Headers: {json.dumps(headers, ensure_ascii=False)}")
    if ext.get("body"):
        lines.append(f"Body: {ext['body'][:500]}")
    return "\n".join(lines)


@mcp.tool()
def cronjob_job_history(job_id: int, limit: int = 20) -> str:
    """Consulta el historial de ejecuciones de un cron job (logs). Devuelve estado, httpStatus, duración y predicciones."""
    if limit < 1 or limit > 200:
        raise ValueError("limit debe estar entre 1 y 200")
    data = _request("GET", f"/jobs/{job_id}/history")
    history = data.get("history", [])[:limit]
    if not history:
        return f"No hay ejecuciones registradas para el job {job_id}."
    lines = [f"Historial de ejecuciones del job {job_id} (últimas {len(history)}):", ""]
    for item in history:
        stats = item.get("stats") or {}
        lines.append(
            f"  [{_fmt_ts(item.get('date'))}] #{item.get('jobLogId')} "
            f"id={item.get('identifier')}\n"
            f"    Estado: {item.get('statusText') or JOB_STATUS.get(item.get('status'))} "
            f"(httpStatus={item.get('httpStatus')})\n"
            f"    Duración: {_fmt_duration(item.get('duration'))} "
            f"(DNS {stats.get('nameLookup')} µs, connect {stats.get('connect')} µs, total {stats.get('total')} µs)\n"
            f"    Jitter: {item.get('jitter')} ms"
        )
    predictions = data.get("predictions") or []
    if predictions:
        lines.append("")
        lines.append("Próximas ejecuciones previstas: " + ", ".join(_fmt_ts(p) for p in predictions))
    return "\n".join(lines)


@mcp.tool()
def cronjob_job_history_detail(job_id: int, identifier: str) -> str:
    """Detalle de una ejecución concreta: headers y body de la respuesta (requiere saveResponses activado)."""
    data = _request("GET", f"/jobs/{job_id}/history/{identifier}")
    item = data.get("jobHistoryDetails") or {}
    if not item:
        return f"No se encontró el historial {identifier} para el job {job_id}."
    lines = [
        f"Ejecución {identifier} del job {job_id}:",
        f"  Fecha: {_fmt_ts(item.get('date'))} (prevista {_fmt_ts(item.get('datePlanned'))})",
        f"  URL: {item.get('url')}",
        f"  Estado: {item.get('statusText') or JOB_STATUS.get(item.get('status'))} "
        f"(httpStatus={item.get('httpStatus')})",
        f"  Duración: {_fmt_duration(item.get('duration'))}",
        "",
    ]
    stats = item.get("stats") or {}
    lines.append(f"Tiempos: DNS {stats.get('nameLookup')} µs, connect {stats.get('connect')} µs, "
                 f"preTransfer {stats.get('preTransfer')} µs, total {stats.get('total')} µs")
    if item.get("headers"):
        lines.append("")
        lines.append("Headers de respuesta:")
        lines.append(str(item.get("headers"))[:2000])
    if item.get("body"):
        lines.append("")
        lines.append("Body de respuesta:")
        lines.append(str(item.get("body"))[:4000])
    return "\n".join(lines)


@mcp.tool()
def cronjob_list_folders() -> str:
    """Lista las carpetas de organización de la cuenta."""
    data = _request("GET", "/folders")
    folders = data.get("folders", [])
    if not folders:
        return "No hay carpetas (todos los jobs están en la raíz)."
    return "Carpetas:\n" + "\n".join(
        f"  {f['folderId']}: {f['title']}" for f in folders
    )


@mcp.tool()
def cronjob_create_job(
    url: str,
    title: str = "",
    enabled: bool = True,
    save_responses: bool = False,
    request_method: int = 0,
    request_timeout: int = -1,
    folder_id: int = 0,
    minutes: list[int] | None = None,
    hours: list[int] | None = None,
    wdays: list[int] | None = None,
    mdays: list[int] | None = None,
    months: list[int] | None = None,
    timezone: str = "UTC",
) -> str:
    """Crea un nuevo cron job. Solo 'url' es obligatorio. Los arrays de horario usan [-1] para 'todos'."""
    job = {
        "url": url,
        "title": title,
        "enabled": enabled,
        "saveResponses": save_responses,
        "requestMethod": request_method,
        "requestTimeout": request_timeout,
        "folderId": folder_id,
        "schedule": {
            "timezone": timezone,
            "expiresAt": 0,
            "minutes": minutes if minutes is not None else [-1],
            "hours": hours if hours is not None else [-1],
            "mdays": mdays if mdays is not None else [-1],
            "months": months if months is not None else [-1],
            "wdays": wdays if wdays is not None else [-1],
        },
    }
    data = _request("PUT", "/jobs", {"job": job})
    return f"Cron job creado con ID {data['jobId']} (URL: {url})."


@mcp.tool()
def cronjob_update_job(
    job_id: int,
    title: str | None = None,
    enabled: bool | None = None,
    save_responses: bool | None = None,
    url: str | None = None,
    request_method: int | None = None,
    request_timeout: int | None = None,
    folder_id: int | None = None,
) -> str:
    """Actualiza campos de un cron job existente (solo los indicados)."""
    job = {}
    for key, value in (
        ("title", title),
        ("enabled", enabled),
        ("saveResponses", save_responses),
        ("url", url),
        ("requestMethod", request_method),
        ("requestTimeout", request_timeout),
        ("folderId", folder_id),
    ):
        if value is not None:
            job[key] = value
    if not job:
        return "No se indicó ningún campo a actualizar."
    _request("PATCH", f"/jobs/{job_id}", {"job": job})
    return f"Cron job {job_id} actualizado: {', '.join(job)}."


@mcp.tool()
def cronjob_delete_job(job_id: int) -> str:
    """Elimina permanentemente un cron job. No se puede deshacer."""
    _request("DELETE", f"/jobs/{job_id}")
    return f"Cron job {job_id} eliminado."


@mcp.tool()
def cronjob_create_folder(title: str) -> str:
    """Crea una carpeta para organizar cron jobs (título único en la cuenta)."""
    data = _request("PUT", "/folders", {"folder": {"title": title}})
    return f"Carpeta creada con ID {data['folderId']} (título: {title})."


@mcp.tool()
def cronjob_rename_folder(folder_id: int, title: str) -> str:
    """Renombra una carpeta existente."""
    _request("PATCH", f"/folders/{folder_id}", {"folder": {"title": title}})
    return f"Carpeta {folder_id} renombrada a '{title}'."


@mcp.tool()
def cronjob_delete_folder(folder_id: int) -> str:
    """Elimina una carpeta; los jobs que contiene pasan a la carpeta raíz."""
    _request("DELETE", f"/folders/{folder_id}")
    return f"Carpeta {folder_id} eliminada (sus jobs se movieron a la raíz)."


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
