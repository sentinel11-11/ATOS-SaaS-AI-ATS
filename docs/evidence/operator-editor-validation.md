# Operator editor input stalls

The operator draft used to live in `Settings`. Filling the four text fields
rendered the AMD/provider settings 43 extra times (45 renders versus 2 before
typing). The regression test fails on revision `5086e74`. A Chromium stress run
on that revision timed out while entering the password.

The editor now owns its draft and save state. It renders in a body portal with
a dim backdrop, avoiding another backdrop blur over the full settings page.
Saving locks the form and rejects duplicate submissions. A failed save keeps the
draft and displays the server error. A successful save reloads only the user
directory, preserving unsaved provider edits. Updating an existing operator
still permits an empty password and preserves its provider login.

Validation on 2026-12-10:

- 104 frontend tests pass, including the keystroke render regression, validation,
  error/retry, duplicate submission, edit/reopen, and settings preservation.
- TypeScript and the production Vite build pass.
- 23 PostgreSQL-backed tests pass for browser provisioning, operator reassignment,
  and independent CRM account bindings.
- `operator_editor.cjs` passes against both Vite development and production
  servers in real headless Chromium at 4x CPU slowdown, with 100 synthetic ATS
  operators and 1,000 synthetic CRM employees. Typing sends no settings API
  requests. Saving sends exactly one request and updates the list. There are no
  JavaScript errors. Browser API responses are fixtures; actual browser-device
  creation is covered by the separate PostgreSQL tests.

The production run's measurements and screenshot are stored next to this file.
Typing time includes browser automation; it is not a guaranteed latency target.

To repeat the browser check after `npm --prefix frontend run build`, serve the
build on a free local port, then run:

```bash
cd tests/native
npm ci
cd ../..
ATS_EDITOR_TEST_ORIGIN=http://127.0.0.1:3301 \
  ATS_EDITOR_REPORT=/tmp/operator-editor-validation.json \
  node tests/native/operator_editor.cjs
```

This changes the ATS web interface. The amoCRM widget remains version 5.6.2.
