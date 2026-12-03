"""Servidor MCP para la REST API de cron-job.org (https://docs.cron-job.org/rest-api.html)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone as dt_timezone, tzinfo
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

ENDPOINT = "https://api.cron-job.org"
TIMEOUT_S = 30

# Multicuenta: CRONJOB_API_KEY es la cuenta 'default'; CRONJOB_API_KEY_<NOMBRE> añade
# la cuenta '<nombre>'. CRONJOB_ACCOUNT elige la cuenta por defecto (p. ej. por proyecto).
DEFAULT_KEY_VAR = "CRONJOB_API_KEY"
ACCOUNT_KEY_PREFIX = "CRONJOB_API_KEY_"
ACCOUNT_VAR = "CRONJOB_ACCOUNT"
DEFAULT_ACCOUNT = "default"

JOB_STATUS = {
    0: "Sin ejecutar / desconocido",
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

REQUEST_METHODS = {
    "GET": 0,
    "POST": 1,
    "OPTIONS": 2,
    "HEAD": 3,
    "PUT": 4,
    "DELETE": 5,
    "TRACE": 6,
    "CONNECT": 7,
    "PATCH": 8,
}
METHOD_NAMES = {code: name for name, code in REQUEST_METHODS.items()}
Method = Literal["GET", "POST", "OPTIONS", "HEAD", "PUT", "DELETE", "TRACE", "CONNECT", "PATCH"]

HTTP_ERRORS = {
    400: "Solicitud inválida / datos de entrada inválidos",
    401: "API key no válida",
    403: "API key no permitida desde este origen",
    404: "Recurso no encontrado",
    409: "Conflicto: el recurso ya existe",
    429: "Cuota o límite de peticiones excedido",
    500: "Error interno del servidor",
}

# Orden de los campos del horario, igual que en una expresión cron clásica.
SCHEDULE_FIELDS = ("minutes", "hours", "mdays", "months", "wdays")
SCHEDULE_RANGES = {
    "minutes": (0, 59),
    "hours": (0, 23),
    "mdays": (1, 31),
    "months": (1, 12),
    "wdays": (0, 6),
}

SENSITIVE_HEADER_HINTS = ("auth", "token", "key", "secret", "cookie", "password", "signature", "session")
REDACTED = "***"

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)

mcp = FastMCP("cronjob")


class CronJobError(RuntimeError):
    """Error devuelto por la API de cron-job.org o por una respuesta inesperada."""


# --------------------------------------------------------------------------- API


def _accounts() -> dict[str, str]:
    """Cuentas configuradas: CRONJOB_API_KEY -> 'default', CRONJOB_API_KEY_<NOMBRE> -> '<nombre>'."""
    accounts: dict[str, str] = {}
    default_key = os.environ.get(DEFAULT_KEY_VAR, "").strip()
    if default_key:
        accounts[DEFAULT_ACCOUNT] = default_key
    for var, value in os.environ.items():
        if var.startswith(ACCOUNT_KEY_PREFIX) and value.strip():
            accounts[var[len(ACCOUNT_KEY_PREFIX):].lower()] = value.strip()
    return accounts


def _selected_account(account: str | None) -> str:
    return (account or os.environ.get(ACCOUNT_VAR, "") or DEFAULT_ACCOUNT).strip().lower()


def _headers(account: str | None = None) -> dict[str, str]:
    accounts = _accounts()
    name = _selected_account(account)
    if not accounts:
        raise CronJobError(
            f"No hay ninguna API key configurada: define {DEFAULT_KEY_VAR} o {ACCOUNT_KEY_PREFIX}<NOMBRE>"
        )
    if name not in accounts:
        raise CronJobError(f"Cuenta '{name}' no configurada. Disponibles: {', '.join(sorted(accounts))}")
    return {"Authorization": f"Bearer {accounts[name]}", "Content-Type": "application/json"}


def _request(method: str, path: str, payload: dict | None = None, account: str | None = None) -> dict:
    with httpx.Client(base_url=ENDPOINT, headers=_headers(account), timeout=TIMEOUT_S) as client:
        resp = client.request(method, path, json=payload)
    if resp.is_error:
        try:
            detail = json.dumps(resp.json(), ensure_ascii=False)
        except ValueError:
            detail = resp.text[:300]
        msg = HTTP_ERRORS.get(resp.status_code, "Error")
        raise CronJobError(f"HTTP {resp.status_code}: {msg}. {detail}".rstrip(". "))
    if not resp.content:
        return {}
    return resp.json()


def _require(data: dict, key: str) -> Any:
    if key not in data:
        raise CronJobError(f"Respuesta inesperada de la API: falta el campo '{key}'")
    return data[key]


# ------------------------------------------------------------------ formateo


def _zone(name: str | None) -> tzinfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return dt_timezone.utc


def _fmt_ts(ts: int | None, tz: tzinfo = dt_timezone.utc) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d %H:%M:%S %Z")


def _fmt_duration(ms: int | None) -> str:
    return "-" if ms is None else f"{ms} ms"


def _fmt_method(code: int | None) -> str:
    return METHOD_NAMES.get(code, str(code))


def _fmt_status(status: int | None, status_text: str | None = None) -> str:
    return status_text or JOB_STATUS.get(status, str(status))


def _fmt_cron_field(values: list[int] | None) -> str:
    """[-1] -> '*', [1,2,3,5] -> '1-3,5'."""
    if not values or -1 in values:
        return "*"
    nums = sorted(set(values))
    chunks: list[str] = []
    start = prev = nums[0]
    for n in nums[1:] + [None]:
        if n is not None and n == prev + 1:
            prev = n
            continue
        chunks.append(str(start) if start == prev else f"{start}-{prev}")
        if n is not None:
            start = prev = n
    return ",".join(chunks)


def _fmt_schedule(sched: dict) -> str:
    expr = " ".join(_fmt_cron_field(sched.get(field)) for field in SCHEDULE_FIELDS)
    out = f"{expr} (min hora día-mes mes día-semana; tz {sched.get('timezone') or 'UTC'})"
    if sched.get("expiresAt"):
        out += f", caduca {sched['expiresAt']}"
    return out


def _is_sensitive(header_name: str) -> bool:
    name = header_name.lower()
    return any(hint in name for hint in SENSITIVE_HEADER_HINTS)


def _redact_headers(headers: Any) -> Any:
    """Oculta valores de headers con credenciales (dict o texto 'Nombre: valor' por línea)."""
    if isinstance(headers, dict):
        return {k: (REDACTED if _is_sensitive(k) else v) for k, v in headers.items()}
    if isinstance(headers, str):
        lines = []
        for line in headers.splitlines():
            name, sep, _ = line.partition(":")
            lines.append(f"{name}{sep} {REDACTED}" if sep and _is_sensitive(name) else line)
        return "\n".join(lines)
    return headers


def _fmt_job(job: dict) -> str:
    sched = job.get("schedule") or {}
    tz = _zone(sched.get("timezone"))
    return "\n".join(
        [
            f"  ID: {job.get('jobId')}",
            f"  Título: {job.get('title') or '(sin título)'}",
            f"  URL: {job.get('url')}",
            f"  Activo: {'sí' if job.get('enabled') else 'no'}",
            f"  Método: {_fmt_method(job.get('requestMethod'))} | Timeout: {job.get('requestTimeout')} s",
            f"  Último estado: {_fmt_status(job.get('lastStatus'))} ({_fmt_duration(job.get('lastDuration'))})",
            f"  Última ejecución: {_fmt_ts(job.get('lastExecution'), tz)}",
            f"  Próxima ejecución: {_fmt_ts(job.get('nextExecution'), tz)}",
            f"  Caducidad SSL: {_fmt_ts(job.get('sslCertExpiry'), tz)}",
            f"  Carpeta: {job.get('folderId')} | Guardar respuestas: {'sí' if job.get('saveResponses') else 'no'}",
            f"  Horario: {_fmt_schedule(sched)}",
        ]
    )


# ------------------------------------------------------ construcción de payloads


def _validate_schedule_field(field: str, values: list[int]) -> list[int]:
    if not values:
        raise ValueError(f"{field} no puede estar vacío; usa [-1] para 'todos'")
    if -1 in values:
        if len(values) > 1:
            raise ValueError(f"{field}: [-1] ('todos') no se combina con otros valores")
        return [-1]
    lo, hi = SCHEDULE_RANGES[field]
    bad = [v for v in values if not lo <= v <= hi]
    if bad:
        raise ValueError(f"{field}: valores fuera de rango {lo}-{hi}: {bad}")
    return sorted(set(values))


def _schedule_changes(**fields: Any) -> dict:
    changes: dict[str, Any] = {}
    for field in SCHEDULE_FIELDS:
        if fields.get(field) is not None:
            changes[field] = _validate_schedule_field(field, fields[field])
    if fields.get("timezone") is not None:
        changes["timezone"] = fields["timezone"]
    if fields.get("expires_at") is not None:
        changes["expiresAt"] = fields["expires_at"]
    return changes


def _job_fields(
    *,
    url: str | None = None,
    title: str | None = None,
    enabled: bool | None = None,
    save_responses: bool | None = None,
    request_method: str | None = None,
    request_timeout: int | None = None,
    folder_id: int | None = None,
) -> dict:
    fields = {
        "url": url,
        "title": title,
        "enabled": enabled,
        "saveResponses": save_responses,
        "requestMethod": REQUEST_METHODS[request_method.upper()] if request_method else None,
        "requestTimeout": request_timeout,
        "folderId": folder_id,
    }
    return {k: v for k, v in fields.items() if v is not None}


def _auth_fields(enabled: bool | None, user: str | None, password: str | None) -> dict:
    auth: dict[str, Any] = {}
    if user is not None:
        auth["user"] = user
    if password is not None:
        auth["password"] = password
    if enabled is not None:
        auth["enable"] = enabled
    elif auth:
        auth["enable"] = True
    return auth


def _notification_fields(on_failure: bool | None, on_success: bool | None, on_disable: bool | None) -> dict:
    fields = {"onFailure": on_failure, "onSuccess": on_success, "onDisable": on_disable}
    return {k: v for k, v in fields.items() if v is not None}


def _extended_fields(headers: dict[str, str] | None, body: str | None) -> dict:
    fields: dict[str, Any] = {}
    if headers is not None:
        fields["headers"] = headers
    if body is not None:
        fields["body"] = body
    return fields


# --------------------------------------------------------------- herramientas


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
def cronjob_list_accounts() -> str:
    """Lista las cuentas de cron-job.org configuradas (solo nombres, nunca las claves) y cuál se usa por defecto.

    Pasa el nombre como 'account' en las demás herramientas para usar otra cuenta.
    """
    accounts = _accounts()
    if not accounts:
        return f"No hay cuentas configuradas: define {DEFAULT_KEY_VAR} o {ACCOUNT_KEY_PREFIX}<NOMBRE>."
    selected = _selected_account(None)
    lines = ["Cuentas configuradas:"]
    lines += [f"  {name}{' (por defecto)' if name == selected else ''}" for name in sorted(accounts)]
    if selected not in accounts:
        lines.append(f"Aviso: {ACCOUNT_VAR}='{selected}' no corresponde a ninguna cuenta configurada.")
    return "\n".join(lines)


@mcp.tool(annotations=READ_ONLY)
def cronjob_list_jobs(account: str | None = None) -> str:
    """Lista todos los cron jobs de la cuenta cron-job.org (título, estado, horario, próximas ejecuciones).

    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    data = _request("GET", "/jobs", account=account)
    jobs = data.get("jobs", [])
    if not jobs:
        return "No hay cron jobs en la cuenta."
    lines = [f"{len(jobs)} cron job(s):", ""]
    for job in jobs:
        lines += [_fmt_job(job), ""]
    if data.get("someFailed"):
        lines.append("Nota: algunos jobs no pudieron recuperarse (respuesta incompleta).")
    return "\n".join(lines).rstrip()


@mcp.tool(annotations=READ_ONLY)
def cronjob_job_details(job_id: int, account: str | None = None) -> str:
    """Configuración completa de un cron job: auth, notificaciones, headers/body y horario.

    Los valores de headers con credenciales (Authorization, tokens, cookies...) se ocultan.
    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    job = _request("GET", f"/jobs/{job_id}", account=account).get("jobDetails") or {}
    if not job:
        return f"No se encontró el job {job_id}."
    auth = job.get("auth") or {}
    notif = job.get("notification") or {}
    ext = job.get("extendedData") or {}
    lines = [
        _fmt_job(job),
        "",
        f"Auth HTTP: {'activada' if auth.get('enable') else 'no'} (usuario: {auth.get('user') or '-'})",
        "Notificaciones: "
        f"al fallar={notif.get('onFailure')}, al recuperar={notif.get('onSuccess')}, "
        f"al desactivar={notif.get('onDisable')}",
    ]
    if ext.get("headers"):
        lines.append(f"Headers: {json.dumps(_redact_headers(ext['headers']), ensure_ascii=False)}")
    if ext.get("body"):
        lines.append(f"Body: {ext['body'][:500]}")
    return "\n".join(lines)


@mcp.tool(annotations=READ_ONLY)
def cronjob_job_history(job_id: int, limit: int = 20, account: str | None = None) -> str:
    """Historial de ejecuciones de un cron job: estado, httpStatus, duración, tiempos y próximas ejecuciones.

    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    if not 1 <= limit <= 200:
        raise ValueError("limit debe estar entre 1 y 200")
    data = _request("GET", f"/jobs/{job_id}/history", account=account)
    history = data.get("history", [])[:limit]
    predictions = data.get("predictions") or []
    if not history and not predictions:
        return f"No hay ejecuciones registradas para el job {job_id}."
    lines = [f"Historial de ejecuciones del job {job_id} (últimas {len(history)}, horas en UTC):", ""]
    for item in history:
        stats = item.get("stats") or {}
        lines.append(
            f"  [{_fmt_ts(item.get('date'))}] #{item.get('jobLogId')} id={item.get('identifier')}\n"
            f"    Estado: {_fmt_status(item.get('status'), item.get('statusText'))} "
            f"(httpStatus={item.get('httpStatus')})\n"
            f"    Duración: {_fmt_duration(item.get('duration'))} "
            f"(DNS {stats.get('nameLookup')} µs, connect {stats.get('connect')} µs, total {stats.get('total')} µs)\n"
            f"    Jitter: {item.get('jitter')} ms"
        )
    if predictions:
        lines += ["", "Próximas ejecuciones previstas: " + ", ".join(_fmt_ts(p) for p in predictions)]
    return "\n".join(lines)


@mcp.tool(annotations=READ_ONLY)
def cronjob_job_history_detail(job_id: int, identifier: str, account: str | None = None) -> str:
    """Detalle de una ejecución concreta: headers y body de la respuesta (requiere saveResponses activado).

    Los headers con credenciales (Set-Cookie, tokens...) se ocultan.
    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    item = _request("GET", f"/jobs/{job_id}/history/{identifier}", account=account).get("jobHistoryDetails") or {}
    if not item:
        return f"No se encontró el historial {identifier} para el job {job_id}."
    stats = item.get("stats") or {}
    lines = [
        f"Ejecución {identifier} del job {job_id} (horas en UTC):",
        f"  Fecha: {_fmt_ts(item.get('date'))} (prevista {_fmt_ts(item.get('datePlanned'))})",
        f"  URL: {item.get('url')}",
        f"  Estado: {_fmt_status(item.get('status'), item.get('statusText'))} (httpStatus={item.get('httpStatus')})",
        f"  Duración: {_fmt_duration(item.get('duration'))}",
        "",
        f"Tiempos: DNS {stats.get('nameLookup')} µs, connect {stats.get('connect')} µs, "
        f"preTransfer {stats.get('preTransfer')} µs, total {stats.get('total')} µs",
    ]
    if item.get("headers"):
        headers = _redact_headers(item["headers"])
        text = headers if isinstance(headers, str) else json.dumps(headers, ensure_ascii=False)
        lines += ["", "Headers de respuesta:", text[:2000]]
    if item.get("body"):
        lines += ["", "Body de respuesta:", str(item["body"])[:4000]]
    return "\n".join(lines)


@mcp.tool(annotations=READ_ONLY)
def cronjob_list_folders(account: str | None = None) -> str:
    """Lista las carpetas de organización de la cuenta.

    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    folders = _request("GET", "/folders", account=account).get("folders", [])
    if not folders:
        return "No hay carpetas (todos los jobs están en la raíz)."
    return "Carpetas:\n" + "\n".join(f"  {f.get('folderId')}: {f.get('title')}" for f in folders)


@mcp.tool(annotations=WRITE)
def cronjob_create_job(
    url: str,
    minutes: list[int],
    hours: list[int],
    mdays: list[int] | None = None,
    months: list[int] | None = None,
    wdays: list[int] | None = None,
    timezone: str = "UTC",
    expires_at: int = 0,
    title: str = "",
    enabled: bool = True,
    save_responses: bool = False,
    request_method: Method = "GET",
    request_timeout: int = -1,
    folder_id: int = 0,
    headers: dict[str, str] | None = None,
    body: str | None = None,
    auth_user: str | None = None,
    auth_password: str | None = None,
    notify_on_failure: bool | None = None,
    notify_on_success: bool | None = None,
    notify_on_disable: bool | None = None,
    account: str | None = None,
) -> str:
    """Crea un nuevo cron job.

    Horario: listas de enteros; [-1] = 'todos'. minutes 0-59, hours 0-23, mdays 1-31,
    months 1-12, wdays 0-6 (0 = domingo). minutes y hours son obligatorios para evitar
    crear por error un job que se ejecute cada minuto (ej.: minutes=[0], hours=[9]
    = todos los días a las 9:00). mdays/months/wdays por defecto [-1].
    expires_at: formato YYYYMMDDhhmmss (0 = no caduca).
    request_timeout: segundos (-1 = valor por defecto de la cuenta).
    headers/body: cabeceras y cuerpo de la petición (útil para POST/PUT/PATCH).
    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    schedule = {"timezone": timezone, "expiresAt": expires_at}
    for field, values in (
        ("minutes", minutes),
        ("hours", hours),
        ("mdays", mdays),
        ("months", months),
        ("wdays", wdays),
    ):
        schedule[field] = _validate_schedule_field(field, values if values is not None else [-1])

    job: dict[str, Any] = {
        **_job_fields(
            url=url,
            title=title,
            enabled=enabled,
            save_responses=save_responses,
            request_method=request_method,
            request_timeout=request_timeout,
            folder_id=folder_id,
        ),
        "schedule": schedule,
    }
    if auth := _auth_fields(None, auth_user, auth_password):
        job["auth"] = auth
    if notification := _notification_fields(notify_on_failure, notify_on_success, notify_on_disable):
        job["notification"] = notification
    if extended := _extended_fields(headers, body):
        job["extendedData"] = extended

    job_id = _require(_request("PUT", "/jobs", {"job": job}, account=account), "jobId")
    return f"Cron job creado con ID {job_id} (URL: {url}, horario: {_fmt_schedule(schedule)})."


@mcp.tool(annotations=WRITE)
def cronjob_update_job(
    job_id: int,
    url: str | None = None,
    title: str | None = None,
    enabled: bool | None = None,
    save_responses: bool | None = None,
    request_method: Method | None = None,
    request_timeout: int | None = None,
    folder_id: int | None = None,
    minutes: list[int] | None = None,
    hours: list[int] | None = None,
    mdays: list[int] | None = None,
    months: list[int] | None = None,
    wdays: list[int] | None = None,
    timezone: str | None = None,
    expires_at: int | None = None,
    headers: dict[str, str] | None = None,
    body: str | None = None,
    auth_enabled: bool | None = None,
    auth_user: str | None = None,
    auth_password: str | None = None,
    notify_on_failure: bool | None = None,
    notify_on_success: bool | None = None,
    notify_on_disable: bool | None = None,
    account: str | None = None,
) -> str:
    """Actualiza un cron job existente. Solo se modifican los campos indicados.

    Los campos de horario, headers/body y notificaciones se combinan con la configuración
    actual del job (se consulta antes; cuenta como una petición más a la API), así que
    basta con pasar lo que cambia. Mismos formatos que cronjob_create_job.
    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    job = _job_fields(
        url=url,
        title=title,
        enabled=enabled,
        save_responses=save_responses,
        request_method=request_method,
        request_timeout=request_timeout,
        folder_id=folder_id,
    )
    schedule = _schedule_changes(
        minutes=minutes, hours=hours, mdays=mdays, months=months, wdays=wdays,
        timezone=timezone, expires_at=expires_at,
    )
    notification = _notification_fields(notify_on_failure, notify_on_success, notify_on_disable)
    extended = _extended_fields(headers, body)
    auth = _auth_fields(auth_enabled, auth_user, auth_password)

    if schedule or notification or extended:
        current = _request("GET", f"/jobs/{job_id}", account=account).get("jobDetails") or {}
        if not current:
            return f"No se encontró el job {job_id}."
        for key, changes in (("schedule", schedule), ("notification", notification), ("extendedData", extended)):
            if changes:
                job[key] = {**(current.get(key) or {}), **changes}
    if auth:
        job["auth"] = auth

    if not job:
        return "No se indicó ningún campo a actualizar."
    _request("PATCH", f"/jobs/{job_id}", {"job": job}, account=account)
    return f"Cron job {job_id} actualizado: {', '.join(job)}."


@mcp.tool(annotations=DESTRUCTIVE)
def cronjob_delete_job(job_id: int, account: str | None = None) -> str:
    """Elimina permanentemente un cron job. No se puede deshacer.

    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    _request("DELETE", f"/jobs/{job_id}", account=account)
    return f"Cron job {job_id} eliminado."


@mcp.tool(annotations=WRITE)
def cronjob_create_folder(title: str, account: str | None = None) -> str:
    """Crea una carpeta para organizar cron jobs (título único en la cuenta).

    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    folder_id = _require(_request("PUT", "/folders", {"folder": {"title": title}}, account=account), "folderId")
    return f"Carpeta creada con ID {folder_id} (título: {title})."


@mcp.tool(annotations=WRITE)
def cronjob_rename_folder(folder_id: int, title: str, account: str | None = None) -> str:
    """Renombra una carpeta existente.

    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    _request("PATCH", f"/folders/{folder_id}", {"folder": {"title": title}}, account=account)
    return f"Carpeta {folder_id} renombrada a '{title}'."


@mcp.tool(annotations=DESTRUCTIVE)
def cronjob_delete_folder(folder_id: int, account: str | None = None) -> str:
    """Elimina una carpeta; los jobs que contiene pasan a la carpeta raíz.

    account: cuenta de cron-job.org (ver cronjob_list_accounts); por defecto CRONJOB_ACCOUNT o "default".
    """
    _request("DELETE", f"/folders/{folder_id}", account=account)
    return f"Carpeta {folder_id} eliminada (sus jobs se movieron a la raíz)."


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
