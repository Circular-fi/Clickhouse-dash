# OpenTelemetry logs

ChDash can read the OpenTelemetry logs that the OpenTelemetry Collector contrib ClickHouse exporter stores in `otel_logs`. The logs follow the host that the user selects in the UI, the same as traces. ChDash reads the logs through the `system_uri` of that host.

This document describes these items:

- The configuration.
- The endpoint for schema detection.
- The Logs explorer: the Logs view of `/observability` and its `/api/logs/*` routes.
- The column `EventName`, which a table of an older exporter layout does not have.

## Configuration

```hcl
observability {
  logs {
    enabled              = true
    database             = "otel"
    table                = "otel_logs"
    max_lookback_minutes = 10080
    search_limit         = 200
    body_search          = "token"
  }
}
```

The top-level `logs {}` block of older configurations still works. A host can override `enabled`, `database` and `table` in `clickhouse.host { observability { logs { } } }`. See docs/configuration.md, "Where the tables of a host are".

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Enables the logs source. |
| `database`, `table` | `otel`, `otel_logs` | Exporter logs table. |
| `max_lookback_minutes` | `10080` | Widest time range that a logs query can cover (1 minute to 365 days). |
| `search_limit` | `200` | Maximum log records for each search (1 to 10000). |
| `body_search` | `token` | `token`: `hasToken()` on `Body`. A `tokenbf_v1` or `text` skip index serves this mode. `substring`: case-insensitive scan. An `ngrambf_v1` index serves this mode if one exists. `off`: no `Body` search. |

`observability.service_allowlist` sets the access control for `ServiceName`. In older configurations, `traces.service_allowlist` does this. The same patterns apply to logs. There is no separate allowlist for logs. An unknown key in the block causes a startup error.

`/api/version` shows `features.logs.enabled` and `features.logs.body_search`.

## Schema detection: `GET /api/logs/meta`

Parameters: `host_id` (optional when one host is configured) and `refresh=1`. Use `refresh=1` to skip the cache.

The route is always registered. It reads only system tables (`system.tables`, `system.columns`, `system.data_skipping_indices`, `system.parts`). It never scans log rows. For this reason, it stays cheap on very large tables. The route caches successful detections for 60 seconds for each source. The response contains `cache: {hit, age_ms, ttl_ms}`.

When `logs.enabled = false`, the route answers `200` with this body:

```json
{"enabled": false, "signal": "logs", "error_code": "logs_disabled", "message": "..."}
```

An unknown `host_id` answers `404 unknown_host`. A failure of the connection or of a system table answers `503 logs_source_unavailable` / `logs_schema_failed`. A missing table is not an error. The response contains `table_exists: false`, `schema_ok: false`, `error_code: "logs_table_missing"` and a message.

Response for a table that exists (abridged):

```json
{
  "enabled": true, "signal": "logs", "source_host_id": "local",
  "database": "otel", "table": "otel_logs", "table_exists": true,
  "schema_ok": true, "missing_columns": [],
  "max_lookback_minutes": 10080, "search_limit": 200,
  "service_allowlist": ["*"], "service_filter_applied": false,
  "engine": "MergeTree",
  "sorting_key": "ServiceName, TimestampTime, Timestamp",
  "primary_key": "ServiceName, TimestampTime",
  "partition_key": "toDate(TimestampTime)",
  "rows": 17076470, "parts": 6, "bytes_on_disk": 424997325,
  "timestamp_time_column": true,
  "time_column": "TimestampTime", "precise_time_column": "Timestamp",
  "time_bounds": {"min_ms": 1789780973000, "max_ms": 1789867375999,
                  "source": "system.parts.min_max_time", "precision": "second", "scope": "table"},
  "attributes": {
    "log":      {"column": "LogAttributes",      "kind": "map", "type": "Map(LowCardinality(String), String)"},
    "resource": {"column": "ResourceAttributes", "kind": "map", "type": "..."},
    "scope":    {"column": "ScopeAttributes",    "kind": "map", "type": "..."}
  },
  "skip_indexes": [{"name": "idx_body", "type": "tokenbf_v1", "type_full": "tokenbf_v1(32768, 3, 0)", "expr": "Body", "granularity": 8}, "..."],
  "trace_id_index": {"name": "idx_trace_id", "type": "bloom_filter", "type_full": "bloom_filter(0.001)", "expr": "TraceId", "granularity": 1},
  "event_name_index": null,
  "body_index": {"name": "idx_body", "type": "tokenbf_v1", "type_full": "tokenbf_v1(32768, 3, 0)", "expr": "Body",
                 "granularity": 8, "lowercase": false, "token_search": true, "substring_search": false},
  "body_search": {"configured": "token", "effective": "token", "index_backed": true},
  "columns": [{"name": "Timestamp", "type": "DateTime64(9)"}, {"name": "TimestampTime", "type": "DateTime", "default_kind": "DEFAULT"}, "..."],
  "features": {"search": true, "severity_filter": true, "body_search": true,
               "trace_correlation": true, "trace_id_index": true, "event_name": false, "event_name_index": false,
               "traces_enabled": true, "log_attributes": true, "resource_attributes": true},
  "cache": {"hit": false, "age_ms": 0, "ttl_ms": 60000}
}
```

Notes for query builders:

- **Time column.** The exporter layout that the test stack uses (v0.120) has a `TimestampTime DateTime` column. The table partitions by `toDate(TimestampTime)`. It sorts by `(ServiceName, TimestampTime, Timestamp)`. Use coarse range filters on `TimestampTime` (`time_column`). Use exact ordering on `Timestamp`.
  - Newer exporter releases drop `TimestampTime`. These releases sort by `(toStartOfFiveMinutes(Timestamp), ServiceName, Timestamp)`. In that case, `time_column` is `Timestamp`.
- **Attributes.** `kind` is one of these values:
  - `map`: a filter that uses `LogAttributes['k']` and the `mapKeys`/`mapValues` bloom filters.
  - `json`: JSON subcolumns.
  - `string`, `other` or `missing`.
- **Body index.** `lowercase: true` means that the index is on `lower(Body)` (`idx_lower_body` of the newer exporter). To use the index, search `lower(Body)` with a lower-cased token. `index_backed: false` means that the configured search mode works, but it scans. `tokenbf_v1` and `hasToken()` split on every non-alphanumeric byte (`_` and `.` included). `hasToken()` rejects a needle that contains a separator. Split the user input into tokens first, for example `analytics.events_buffer` gives `analytics`, `events` and `buffer`.
- **EventName.** `features.event_name` is `true` when the table has the column `EventName`. The newer exporter layouts have it. `event_name_index` is the skip index on `EventName` (`idx_event_name`, `bloom_filter(0.01)`), or `null` when there is none. `features.event_name_index` says the same with a boolean. See "The column EventName" below.
- **Trace correlation.** `trace_id_index` is the `TraceId` skip index (`bloom_filter(0.001)`, or `text(tokenizer = 'array')` on newer layouts). A lookup of "logs of this trace" must always add a time range around the trace.
- **Time bounds.** The minimum and maximum of the partition key of the parts give the time bounds. They are exact to the second for `toDate(<time>)` partitions. Otherwise, they have day precision. They apply to the whole table. The service allowlist does not narrow them.

## Logs of a trace: `GET /api/traces/logs`

The trace detail page lists the logs of the open trace. See below. The route is registered with the other trace routes, when `traces.enabled = true`.

Parameters:

| Parameter | Meaning |
| --- | --- |
| `trace_id` | Required. |
| `start_ns`, `end_ns` | Required. The trace bounds in epoch nanoseconds. A request without them is rejected (`400 missing_time_range`). The backend never runs a `TraceId` lookup over the whole table. |
| `service` | Repeated. The services of the trace. They restrict `ServiceName`, the first column of the primary key. Without them, the lookup uses only the time range and the `TraceId` skip index. |
| `span_id` | Optional. The logs of one span. |
| `limit` | Optional, 1..`logs.trace_logs_limit` (default: that limit). |
| `host_id` | Optional when one host is configured. |

Query (one statement, read through the `system_uri` of the host):

```sql
SELECT toString(toUnixTimestamp64Nano(Timestamp)), toString(Timestamp, 'UTC'), SeverityText, SeverityNumber,
       ServiceName, SpanId, substring(Body, 1, 65536), length(Body),
       toJSONString(LogAttributes), toJSONString(ResourceAttributes), ScopeName[, EventName]
FROM otel.otel_logs
PREWHERE TimestampTime BETWEEN toDateTime(<start s> - trace_margin_before_seconds)
                           AND toDateTime(<end s> + 1 + trace_margin_after_seconds)
WHERE ServiceName IN (<services>) AND TraceId = '<trace>' [AND SpanId = '<span>']
  AND <traces.service_allowlist predicate>
ORDER BY Timestamp
LIMIT <limit + 1>
SETTINGS max_execution_time = 10, merge_tree_min_rows_for_concurrent_read = 8192,
         merge_tree_min_bytes_for_concurrent_read = 1
```

- The margins are `logs.trace_margin_before_seconds` (default 5) and `logs.trace_margin_after_seconds` (default 30). They catch the records that the exporter wrote just before the first span, or after the end of the last span. Exporters often flush logs later than their span. The backend limits the window to `logs.max_lookback_minutes` from its start (`window.clamped: true`).
- Without a `TimestampTime` column (newer exporter layouts), the range uses `Timestamp`. `toJSONString` serializes both the `Map` and the `JSON` attribute columns. The backend reads the column types from `system.columns`. It caches them for 60 seconds for each source.
- The `ServiceName` allowlist is the allowlist of the traces (`src/otel_allowlist.hpp`, shared by the trace routes and the log routes).
- The backend reads one more row than the limit. `truncated: true` means that the trace has more logs than the response returns.
- The small time window leaves only a few granules after the indexes. The settings for concurrent read let ClickHouse read them with several threads. Without them, ClickHouse uses one thread. The settings give about 25 ms, instead of 45 ms on the test fixture.

The test stack has 17 million log rows and 2 billion spans. On this stack, a trace of the last fixture hour with about 80 logs answers in 20-35 ms (server `elapsed_ms`, round trip included).

Response (abridged):

```json
{
  "enabled": true, "signal": "logs", "table_exists": true, "source_host_id": "local",
  "database": "otel", "table": "otel_logs", "trace_id": "000000000000000000000000017c5287", "span_id": "",
  "window": {"start_ns": "1789865553877551302", "end_ns": "1789865554067551302", "from_s": 1789865548,
             "to_s": 1789865585, "margin_before_s": 5, "margin_after_s": 30, "time_column": "TimestampTime",
             "clamped": false},
  "services": ["api_service", "..."], "attributes": {"log": "map", "resource": "map"},
  "limit": 1000, "count": 79, "truncated": false, "elapsed_ms": 24,
  "logs": [{"timestamp_ns": "1789865553889660032", "timestamp": "2026-09-20 00:52:33.889660032",
            "severity_text": "INFO", "severity_number": 9, "service_name": "clickhouse_writer",
            "span_id": "00000000be294383", "body": "inserted 156 rows into analytics.events_buffer in 19 ms",
            "log_attributes": "{\"code.function\":\"...\"}", "resource_attributes": "{...}",
            "scope_name": "clickhouse_writer"}]
}
```

`timestamp_ns` is exact (text). `timestamp` is UTC. A log has `event_name` only when the table has the column `EventName`. A table without it gives logs with no `event_name` field. The route cuts a body that is longer than 64 KiB. It then sets `body_truncated: true` and gives the full `body_bytes`. The route answers in these cases:

- Logs are disabled: `200 {"enabled": false, "error_code": "logs_disabled", "logs": []}`.
- The table is missing: `200` with `table_exists: false` and `error_code: "logs_table_missing"`.
- The table has no `TraceId`/`SpanId`: `logs_trace_correlation_unavailable`.
- The parameters are not valid: `400`.
- The host is unknown: `404`.
- A connection or a query fails: `503`.

### In the trace detail page

The logs load after the trace renders. They never delay the trace. They do not load at all when `/api/version` reports `features.logs.enabled = false`.

- **Header**: a `Logs` item with the count (`n+` when truncated) and the number of error logs. A click shows or hides the logs panel. The dashboard remembers the state.
- **Logs panel**: every log of the trace in time order. Each log has the severity, the offset from the trace start (absolute time on hover), the service, the span and the body. The panel also has severity chips, a service picker and a text filter over the loaded logs. A click on a row opens its span (`?span=`). The Logs group of the inspector is open, and the log is marked. The arrow expands the full body, the log attributes and the resource attributes. When a log has an event name, the details show it as `Event`. The text filter of the panel matches it.
- **Waterfall**: each span row that has logs shows a log count badge. The color of the badge is the color of the most severe log. The timeline of the row shows a marker for each log. The badge or a marker lists the logs of the span under its row. The list uses the waterfall columns, with a diamond at the time of each log.
- **Span inspector**: a `Logs (n)` group with the logs of the span.

A log belongs to the span of its `SpanId`. `(TraceId, SpanId)` is not always unique (the same span is stored twice at different times). In this case, a log belongs to the span whose interval holds it. Otherwise, it belongs to the nearest span. Logs without a span of the trace appear in the panel only.

## Logs explorer: the Logs view (`/observability/logs`)

When `logs.enabled = true`, the Observability page (`/observability`, see `docs/traces.md`) has a **Logs** tab. Otherwise, the tab is hidden. The dashboard caches the availability in `chdash.pageNav.v1` for the first paint, the same as the page switcher. The time range and the service are shared with the Traces and Metrics views. The view follows the model of the search page of HyperDX:

- **Search bar**: the bar has these controls:
  - The time range picker of Traces (quick ranges, absolute range, calendar).
  - Services (multi-select, with record counts for the range).
  - Minimum level.
  - Body text.
  - Filters `key=value` and `key!=value`.
  - `EventName=<name>` filters on the column `EventName`, when the table has it.

  `TraceId=<id>` in the filter box filters for one trace. Every setting is in the URL (`from`, `to`, `service`, `level`, `sev`, `q`, `attr`, `trace_id`, `tab`, `cols`, `denoise`). For this reason, the user can share a search, reload it and navigate it with Back / Forward.
- **Fields**: the left sidebar. It is the component of the Traces **Attributes** panel (`app_facet_panel.js`). It has these parts:
  - The field keys of the records that match, under the name of their scope (Record, Log attributes, Resource attributes, Scope attributes). Each key has its sampled count ("from a 3M sample" when the count is on a sample).
  - A key search.
  - The top values of an expanded key.
  - Pins.
  - A folded rail of 32 px. The panel folds by default under 1100 px. On phones, the panel stacks above the histogram.

  The column `EventName` is a field of the Record scope when the table has it. A table without the column has no such field.

  A checked value adds a `key=value` filter (`LogAttributes.<key>=...`, the column, or the service picker for `ServiceName`). The exclude button adds `key!=value`. Several checked values of one key match any of them. The panel shows the active filters (from the chips, the Filter box or the URL). The dashboard keeps the pins and the fold state in `localStorage`.
- **Volume histogram**: records over time, stacked by severity class (error, warn, info, debug). The total is the sum of the buckets. The buckets align on the local midnight of the browser. Drag over the chart to zoom the time range. The legend toggles the severity classes.
- **Results**: a virtualized table, newest first (time, level, service, body). The user can add host, TraceId, SpanId, scope, EventName and any attribute from **Columns**. The EventName column is in the list only when the table has it. The URL value `cols=event` selects it. A host without the column drops it. When the user scrolls, the table loads older pages through keyset cursors. The status line beside the tabs describes the tab that is shown (the listed records on Results, the mined sample on Patterns). The service colors match the colors of the Traces view. Both views use the same session assignment.
- **Record panel**: click a row, or use the arrow keys, to see every field and attribute.
  - Below 1600 px, the Fields panel folds to its rail while the record panel is open. The table drops its columns of lowest priority before the Body column shrinks under 320 px. The order is: attributes, scope, span, trace, host, then service.
  - Each value has the actions *filter*, *exclude*, *search only this* and *copy*.
  - The Record group shows `EventName` when the table has the column and the record has an event name.
  - **Open trace** opens `/observability/traces/<TraceId>?span=<SpanId>` (the own page of the trace).
  - **Surrounding context** lists the records around the record. The user can select anything, the same service, the same host (`ResourceAttributes['host.name']`) or the same trace, within ±1 min to ±1 h.
- **Patterns**: templates that the dashboard mines from a sample of the search. Each pattern shows its count, its share beside its own bar, its trend and a sample record. The status line reads "21 patterns in a sample of 9,472 of 6,544,139 logs · counts extrapolated ×691 from the sample". **Denoise** hides the patterns above 10 % of the sample. A click on a pattern searches its constant words.
- **No live tail**: the dashboard reads the records when it loads, when a filter or the range changes, and when the user clicks **Search**. Nothing polls on a timer.

Token search (`body_search = "token"`) matches whole tokens, case-sensitively (the exporter index is on `Body`, not on `lower(Body)`). `miss` matches `cache miss`, but `mis` does not. All separate terms must match. `"quoted text"` must appear verbatim. `-term` excludes.

## Logs API

All routes take `host_id` (optional with one host). The backend registers them only when `logs.enabled = true`. Searches, histograms and patterns share the filter parameters:

| Parameter | Meaning |
| --- | --- |
| `start_ms`, `end_ms` | Range, both inclusive (`end_ms` covers its whole millisecond). Without them: `lookback_minutes` (default 15). At most `logs.max_lookback_minutes`. |
| `service` (repeated) | `ServiceName IN (...)`. `traces.service_allowlist` always applies. |
| `severity_min` | `SeverityNumber >= n` (0-24). |
| `severity` (repeated) | Classes `error` (>= 17), `warn` (13-16), `info` (9-12), `debug` (<= 8). |
| `q` | Body search, see below. |
| `attr` (repeated) | `key=value` or `key!=value`. A bare key matches `LogAttributes` or `ResourceAttributes`. `LogAttributes.<key>`, `ResourceAttributes.<key>`, `ScopeAttributes.<key>` pick one map. `ServiceName`, `SeverityText`, `TraceId`, `SpanId`, `ScopeName`, `ScopeVersion`, `EventName` compare the column. A table without the column `EventName` refuses the key `EventName` (`400 invalid_logs_filter`). Several `key=value` of one key match any of the values. Every `key!=value` excludes its value. |
| `trace_id`, `span_id` | Hexadecimal ids. |

Every query filters the columns of the primary key first (`ServiceName`, and `TimestampTime` on the older exporter layout, plus the exact `Timestamp` bound). The query runs with `max_execution_time = 30` and `max_rows_to_read = 1000000000` (`read_overflow_mode = 'throw'`). A query that exceeds that guard answers `422 logs_scan_limit`. A timeout answers `504 logs_timeout`. These codes come from the code that ClickHouse sends, the same as every error of ChDash ([operations.md](operations.md#errors)). The schema queries of the table have the bounds of the pages (`generated_queries`).

The values that a user writes are never part of the SQL text. These values are a service, an attribute value or key, a trace id, a span id and a search term. ChDash sends them to ClickHouse as query parameters (`{p1:String}`, `{p2:String}`, ...), apart from the text. A quote mark, a backslash or a new line in a value is a plain character. The text of a statement does not change with the value.

The skip indexes work as they do for a literal. The cache of the facets has the values in its key. A column name (the key of an `attr` filter on a column) cannot be a parameter. ChDash quotes it as an identifier, and accepts only the known columns.

**Body search.** The mode decides how the backend builds the search:

- `token`: The backend splits the text into terms (whitespace, `"quoted phrases"`, `-negations`). It splits each term into tokens exactly like `tokenbf_v1` does (every ASCII non-alphanumeric byte separates). Every token becomes `hasToken(Body, 'token')`. For this reason, the `idx_body` index skips granules and `hasToken()` never sees a separator. A term with separators (`analytics.events_buffer`, `key=user:12`) also needs `position(Body, 'term') > 0`. With a `lower(Body)` index, the search uses `hasToken(lower(Body), ...)` and `positionCaseInsensitive`.
- `substring`: `Body ILIKE '%term%'`. The searches then scan only windows of 15 minutes. Histograms and patterns with text are limited to 6 hours (`400 logs_substring_range`).
- `off`: `q` answers `400 logs_body_search_disabled`.

### `GET /api/logs/search`

Records, newest first. `limit` (default and maximum `logs.search_limit`), `cursor` (next page). The route ignores `after` of the former live tail (a page).

- **Order and cursor.** `ORDER BY Timestamp DESC, cityHash64(ServiceName, TraceId, SpanId, SeverityNumber, Body) DESC`. The `id` of each row is `<Timestamp ns>-<tiebreak>`. `next_cursor` continues strictly after the last row: `Timestamp < ts OR (Timestamp = ts AND tiebreak < h)`. There is no `OFFSET`. A page costs the same at any depth. The route never skips or repeats records that share a timestamp.
- **Progressive windows** (HyperDX `searchWindows`): the backend reads the newest 15 minutes first. Then it reads windows of 1 h, 6 h and 24 h further back. It stops when the page is full or when it reaches the range start. `windows` lists them with their row counts and durations. After 12 s, the search reads no more windows.
  - It answers with a `next_cursor` that resumes below the last scanned window (`budget_exhausted: true`). The first window can use the 30 seconds of a query. Each next window gets `max_execution_time` = the time that remains of the 12 s (at least 1 s).
  - So, a search never runs past its budget by more than a second. A window that runs out of time ends the search with the rows that the earlier windows gave (`budget_exhausted: true`). It is an error only when there is no row yet.

Response: `rows`, `row_count`, `next_cursor`, `exhausted`, `truncated`, `windows`, `text_search: {active, mode, index_backed}` and `timing_ms`. Each row has these fields: `id`, `ts_ns`, `ts_ms`, `service`, `severity_text`, `severity_number`, `trace_id`, `span_id`, `trace_flags`, `scope_name`, `scope_version`, `event_name` (only when the table has the column `EventName`), `log_attributes`, `resource_attributes`, `scope_attributes` and `body`. `body` has the first 16384 characters. Beyond that limit, `body_truncated` / `body_length` apply.

```sql
SELECT ... FROM otel.otel_logs
WHERE TimestampTime >= toDateTime(lo_s) AND TimestampTime <= toDateTime(hi_s)
  AND Timestamp >= fromUnixTimestamp64Nano(lo_ns) AND Timestamp <= fromUnixTimestamp64Nano(hi_ns)
  AND <allowlist> AND ServiceName IN (...) AND hasToken(Body, 'cache') AND hasToken(Body, 'miss')
ORDER BY Timestamp DESC, cityHash64(ServiceName, TraceId, SpanId, SeverityNumber, Body) DESC
LIMIT 200
SETTINGS max_execution_time = 30, timeout_overflow_mode = 'throw',
         max_rows_to_read = 1000000000, read_overflow_mode = 'throw'
```

### `GET /api/logs/histogram`

Record counts for each bucket and severity class, for the same filters. `buckets` (target count, 10-300, default 80) picks a bucket of 1 s .. 7 d. `bucket_origin_ms` anchors the grid (the browser sends its local midnight, as the Traces analytics do). Response: `bucket_ms`, `bucket_origin_ms` (origin modulo the bucket), `buckets: [[start_ms, error, warn, info, debug], ...]` and `totals` (`total` is the sum of the buckets). Grids that align to the second use the bucket `TimestampTime` instead of `Timestamp`.

### `GET /api/logs/context`

Records around one record. The route ignores the search filters. A row has `event_name` when the table has the column `EventName`. The parameters are:

- `ts_ns` and `tie` (the two halves of the `id` of a row).
- `preset` = `anything` | `service` (`service=`) | `host` (`host=`, matched on `ResourceAttributes['host.name']`) | `trace` (`trace_id=`).
- `window_ms` (1 s .. 1 h, default 5 min).
- `limit` for each side (default 50, maximum 200).

Response: `rows` newest first with the anchor among them (`anchor_found`), `before_count`, `after_count`, `more_before`, `more_after`.

### `GET /api/logs/patterns`

Drain templates (the algorithm of `common-utils/drain` of HyperDX: depth 4, similarity 0.4, 100 children for each node). The backend mines them on the server from a bounded sample. The route counts the records that match. Then it reads at most `sample` (default 10000) of them. It reads all of them when they fit.

Otherwise, it uses a deterministic block sample (`cityHash64(_part, intDiv(_part_offset, 64)) % 1000000 < rate`). This sample reads `Body` only for the granules that hold a picked block. On the test fixture, this is about a fifth of the bytes of `ORDER BY rand()`. The backend first masks the bodies. Quoted strings, UUIDs and hex ids, and numbers that are not glued to a word become `<*>`.

The masking and the Drain port are pure code (`src/logs_drain.cpp`). The text search is pure code too (`src/logs_text.cpp`: tokens, terms and the SQL of a term). Both have native unit tests (`tests/native/logs_test.cpp`). The routes in `src/api_logs.cpp` own the reads and the budget.

The mining uses CPU on a thread of the server. For this reason, it has bounds. A leaf of the template tree keeps 50 clusters at most. A message past that limit joins the nearest cluster. The mining stops after 2 s. In this case, `mining_partial: true`, and `scale` uses only the rows that were mined.

Response: `total`, `sample_size`, `sampled`, `sample_method` (`all` or `block_hash`), `scale` (`total / sample_size`), `mining_partial`, `pattern_count` and `patterns` sorted by count. Each pattern has these fields:

- `pattern`.
- `sample_count`.
- `count` (scaled).
- `share` (of the sample).
- `noisy` (`share > 0.10`, hidden by Denoise).
- `sample` (one record).
- `search` (the constant words, usable as `q`).
- `service` / `service_count`.
- `severity` (most frequent class).
- `sparkline` (scaled counts over `sparkline_buckets` equal slices of the range).

### `GET /api/logs/facets` and `GET /api/logs/facet_values`

These routes serve the Fields panel. They use the same caps as the Traces attribute facets (`facet_limits.hpp`, see "Attribute facets" in `docs/traces.md`):

- The filters of the search, over the range aligned to the minute (`scanned_range`). The backend caches the answers for 60 s for each host, window and filter set.
- At most 3 M sampled records.
- At most 50 M rows read.
- 100 k distinct values grouped.
- A budget of 5 s.

`estimated: true` means that a cap stopped the scan.

`/api/logs/facets` reads the key subcolumns of the maps and the record columns in one pass. It returns `keys: [[scope, key, count], ...]`, most frequent first, and `sampled_records`. The scopes are `log`, `resource` and `scope` for `Map` attribute columns, and `column` for `ServiceName`, `SeverityText`, `ScopeName`, `ScopeVersion` and `EventName`. The route lists `EventName` only when the table has the column and a sampled record has an event name.

```sql
SELECT toString(sampled), toString(t.1), toString(t.2), toString(t.3) FROM (
  SELECT count() AS sampled,
         sumMap(k0, arrayResize([toUInt64(1)], length(k0), toUInt64(1))) AS m0, ...,
         countIf(c0 != '') AS n0, ...
  FROM (SELECT LogAttributes.keys AS k0, ..., `ServiceName` AS c0, ...
        FROM otel.otel_logs WHERE <time> AND <allowlist> <filters> LIMIT 3000000))
LEFT ARRAY JOIN arrayConcat(arrayMap((k, c) -> tuple('log', toString(k), c), m0.1, m0.2), ...,
                            [tuple('column', 'ServiceName', n0), ...]) AS t
SETTINGS max_execution_time = 5, timeout_overflow_mode = 'break',
         max_rows_to_read = 50000000, read_overflow_mode = 'break'
```

`/api/logs/facet_values?scope=log|resource|scope|column&key=...&limit=...` (limit 1-500, default 10) counts the values of one field (`values: [[value, count], ...]`, `records_with_key`, `distinct_values`, `has_more`). The route omits the own filters of the field. These are the `service` filter for `ServiceName`, and the `attr` filters on the column, on `<Map>.<key>` or on the bare key. In this way, the other values of the field stay listed. A column facet must name one of the five columns (`400 invalid_logs_facet`). The column `EventName` on a table without it answers `400 logs_facet_unsupported`. A JSON attribute column answers `400 logs_facet_unsupported`.

### `GET /api/logs/services`

Service names with record counts in the range, for the service picker. The route applies the allowlist and ignores the other filters.

## The column EventName

The newer exporter layouts write the column `EventName String CODEC(ZSTD(3))` and the skip index `idx_event_name EventName TYPE bloom_filter(0.01) GRANULARITY 1`. The exporter writes the column only when the table has it. An older table does not have it. ChDash works with both table shapes.

ChDash reads `system.columns` once for each host and table, the same as for the other optional columns. It keeps the answer for 60 seconds (`kSchemaCacheTtl`). A change of the table shows after that time. ChDash adds no configuration key for this.

| Item | Table with `EventName` | Table without `EventName` |
| --- | --- | --- |
| Rows of search and context | Each row has `event_name`. The value is an empty text for a record without an event. | The statement does not read the column. A row has no `event_name` field. |
| Logs of a trace | Each log has `event_name`. | A log has no `event_name` field. |
| Filter `attr=EventName=<name>` | An exact match on the column: `EventName = {pN:String}`. The skip index serves it. The time range always applies. `EventName!=<name>` excludes the name. | `400 invalid_logs_filter`. The message names the key and the reason. The key is not an attribute. |
| Fields panel and facets | `EventName` is a field of the Record scope. | There is no such field. `facet_values` answers `400 logs_facet_unsupported`. |
| Logs view | The Columns picker offers `EventName`. The record panel shows it. | The picker does not offer it. A URL with `cols=event` shows no column. |
| `/api/logs/meta` | `features.event_name` is `true`. | `features.event_name` is `false`, and `event_name_index` is `null`. |

The patterns do not list fields. They take the same `EventName` filter as the search, the histogram and the services.

### MCP

The tools `logs_search`, `logs_histogram`, `logs_context`, `logs_patterns`, `logs_services`, `logs_facets`, `logs_facet_values` and `traces_logs` call the routes above. Their answers follow the same rules. Call `logs_meta` first. Its `features.event_name` tells whether the table has the column.

The simple tool `search_logs` has the optional argument `event_name`. It matches the column exactly. The records then have `event_name` in their `untrusted` object. If the table has no `EventName` column, the tool answers `invalid_argument` and runs no query on the logs table. See docs/mcp.md.

## Test fixture

The test stack creates `otel.otel_logs` with the exporter DDL (`tests/clickhouse-init/05-otel-logs-metrics.sql`). The `otel_fixture` service fills it when `OTEL_FIXTURE_LOGS=1` (enabled in `tests/docker-compose.yml`). The fixture derives the records from the stored spans with one `INSERT ... SELECT` for each hour of the window. For this reason, `TraceId`, `SpanId` and the timestamps correlate:

- Window: the last `OTEL_FIXTURE_SIGNALS_WINDOW_MINUTES` (1440) minutes of the trace fixture. The window ends at the newest span.
- Traces with logs: every trace of the last `OTEL_FIXTURE_LOGS_DENSE_MINUTES` (60) minutes has logs. 1 trace in `OTEL_FIXTURE_LOGS_TRACE_SAMPLE` (16) of the rest has logs. In those traces, the root span and 1 span in `OTEL_FIXTURE_LOGS_SPAN_SAMPLE` (4) emit 1-3 records each.
- Every error span of the window gets an `ERROR` record at the end of the span. The `Body` of the record is the span `StatusMessage` (`exception.type` = `SyntheticFixtureError`).
- The severities are about DEBUG 20 % / INFO 65 % / WARN 10 % / ERROR 5 %. About 5 % of the records have no trace context (`log.origin = background`). About 5 % are written 1-3 s after their span ended (`log.origin = after_span`).
- The bodies carry variable tokens (`cache miss key=user:123`, `inserted 649 rows into analytics.events_buffer in 2 ms`, `GET /v1/events 200 in 35 ms`, ...).
- `LogAttributes`: `code.function`, `code.lineno`, `log.origin`, `http.route` / `http.request.method` / `http.response.status_code` for HTTP spans, and `exception.type` / `exception.message` / `exception.stacktrace` on ERROR records.
- `ResourceAttributes`: `service.name`, `service.version` (stable for each service), `host.name` (`<service>-0..2`), `deployment.environment.name`.

On the local volume with 2 billion spans, this is about 17 million records. The fixture inserts them in about 25 s.

The load is idempotent. The fixture keeps a complete earlier load (marked in the table comment). It rebuilds an interrupted load. `OTEL_FIXTURE_SIGNALS_FORCE=1` rebuilds logs and metrics, but it does not change the traces.

The table `otel_alt.logs_event` has the newer layout, with the column `EventName` and the index `idx_event_name`. It holds six fixed rows of 2026-09-12 (10:00:00 UTC, one row every 10 seconds). The host `events` of `tests/config/otel-hosts.hcl` reads it. Every other host reads a table without `EventName`. So one test run covers both table shapes.
