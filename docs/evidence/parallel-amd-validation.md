# Parallel AMD validation

Validated on 2026-12-14 from base `8f81cb2` using disposable PostgreSQL,
Ubuntu 24.04 Asterisk 20.6.0, Chromium and isolated coturn. All SIP destinations
and RTP sources were fixtures. No production account or carrier was called.

## Behavior

The answered customer channel starts an asynchronous Local observer and returns
to Dial. `ChanSpy` takes receive audio from that customer's exact Uniqueid;
the other Local half runs AMD. Its result and hangup do not end the real call,
release the operator or replace the call outcome. No additional external SIP
call is originated. Both Local halves have an absolute lifetime limit.

`Answer(0,i)` avoids the internal Local leg's normal media wait, which could
otherwise miss a short greeting. The full conversation recorder remains on
the original customer channel, independently of the observer's lifetime.

## Real telephony checks

- **10 native AMD tests passed** in 133.77 seconds. These cover a short greeting,
  long greeting, inconclusive audio, customer hangup, a silent customer, a full
  five-second analysis, missing AMD/ChanSpy/Originate applications and the
  standard outbound path.
- In the five-second case the result arrived more than four seconds after the
  real bridge was created. First customer audio reached the operator **17.058 ms**
  after the fixture sent its SIP answer. Other voiced fixtures measured
  6.167–78.664 ms. These are local integration measurements, not WAN guarantees.
- A silent customer with a continuously speaking operator produced
  `INITIALSILENCE`; operator audio was not used to classify the customer.
- Missing observer applications left the real conversation usable. All actual
  operator/customer calls finished and released the operator. CoreShowChannels
  confirmed no remaining conversation or observer channels.
- Enabled recordings outlived the short AMD check; disabled recordings created
  no WAV. Missing recording support did not prevent the final callback event.
- **14 native browser tests passed** in 369.81 seconds, including real WSS,
  TURN relay, bidirectional WebRTC/SRTP, two simultaneous browser sessions,
  sequential calls, queue delay, same-tab navigation and incoming returns.
  Three cases explicitly enable parallel AMD: a single call, simultaneous
  calls and a two-call queue. Each real bridge precedes the final AMD result;
  all observer channels are gone at completion.

## Interface and static checks

- All **581 Python tests passed** in 194.47 seconds, including the complete
  migration chain, call reconciliation, tenant scoping, queue behavior, caller
  pool routing and old AMD-event compatibility. Parallel observer identity,
  duplicate results and independent standard-call completion are covered.
- All **104 frontend tests passed**. The production frontend build passed with
  its existing non-blocking bundle-size notice. The settings explanation now
  describes the analysis window independently of conversation setup.
- Ruff for changed Python files and `git diff --check` passed.
- `scripts/build-amo-widget.py --check` confirmed the unchanged 5.7.0 archive
  matches the shipped widget source.

## Compatibility and deployment

The schema remains `0022`; no migration is introduced. Widget 5.7.0 source and
archive are unchanged. Existing settings, opt-in behavior and probabilistic
classification are retained. Historical and old-dialplan AMI observations are
still supported, while a parallel observer hangup cannot be interpreted as a
legacy customer hangup before connection.

Installer tests exercise exact published callback V3–V6 upgrades, private
backups, idempotency and preservation of unrelated contexts. Active channels,
unknown callback modifications and missing required applications prevent
installation. New customer installation uses the same published dialplan.

Install both the backend handler and dialplan V7 following
[the deployment instructions](../ASTERISK_AMD_RU.md). Production deployment and
real-carrier acceptance were not performed. Classification accuracy on actual
Russian speech was not measured; these tests verify media flow and call
lifecycle.
