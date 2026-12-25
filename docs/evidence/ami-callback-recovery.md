# AMI event deadlock and ambiguous callback recovery

Base revision: `50f8efc`. This change affects the Python server; widget 5.11.0,
database schema, dialplan, SIP accounts and allocation limits are unchanged.

## Observed failure chain

The production journal showed an uncaught PostgreSQL `DeadlockDetected` from
`Worker.ami_event()` while inserting a Hangup observation into `inbox`. The
foreign-key check waited for `tenants`, after the handler had locked an Attempt.
Allocation and callback handlers acquire Tenant before Attempt. The exception
escaped `AMI._read`, stopping the response reader. An in-flight callback was
recorded as `unknown / provider_delivery_unknown`, without an automatic control
job. Later watchdog processing changed its reason to `callback_evidence_missing`
without releasing its operator.

The reported orphan was reconciled on the VPS through the existing management
helper. The supplied output confirmed a terminal attempt, a free operator and
zero Asterisk channels. This repository change was not deployed to production
from the development environment.

## Regression evidence

- Against the isolated base source, the new PostgreSQL concurrency regression
  fails for both Hangup and ATSCall UserEvent. An allocation transaction holds
  Tenant; the AMI transaction owns Attempt while waiting for Tenant's FK lock,
  preventing the allocator from acquiring its own Attempt row. Result:
  **2 failed, 4 deselected, 5.60 s**. With the new order both scenarios pass.
- Before adding automatic recovery, the two new ambiguous-delivery regressions
  failed because neither mobile nor browser callbacks had a control job.
  With the fix, both schedule a read-only reconciliation without another
  Originate or a user-cancellation flag.
- PostgreSQL raises actual SQLSTATE `40P01` and `40001` inside event transactions.
  The failed INSERT rolls back, bounded retry persists one observation, and
  duplicates remain idempotent. Non-retryable errors get one attempt; recurring
  transient errors stop after three. Private error text is absent from logs.
- A real socket sends an event whose handler raises, then a correlated AMI
  response and a second event. The response and event still arrive, the reader
  stays alive, and raw frame/exception values are not logged.
- Inbox processing also acquires Tenant before Inbox and Attempt, deferring
  busy tenants with `SKIP LOCKED`; a real concurrent allocation regression
  verifies pending events remain available and are processed after release.
  Manual resolve, hangup and stale reconciliation acquire Tenant first too.
- Recovery preserves live channels, pending dispatches, incomplete snapshots,
  existing control leases/backoff and another operator's channels. Mature,
  absent callbacks release resources through the existing finalization path.
  Watchdog backfills orphaned jobs without starving them behind 100 already
  scheduled callbacks. Standard calls and other providers are excluded.

## Validation

Full backend validation: **697 passed, 565.98 s**. Earlier focused validation:
**156 passed, 172.34 s** across adapters, event recovery, callback reconciliation,
Multicom completion, workspace integration, mobile callbacks and AMD. Additional
Inbox/allocation validation: **69 passed, 36.56 s**. The full suite includes the
final Inbox lock order and bounded-backfill regressions.

Native `parallel-amd-bulk-browser`: **1 passed, 16 deselected, 48.16 s**.
This uses the shipped widget, signed API, PostgreSQL, workers, real Chromium,
WSS registration, Asterisk, TURN and bidirectional WebRTC/SRTP. Two sequential
calls complete through the queue, parallel AMD completes, and resources are
released. CRM/SDK and the external SIP peer are fixtures; no customer account
or real carrier destination was called.

The known FastAPI/Starlette `httpx` deprecation warning is unrelated to these
changes. Ruff and whitespace validation pass.

## Reproduction

Use a disposable PostgreSQL database whose name begins with `ats_test`, the dev
Python dependencies and, for the native scenario, Docker, Chromium and the
dependencies in `tests/native`. Database suites must run sequentially because
their fixtures clear test tables.

```bash
ATS_TEST_DATABASE_URL="$TEST_DATABASE_URL" PYTHONPATH=src:tests \
  .venv/bin/python -m pytest tests
ATS_TEST_DATABASE_URL="$TEST_DATABASE_URL" PYTHONPATH=src:tests:tests/native \
  .venv/bin/python -m pytest tests/native/widget_browser.py -k parallel-amd-bulk
.venv/bin/ruff check src tests scripts migrations
git diff --check
```

Operational procedure: [AMI/callback recovery](../AMI_CALLBACK_RECOVERY_RU.md).
