# AMD 2.0 shadow validation

Local development environment with disposable PostgreSQL databases, the existing Asterisk 20 container, a loopback SIP peer, Chromium and TURN. No production account, trunk or live destination was used. All audio in the tests is synthetic.

## Reproduction

Use the repository's dev environment and a disposable ATS_TEST_DATABASE_URL whose database name starts with ats_test. The database fixture deletes test data. Run tests sharing a database sequentially.

```bash
export PYTHONPATH=src:tests:tests/native
.venv/bin/python -m pytest tests/test_amd2.py tests/test_call_analytics.py tests/test_amd.py tests/test_personal_call_visibility.py
.venv/bin/python -m pytest tests/native/widget_browser.py tests/native/amd_smoke.py -k 'parallel-amd-bulk or amd_smoke' -s
.venv/bin/ruff check src tests scripts migrations
npm --prefix frontend test
npm --prefix frontend run build
```

## Observations

- Two sequential calls through the shipped widget used different 500 and 1000 Hz customer tones and a 1700 Hz operator tone. Both mixed recordings contained both participants. RX contained the expected customer frequency, TX the microphone frequency. The excluded frequencies accounted for less than 1% of measured energy. The tests also check that the previous customer tone and local ringback do not leak into the mixed recording.
- In the silent customer fixture the classic result was MACHINE with initial silence. Version 2.0-r1 returned unknown with reason silence and zero detected customer speech over 4760 ms. No call outcome was rewritten.
- Native checks cover the missing AMD, Originate and ChanSpy modules, no extra tracks with recording disabled, the legacy recording path, terminal release and the timing of the parallel observer. The 700 ms first-audio test bound applies to the loopback fixture only.
- Signal tests cover ringback, busy tone, one-sided audio, interruption, a later conversation after an assistant, short clips and overlapping signals. ASR input and word timing were exercised with a fake recognizer. The optional Russian Vosk model was not run. Its official download endpoint returned HTTP 403 from the test environment.
- Database tests cover the per-tenant switch, failed disk/heartbeat checks, current-call rejection, review ownership, paired comparison, missing data, retries, automatic cleanup and exports. The initial backend run exposed seven spreadsheet compatibility failures. All seven passed after making extra columns opt-in. The original worksheet filter range stays unchanged for callers without include_amd2.
- Frontend tests and production build passed. Systemd syntax was checked in a user-mode fixture with a substituted Python executable. The tmpfiles rule was checked with a disposable root and --dry-run. Production service startup, deployment-specific permissions, throughput under simultaneous real calls and recognition accuracy remain pilot checks.

For rollout and rollback see [AMD2_RU.md](../AMD2_RU.md).
