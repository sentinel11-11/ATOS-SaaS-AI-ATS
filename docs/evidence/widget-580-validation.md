# Widget 5.8.0 and operator report validation

Validated on 2026-12-17 from base `1e1c93f`, using disposable PostgreSQL,
Chromium, isolated Asterisk and coturn. No production CRM account or carrier
was contacted. The schema remains 0022.

## Card status selection

- **51 dialer API tests passed**, covering current CRM metadata, all metadata
  pages, select/multiselect enums, distinct field IDs with identical labels,
  joint owner/pipeline/stage/custom-status filtering, newest-first pagination,
  provider-result rechecks, malformed or incomplete filters, removed fields and
  values, and selection while a queue is active. Unfiltered old requests retain
  their prior behavior.
- The Chromium dialer fixture passed with two status fields, switching values,
  a delayed response for the old value, filter reset and CRM body replacement.
  Ten sequential calls, queue ownership, pause/resume, a saved call interval,
  active-call preservation and compact mobile bounds remain covered.
- A real WebRTC queue test passed in **24.25 seconds**. The browser selected a
  custom card status through the signed API, queued two matching contacts and
  completed both calls sequentially with parallel AMD. WSS, TURN relay,
  bidirectional SRTP and final operator/channel cleanup were verified.
- The filter format follows the official amoCRM PHP SDK's custom-field filter:
  `filter[custom_fields_values][field_id][0]=enum_id`. The SDK source inspected
  was `amocrm/amocrm-api-php` at `a0072fe`; field definitions and options are
  read from the active account's lead custom-field endpoints.

## Operator report

- **19 analytics tests passed**, including a local `Rinat` label and a CRM
  `Ринат` label for one operator ID. Both directions, counters and durations
  combine into one row, and CSV/Excel contain the same single label.
- Separate operator IDs with equal names remain separate. An operator with
  only a Latin name remains present. No operator, call or history record is
  deleted or rewritten by report generation.

## Client and build

- The final complete backend run passed **600 tests in 169.20 seconds**, including
  migrations, call reconciliation, legacy widget requests, tenant isolation and
  both new behaviors.
- **104 frontend tests passed** across 16 files. The initial run had an
  intermittent player-mount assertion; the focused seven-test report suite
  and the full 104-test rerun passed without changing application playback.
- The production frontend build passed with the existing bundle-size notice.
- Node syntax, Ruff for changed Python files, `git diff --check` and the
  reproducible widget archive/source check passed.
- The first broad backend run preceded the frontend build, so an unrelated
  missing-contact check returned 405 without the optional static mount. After
  building the assets, all 20 operator-workflow checks passed.

Production deployment is pending. Apply the server update before replacing the
integration's ZIP; see [the installation instructions](../WIDGET_CARD_STATUS_RU.md).

Fixture screenshot: [custom card-status filter](widget-580-card-status.png).
