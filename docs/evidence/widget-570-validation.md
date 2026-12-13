# Widget 5.7.0 validation

Validated on 2026-12-13 using disposable PostgreSQL databases, Chromium and
isolated Asterisk/coturn containers. No production CRM account, provider trunk
or external telephone number was called.

- **560 Python tests pass**, including the actual Alembic chain, readiness for
  schema 0022, independent CRM mappings, prior widget requests without a delay,
  call protocol, provisioning and existing telephony workflows.
- The populated-database migration check preserves caller/contact/call history
  and existing queues. Upgrading a 0021 queue fills delay 0. Downgrading an open
  queue with a configured interval is rejected before deleting its settings.
- Delay tests cover successful and failed calls, no wait before the first call,
  repeated polling, pause/resume, increasing/reducing/disabling the interval,
  changing the interval while CRM is being read, strict validation and ownership.
  The second allocation check prevents a stale request bypassing a newly saved
  interval; it leaves the queue running with the same waiting item.
- **11 native telephony scenarios validated** with real WSS registration, TURN
  relay and bidirectional WebRTC/SRTP. Ten passed in the full native run; the
  same-tab navigation case passed in a focused run using the visible floating
  phone to hang up. The delay case asserts that the next attempt's creation is
  at least 4 seconds after the first attempt ended. The navigation case verifies
  one tab, no pagehide, a connected peer and increasing received RTP after routing
  back from the list to the source deal. The amoCRM SDK/router remains a fixture.
- `widget_notifications.cjs` passes for both CRM navigation APIs, incoming
  calls, persistent SIP/audio, cancellation and the 5.6.3 media regressions.
- `widget_dialer.cjs` passes for 10 sequential calls with maximum concurrency 1,
  same-tab contact/deal links, a visible countdown, interval changes during a
  conversation, filter reset, DOM replacement, a saved next-queue value and
  compact desktop/mobile bounds. Polling does not overwrite input in progress.
- Ruff for changed Python files, Node syntax checks, `git diff --check` and
  `scripts/build-amo-widget.py --check` pass. The archive matches shipped source.

The feature adds two queue columns and retains server-side allocation locks and
idempotency. It does not change Asterisk configuration or the worker's calling
mechanism. The real amoCRM deployment and live provider acceptance still require
installing the release on the intended VPS and replacing that account's ZIP.

UI fixture: [compact interval control](widget-570-delay.png).
