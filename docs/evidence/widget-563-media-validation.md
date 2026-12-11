# Widget 5.6.3 browser media validation

Validated on 2026-12-11 in isolated local test services. No production CRM,
provider trunk or external telephone number was called.

## Reproduced defect

The widget retained the ICE/TURN configuration fetched during SIP registration.
Coturn REST credentials expire after `callback_max_seconds + 300` seconds, while
a registered SIP user agent can remain alive much longer. Registration therefore
does not prove that the cached credentials can create a new media connection.

The new `expired-turn` native case supplies the first configuration response with
a correctly signed but expired REST username. It preserves valid SIP credentials
and requires real TURN relay over TCP. Against the previous widget the browser
registered, the API accepted the invitation, and the test timed out without an
established conversation. With the fix, the same case fetches fresh configuration
before answering and completes a call with bidirectional audio.

This establishes a widget defect and its correction. It does not by itself prove
the cause of a particular production `NOANSWER`/Asterisk cause 19 event; that needs
the matching session and SIP/TURN logs from the server hosting that call.

## Results

- All 9 cases in `tests/native/widget_browser.py` pass with real Chromium,
  Ubuntu Asterisk 20.6.0, PostgreSQL, WSS/SIP and coturn. They cover unregistered
  endpoint rejection before originate, a call to oneself, another responsible
  manager, concurrent sessions, participant closure, ringback-to-voice, sequential
  calls, an incoming return call and the expired TURN configuration.
- `node tests/native/widget_notifications.cjs` passes. It verifies fresh ICE on
  subsequent answers without restarting SIP, microphone release on refresh
  failure, explicit retry, cancellation during a delayed refresh, visible invite
  rejection, and no outgoing request before SIP registration. A failed SIP
  preflight also allows a fresh attempt. Existing audio and SPA checks pass.
- `node tests/native/widget_dialer.cjs` passes: 10 sequential calls, maximum
  concurrency 1, pause/resume, filters and navigation.
- 109 tests pass in `tests/test_widget_protocol.py`, `tests/test_widget_dialer.py`
  and `tests/test_widget_mapping_compatibility.py`, including signed session
  isolation, independent account mappings, media gating and request idempotency.
- Ruff for the modified Python test and Node syntax checking pass.
- `scripts/build-amo-widget.py --check` verifies that the versioned ZIP matches
  all shipped source files.

Only the widget changes at runtime. The existing server API and database schema
are used. Each installation retains its own server URL and signed identities;
no customer hostname, account, endpoint or operator ID is embedded in the fix.
