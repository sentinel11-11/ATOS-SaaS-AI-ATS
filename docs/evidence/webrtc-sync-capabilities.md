# WebRTC synchronization capability regression

The production systemd probe ran Python as UID/GID 0 with NoNewPrivileges=1,
CapBnd=000001ffffffffff and CapPrm/CapEff=000001ffffffff7f. CAP_SETUID (bit 7)
was missing from the permitted/effective sets. Setting supplementary groups and
the primary GID succeeded; dropping the UID failed with EPERM. The same probe
with AmbientCapabilities=CAP_SETUID CAP_SETGID successfully started a child as
the system's ats-beta account.

The shared synchronization unit now explicitly retains those two capabilities.
Root installation and existing restrictions remain in effect. The SQL exporter
still drops to the automatically provisioned ats-beta account. No numeric
UID/GID, customer hostname, CRM binding or credential is embedded in the unit.

Validation on 2026-12-10:

- 57 tests pass for first installation, repeated installation, failed-service
  recovery, device provisioning, customer setup, updater recovery and independent
  CRM mappings. Ruff passes for the changed Python sources.
- The native Linux regression permits CAP_SETUID in the bounding set but removes
  it from the permitted/effective sets under NoNewPrivileges. Without the unit's ambient capability
  setting, the real child exporter fails with PermissionError/EPERM.
- With the unit's setting, the same native test passes against PostgreSQL with a
  read-only root filesystem. The child has the ats-beta UID and zero effective,
  permitted and ambient capabilities. Two exports preserve all 8 device secrets.
- The native Ubuntu Asterisk 20.6.0 test also passes: adding an operator loads its
  endpoints, SIP digest registration succeeds, and an existing Local-channel call
  survives synchronization. Unchanged devices are preserved.

Both native checks use isolated containers with no external network. The actual
transient systemd capability probe was confirmed on the customer VPS. After
installing the permanent unit, verify an active timer and a successful service
result on each existing server.
