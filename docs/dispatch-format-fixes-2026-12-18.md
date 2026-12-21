# Dispatch and format-suffix failure fixes — 18 December 2026

## Exact causes

1. DRF's router passes `format` for `.json` action URLs. Segment customer/preview
   actions and seller customer lookup did not accept that keyword, causing TypeError
   and HTTP 500. Related newly-added campaign approve/pause/multi-channel actions had
   the same signature risk for POST requests. These actions now accept router kwargs;
   their permissions, scoping, input contracts and response envelopes are unchanged.
2. The notification regression failed on channel `push` with
   `push_disabled_by_admin`. The legacy test configured a generic push bridge, whereas
   the current implementation requires administrator-enabled Firebase/FCM and a registered
   device. The test now configures those prerequisites, mocks only OAuth/FCM network
   boundaries, and verifies the actual FCM payload and sent receipt. Runtime push-OFF
   behavior was retained and has a dedicated test proving neither FCM nor the legacy
   bridge is called while disabled. This is not a claim of live handset delivery.
3. The prior licence-state failure happened only inside the temporary licence-off mock
   process due to an imported function reference. It required no licensing source change.
   Normal enforcement remains registered and enabled; normal licensing tests were rerun.

## Validation

- Six new format/action and push-OFF tests passed.
- Signed-test-licence regression batch: 19 passed (route audit, notification flows,
  FCM/OAuth/retry checks and new regressions). Licence enforcement remained enabled.
- Route audit: 1046 registered routes, 4246 requests, zero server errors after the fix.
- Normal licence regression: 25 passed; Django system/migration-drift checks and scoped Ruff passed.
- Test evidence: `tmp/fixed-dispatch-format.xml`, `tmp/fixed-dispatch-format.log` and
  `qa/chromium/reports/security/endpoint-summary.json`.
- Licensing source/settings were not edited, and no production configuration or provider
  message was sent. No commit/push was performed for this fix.

This scope addresses the three failures from the temporary licence-off run. Previously
reported duplicate campaign submission, currency-admin page size, responsive and locale
findings are separate and are not claimed fixed here.
