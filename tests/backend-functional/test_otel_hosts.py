"""The OpenTelemetry tables per host (docs/configuration.md, "observability").

Hosts of one ClickHouse server (tests/config/otel-hosts.hcl): `main` has the tables of the `observability` block, `alt`
has its own logs and metrics tables (empty copies in the database otel_alt) and no traces, `nologs` has no logs, and `events` has a logs
table with the column EventName (the newer exporter layout, six fixed rows). Each request is served
with the settings of the host that it names, so the same route answers differently from a host to another.
"""

from __future__ import annotations

import os

import pytest
import requests

BASE = os.environ.get("OTEL_HOSTS_BASE_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(not BASE, reason="OTEL_HOSTS_BASE_URL is not set")

SESSION = requests.Session()


def get(path: str, host: str, **params) -> requests.Response:
    return SESSION.get(f"{BASE}{path}", params={"host_id": host, **params}, timeout=60)


def ok(path: str, host: str, **params) -> dict:
    response = get(path, host, **params)
    assert response.status_code == 200, (path, host, response.status_code, response.text[:300])
    return response.json()


def test_the_hosts_are_all_healthy_and_the_signals_are_on_for_the_instance():
    hosts = SESSION.get(f"{BASE}/api/hosts", timeout=30).json()["hosts"]
    assert [h["id"] for h in hosts] == ["main", "alt", "nologs", "denied", "events"]
    features = SESSION.get(f"{BASE}/api/version", timeout=30).json()["features"]
    # A signal is on when it is on for at least one host: the pages exist, each request answers for its host.
    assert features["traces"]["enabled"] and features["logs"]["enabled"] and features["metrics"]["enabled"]


def test_logs_are_read_from_the_tables_of_each_host():
    main = ok("/api/logs/meta", "main")
    assert (main["database"], main["table"], main["table_exists"]) == ("otel", "otel_logs", True)
    alt = ok("/api/logs/meta", "alt")
    assert (alt["database"], alt["table"], alt["table_exists"]) == ("otel_alt", "logs_copy", True)
    assert alt["source_host_id"] == "alt" and main["source_host_id"] == "main"
    # The same route, the same window: the host with the data answers rows, the host with its own (empty) table none.
    end_ms = int(main["time_bounds"]["max_ms"])
    window = {"start_ms": end_ms - 30 * 60 * 1000, "end_ms": end_ms, "limit": 20}
    a = ok("/api/logs/search", "main", **window)
    b = ok("/api/logs/search", "alt", **window)
    assert a["source_host_id"] == "main" and b["source_host_id"] == "alt"
    assert a["row_count"] > 0 and b["row_count"] == 0


def test_a_signal_that_is_off_for_a_host_is_off_for_that_host_only():
    for path in ("/api/traces/meta", "/api/traces/search"):
        response = get(path, "alt")
        assert response.status_code == 404 and response.json()["error_code"] == "traces_disabled", (path, response.text)
    assert ok("/api/traces/meta", "main")["database"] == "otel"
    assert ok("/api/traces/meta", "nologs")["table"] == "otel_traces"
    # The meta of Logs and Metrics answers 200 with enabled = false (the page draws its "disabled" state from it).
    meta = ok("/api/logs/meta", "nologs")
    assert meta["enabled"] is False and meta["error_code"] == "logs_disabled"
    response = get("/api/logs/search", "nologs")
    assert response.status_code == 404 and response.json()["error_code"] == "logs_disabled", response.text
    assert get("/api/logs/meta", "main").status_code == 200


def test_metrics_are_read_from_the_tables_of_each_host():
    main = ok("/api/metrics/meta", "main")
    assert (main["database"], main["table_prefix"]) == ("otel", "otel_metrics")
    alt = ok("/api/metrics/meta", "alt")
    assert (alt["database"], alt["table_prefix"]) == ("otel_alt", "metrics")
    assert alt["features"]["gauges"] and alt["features"]["sums"] and alt["features"]["histograms"]
    # The catalog of each host reads its own tables: the answer names the host, and the empty copies hold no metric.
    now = int(__import__("time").time() * 1000)
    window = {"start_ms": now - 80 * 24 * 3600 * 1000, "end_ms": now, "refresh": "1"}
    assert ok("/api/metrics/catalog", "alt", **window)["source_host_id"] == "alt"


def test_the_access_audit_reads_the_tables_of_each_host():
    # The system user reads otel and otel_alt: nothing is missing there (the audit checks the tables of each host). The host
    # whose logs are in a database that the user may not read is told so, with the table of that host.
    audit = {h["id"]: h["access"] for h in SESSION.get(f"{BASE}/api/hosts", timeout=30).json()["hosts"]}
    for name in ("main", "alt", "nologs", "events"):
        assert audit[name]["system_missing"] == [], (name, audit[name])
    assert "SELECT ON not_granted_db.logs" in audit["denied"]["system_missing"], audit["denied"]
    # The page says it too, instead of "table missing".
    response = get("/api/logs/meta", "denied")
    assert response.status_code == 503 and response.json()["error_code"] == "logs_table_not_granted", response.text


# ---- The column EventName (docs/logs.md, "EventName"): the host `events` has it, `main` and `alt` have a table without it ----

EVENT_T0_MS = 1789207200000  # 2026-09-12 10:00:00 UTC: the first of the six rows of the table, one row every 10 seconds
EVENT_DAY = {"start_ms": EVENT_T0_MS - 3600000, "end_ms": EVENT_T0_MS + 3600000}
EVENT_TRACE = "00000000000000000000000000000e01"


def test_the_meta_says_whether_the_table_has_event_name():
    events = ok("/api/logs/meta", "events")
    assert (events["database"], events["table"], events["schema_ok"]) == ("otel_alt", "logs_event", True)
    assert events["features"]["event_name"] is True and events["features"]["event_name_index"] is True
    assert events["event_name_index"]["name"] == "idx_event_name" and events["event_name_index"]["type"] == "bloom_filter"
    for name in ("main", "alt"):
        meta = ok("/api/logs/meta", name)
        assert meta["features"]["event_name"] is False and meta["features"]["event_name_index"] is False, name
        assert meta["event_name_index"] is None and "EventName" not in [c["name"] for c in meta["columns"]]


def test_search_rows_carry_event_name_and_the_filter_matches_exactly():
    rows = ok("/api/logs/search", "events", limit=50, **EVENT_DAY)["rows"]
    assert len(rows) == 6 and all("event_name" in row for row in rows)
    assert sorted(row["event_name"] for row in rows) == ["", "", "", "device.connect", "device.connect", "device.disconnect"]
    connect = ok("/api/logs/search", "events", limit=50, attr="EventName=device.connect", **EVENT_DAY)["rows"]
    assert sorted(row["body"] for row in connect) == ["device 1 connected", "device 2 connected"]
    other = ok("/api/logs/search", "events", limit=50, attr="EventName!=device.connect", **EVENT_DAY)["rows"]
    assert len(other) == 4 and all(row["event_name"] != "device.connect" for row in other)
    either = ok("/api/logs/search", "events", limit=50, attr=["EventName=device.connect", "EventName=device.disconnect"], **EVENT_DAY)["rows"]
    assert len(either) == 3
    # An exact match, not a part of the name.
    assert ok("/api/logs/search", "events", limit=50, attr="EventName=device", **EVENT_DAY)["rows"] == []
    # The histogram, the patterns and the services take the same filter.
    histogram = ok("/api/logs/histogram", "events", attr="EventName=device.disconnect", **EVENT_DAY)
    assert histogram["totals"]["total"] == 1
    assert ok("/api/logs/patterns", "events", attr="EventName=device.connect", **EVENT_DAY)["total"] == 2


def test_the_context_of_a_record_carries_event_name():
    rows = ok("/api/logs/search", "events", limit=50, attr="EventName=device.disconnect", **EVENT_DAY)["rows"]
    ts_ns, tie = rows[0]["id"].split("-")
    context = ok("/api/logs/context", "events", ts_ns=ts_ns, tie=tie, window_ms=60000, limit=10)
    assert context["anchor_found"] and len(context["rows"]) >= 2
    assert all("event_name" in row for row in context["rows"])
    assert [row["event_name"] for row in context["rows"] if row["id"] == rows[0]["id"]] == ["device.disconnect"]


def test_event_name_is_a_facet_of_the_table_that_has_it():
    facets = ok("/api/logs/facets", "events", **EVENT_DAY)
    assert "EventName" in facets["columns"]
    assert ["column", "EventName", 3] in facets["keys"]
    values = ok("/api/logs/facet_values", "events", scope="column", key="EventName", **EVENT_DAY)
    assert values["values"] == [["", 3], ["device.connect", 2], ["device.disconnect", 1]]
    # The values of a field leave out the filter of the field itself: the other values stay listed.
    filtered = ok("/api/logs/facet_values", "events", scope="column", key="EventName", attr="EventName=device.connect", **EVENT_DAY)
    assert {value for value, _ in filtered["values"]} == {"", "device.connect", "device.disconnect"}


def test_the_trace_logs_of_a_table_with_event_name_carry_it():
    start_ns, end_ns = (EVENT_T0_MS - 60000) * 1000000, (EVENT_T0_MS + 60000) * 1000000
    answer = ok("/api/traces/logs", "events", trace_id=EVENT_TRACE, start_ns=start_ns, end_ns=end_ns)
    assert answer["count"] == 4, answer
    assert [log["event_name"] for log in answer["logs"]] == ["device.connect", "device.connect", "device.disconnect", ""]
    # A table without the column has no such field in a log of a trace.
    other = ok("/api/traces/logs", "main", trace_id=EVENT_TRACE, start_ns=start_ns, end_ns=end_ns)
    assert other["count"] == 0 and other["logs"] == []


def test_a_table_without_event_name_refuses_the_filter_and_works_for_the_rest():
    main = ok("/api/logs/meta", "main")
    end_ms = int(main["time_bounds"]["max_ms"])
    window = {"start_ms": end_ms - 30 * 60 * 1000, "end_ms": end_ms}
    for path, params in (("/api/logs/search", {"limit": 5}), ("/api/logs/histogram", {}), ("/api/logs/patterns", {}), ("/api/logs/facets", {})):
        response = get(path, "main", attr="EventName=device.connect", **params, **window)
        assert response.status_code == 400, (path, response.status_code, response.text[:300])
        body = response.json()
        assert body["error_code"] == "invalid_logs_filter" and "EventName" in body["message"] and "older exporter" in body["message"], body
    refused = get("/api/logs/facet_values", "main", scope="column", key="EventName", **window)
    assert refused.status_code == 400 and refused.json()["error_code"] == "logs_facet_unsupported", refused.text
    # The same table answers a search without the filter: no row has the field, and EventName is not a facet.
    rows = ok("/api/logs/search", "main", limit=5, **window)["rows"]
    assert rows and all("event_name" not in row for row in rows)
    assert "EventName" not in ok("/api/logs/facets", "main", **window)["columns"]
