# Inbound recovery and updater guard validation

Base revision: `8ca14cc`. **15 focused tests passed in 8.76 seconds**, using
disposable PostgreSQL, a loopback AMI fixture and an isolated updater container.
No production connection or real telephone call was made.

- Inspection leaves the incoming record, operator, reservation and outbox alone.
- Applying closes only a stale ringing record after two complete empty AMI
  snapshots. History stays present, duration remains zero and the normal inbound
  path emits its CRM result and audit. Repeating the operation is idempotent.
- Live channels, incomplete snapshots, a recent record, recorded answer,
  concurrent event and wrong tenant all prevent mutation.
- Unrelated incoming calls are preserved; another reservation keeps its operator
  busy. Missing or previously released callback rows are supported.
- The actual CLI was exercised in inspection and apply modes with the AMI
  fixture. No credentials appeared in its output.
- The updater fixture uses real PostgreSQL and Unix permissions, with controlled
  service/dependency/PBX CLI stubs. It checks legacy schemas without incoming
  tables, outgoing calls, all active inbound states, active reservations, and
  nonzero/unknown/failed PBX channel checks. These stop before API/workers are
  shut down and restore the scheduler. Idle upgrades and previous recovery
  scenarios continue to pass.
- Bash syntax, changed-file Ruff and `git diff --check` passed.

The guard checks the current state; new incoming calls can still arrive after a
successful check. Apply updates during a quiet period. The script deliberately
requires an entirely idle PBX and does not issue Hangup or restart Asterisk.
