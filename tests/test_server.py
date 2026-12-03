import pytest

import mcp_server as srv


class FakeAPI:
    """Sustituye a _request y registra las llamadas."""

    def __init__(self, responses=None):
        self.calls = []
        self.responses = responses or {}

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        return self.responses.get((method, path), {})


@pytest.fixture
def api(monkeypatch):
    fake = FakeAPI()
    monkeypatch.setattr(srv, "_request", fake)
    return fake


# ------------------------------------------------------------------ formateo


@pytest.mark.parametrize(
    "values, expected",
    [
        (None, "*"),
        ([], "*"),
        ([-1], "*"),
        ([0], "0"),
        ([1, 2, 3, 5], "1-3,5"),
        ([5, 1, 3, 2], "1-3,5"),
        ([0, 15, 30, 45], "0,15,30,45"),
    ],
)
def test_fmt_cron_field(values, expected):
    assert srv._fmt_cron_field(values) == expected


def test_fmt_schedule_shows_all_fields():
    sched = {"minutes": [0], "hours": [0], "mdays": [1], "months": [-1], "wdays": [-1], "timezone": "Europe/Madrid"}
    assert srv._fmt_schedule(sched).startswith("0 0 1 * * ")
    assert "Europe/Madrid" in srv._fmt_schedule(sched)


def test_fmt_schedule_every_minute_restricted_by_hour():
    sched = {"minutes": [-1], "hours": [9], "mdays": [-1], "months": [-1], "wdays": [1, 2, 3, 4, 5]}
    assert srv._fmt_schedule(sched).startswith("* 9 * * 1-5 ")


def test_fmt_ts_uses_given_timezone():
    assert srv._fmt_ts(0) == "-"
    assert srv._fmt_ts(1700000000) == "2023-11-14 22:13:20 UTC"
    assert srv._fmt_ts(1700000000, srv._zone("Europe/Madrid")) == "2023-11-14 23:13:20 CET"
    assert srv._zone("No/Existe") is srv.dt_timezone.utc


def test_fmt_duration_zero_is_value():
    assert srv._fmt_duration(0) == "0 ms"
    assert srv._fmt_duration(None) == "-"


def test_fmt_method():
    assert srv._fmt_method(1) == "POST"
    assert srv._fmt_method(99) == "99"


def test_redact_headers_dict_and_text():
    redacted = srv._redact_headers({"Authorization": "Bearer x", "X-Api-Key": "k", "Accept": "json"})
    assert redacted == {"Authorization": "***", "X-Api-Key": "***", "Accept": "json"}
    text = "Content-Type: text/html\nSet-Cookie: sid=abc\nHTTP/1.1 200 OK"
    assert srv._redact_headers(text) == "Content-Type: text/html\nSet-Cookie: ***\nHTTP/1.1 200 OK"


# ---------------------------------------------------------------- validación


def test_validate_schedule_field():
    assert srv._validate_schedule_field("minutes", [30, 0, 30]) == [0, 30]
    with pytest.raises(ValueError):
        srv._validate_schedule_field("minutes", [60])
    with pytest.raises(ValueError):
        srv._validate_schedule_field("mdays", [0])
    with pytest.raises(ValueError):
        srv._validate_schedule_field("hours", [-1, 3])
    with pytest.raises(ValueError):
        srv._validate_schedule_field("hours", [])


# -------------------------------------------------------------- herramientas


def test_create_job_payload(api):
    api.responses[("PUT", "/jobs")] = {"jobId": 42}
    out = srv.cronjob_create_job(
        url="https://example.com/hook",
        minutes=[0],
        hours=[9],
        wdays=[1, 2, 3, 4, 5],
        request_method="POST",
        headers={"Content-Type": "application/json"},
        body="{}",
        notify_on_failure=True,
    )
    assert "42" in out
    method, path, payload = api.calls[0]
    job = payload["job"]
    assert (method, path) == ("PUT", "/jobs")
    assert job["requestMethod"] == 1
    assert job["schedule"] == {
        "timezone": "UTC",
        "expiresAt": 0,
        "minutes": [0],
        "hours": [9],
        "mdays": [-1],
        "months": [-1],
        "wdays": [1, 2, 3, 4, 5],
    }
    assert job["extendedData"] == {"headers": {"Content-Type": "application/json"}, "body": "{}"}
    assert job["notification"] == {"onFailure": True}
    assert "auth" not in job


def test_create_job_missing_id_raises(api):
    with pytest.raises(srv.CronJobError):
        srv.cronjob_create_job(url="https://example.com", minutes=[0], hours=[0])


def test_update_job_simple_fields_do_not_fetch(api):
    out = srv.cronjob_update_job(job_id=7, enabled=False, request_method="PATCH")
    assert api.calls == [("PATCH", "/jobs/7", {"job": {"enabled": False, "requestMethod": 8}})]
    assert "enabled" in out


def test_update_job_merges_schedule_and_extended(api):
    api.responses[("GET", "/jobs/7")] = {
        "jobDetails": {
            "schedule": {"timezone": "UTC", "expiresAt": 0, "minutes": [0], "hours": [9],
                         "mdays": [-1], "months": [-1], "wdays": [-1]},
            "extendedData": {"headers": {"A": "1"}, "body": "keep"},
        }
    }
    srv.cronjob_update_job(job_id=7, hours=[10, 18], headers={"B": "2"})
    assert api.calls[0][:2] == ("GET", "/jobs/7")
    method, path, payload = api.calls[1]
    assert (method, path) == ("PATCH", "/jobs/7")
    assert payload["job"]["schedule"]["hours"] == [10, 18]
    assert payload["job"]["schedule"]["minutes"] == [0]
    assert payload["job"]["extendedData"] == {"headers": {"B": "2"}, "body": "keep"}


def test_update_job_nothing(api):
    assert srv.cronjob_update_job(job_id=7) == "No se indicó ningún campo a actualizar."
    assert api.calls == []


def test_job_details_redacts(api):
    api.responses[("GET", "/jobs/1")] = {
        "jobDetails": {"jobId": 1, "extendedData": {"headers": {"Authorization": "Bearer secret"}}}
    }
    out = srv.cronjob_job_details(1)
    assert "secret" not in out
    assert "***" in out


def test_tool_annotations():
    import asyncio

    tools = {t.name: t for t in asyncio.run(srv.mcp.list_tools())}
    assert tools["cronjob_delete_job"].annotations.destructiveHint is True
    assert tools["cronjob_list_jobs"].annotations.readOnlyHint is True
    assert set(tools["cronjob_create_job"].inputSchema["required"]) == {"url", "minutes", "hours"}
