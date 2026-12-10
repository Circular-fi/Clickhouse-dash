# Unreleased

Base: release 1.6.0. These changes are on the branch `feat/logs-event-name`. No release has them yet. They add the column `EventName` of the OpenTelemetry Collector ClickHouse exporter (otelcol-contrib 0.166.0) to the Logs page, the Logs API and MCP. They do not change the version.

## What changed

- **The Logs page and the Logs API know the column `EventName`.** The exporter writes `EventName String CODEC(ZSTD(3))` and the skip index `idx_event_name` (`bloom_filter(0.01)`). It writes them only when the table has the column. ChDash reads `system.columns` once for each host and table (the cache of the other optional columns, 60 seconds). It adds no configuration key.
- **The rows have `event_name`.** `/api/logs/search` and `/api/logs/context` give it in each row. `/api/traces/logs` gave it before. The Logs view has an `EventName` column in the Columns picker (`cols=event` in the URL), and the record panel shows the field. The logs panel of a trace has `Event` in the details of a log, and its text filter matches the event name.
- **`EventName` is a facet and an exact filter.** The Fields panel lists it in the Record scope (`/api/logs/facets` and `/api/logs/facet_values`, `scope=column`, `key=EventName`). The filter `attr=EventName=<name>` is an exact match on the column, so the skip index serves it. The time range always applies. `EventName!=<name>` excludes the name. The histogram, the patterns and the services take the same filter.
- **A table without `EventName` still works.** The statements do not read the column, and a row has no `event_name` field. The Logs view shows no `EventName` column and no such field. `/api/logs/meta` has `features.event_name` (`false` here) and `event_name_index`.
- **A filter on `EventName` is refused when the table has no such column.** The answer is `400 invalid_logs_filter`, and the message names the key and the reason. `facet_values` for the column answers `400 logs_facet_unsupported`. Before, the key `EventName` was a bare key: it matched the attribute `EventName` of `LogAttributes` or `ResourceAttributes`. Now it names the column. Use `LogAttributes.EventName` for the attribute.
- **MCP.** The tools `logs_*` and `traces_logs` give the field through the routes. The simple tool `search_logs` has the optional argument `event_name` (an exact match). It reads `system.columns` first. A table without the column gives `invalid_argument`, and no query runs on the logs table. Without the argument, nothing changes.

## Documentation

- `docs/logs.md` has the section "The column EventName", with a table of the two table shapes, and the new fields of the routes.
- `docs/mcp.md` says what `search_logs` does with `event_name`.

## Tests

- New native tests in `tests/native/logs_test.cpp` and `tests/native/mcp_test.cpp` (a table with the column, and a table without it).
- The fixture `tests/clickhouse-init/05-otel-logs-metrics.sql` has the table `otel_alt.logs_event` (newer layout, six fixed rows). The host `events` of `tests/config/otel-hosts.hcl` reads it. The other hosts read a table without the column. `tests/backend-functional/test_otel_hosts.py` and `tests/frontend/specs/logs.spec.js` test both shapes. `tests/frontend/specs/trace-logs.spec.js` tests the logs of a trace.
- `tests/backend-functional/test_mcp.py` checks that `search_logs` refuses `event_name` on a table without the column.
