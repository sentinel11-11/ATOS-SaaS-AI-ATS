# Movable widget 5.7.1 validation

Validated on 2026-12-16 from base `cf21604`. CRM SDK/API responses and telephone
destinations were fixtures. No production CRM account or carrier was contacted.

- **104 frontend tests passed** across 16 files. Existing widget call controls,
  notification handling, navigation, TURN refresh and settings remain covered.
- `widget_drag.cjs` passed in real Chromium: mouse and touch pointer capture,
  click versus drag separation, all viewport edges, expanded phone and dialer,
  CRM body replacement, persisted placement after page reload, a 390 × 450
  viewport, keyboard movement/reset, touch cancellation and blocked storage.
- A focused **real Asterisk/WebRTC test passed** in 20.25 seconds. The phone
  moved during a connected call while inbound RTP continued increasing and the
  peer connection stayed connected. The moved window's hangup control ended
  both legs and released the operator. Media used WSS, TURN relay and SRTP.
- Node syntax checks, Ruff for the modified native harness and `git diff --check`
  passed. The reproducible ZIP is checked against manifest, script, styles,
  images and pinned JsSIP bundle.
- Existing Chromium notification/navigation/audio checks passed. The dialer
  fixture completed ten sequential calls, pause/resume, mixed pipelines and
  navigation with maximum concurrency one and one SIP user agent.

Placement stores only numeric coordinates in browser localStorage. Drag handlers
operate on the phone header, with pointer capture and a movement threshold.
ResizeObserver keeps expanded or changed content inside the viewport. The window
is independent of the SIP session; moving it does not recreate its media elements
or change call state. The API and database schema remain unchanged.

Production deployment was not performed. Actual amoCRM installation requires
replacing the existing integration's ZIP and reloading its open pages.

Fixture screenshot: [phone moved to the left](widget-571-movable.png).
