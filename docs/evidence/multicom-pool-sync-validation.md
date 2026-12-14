# Standalone Multicom pool endpoint repair

Validated on 2026-12-14 without production access or external telephone calls.

- 7 standalone tests pass: transport/auth reference rendering, empty CLI fields,
  tenant-scoped approved-pool query, active-call rejection, preserving an old
  endpoint while adding a missing one, repeat without changes, failed-load
  rollback, and a call becoming active before configuration application.
- 2 native tests pass against Ubuntu Asterisk 20.6.0 using separate containers
  with `--network none`: one with a UDP reference trunk, one with TCP.
  Each starts with one existing alias and two missing aliases. The real parser
  loads the added endpoints with the correct caller IDs and auth reference.
  The original configuration remains a prefix of the updated main file; a
  second invocation creates no more files and leaves that file unchanged.
- Native checks use an explicit synthetic approved-number file; the tenant SQL
  selection is covered separately by the unit test and reads no credentials.
- Reload uses the actual `module reload res_pjsip.so` command, independent of
  CLI aliases. Post-reload verification allows asynchronous configuration load.
- The utility uses the Python standard library and does not import the deployed
  application. Fetching the one file with `git show` leaves the running checkout
  and database schema unchanged. Existing UI/telephony code is unmodified.

Ruff and `git diff --check` pass. A live call and registration check remain
deployment acceptance steps after applying on the intended VPS.
