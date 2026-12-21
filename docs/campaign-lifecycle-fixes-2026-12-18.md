# Campaign lifecycle fixes — 18 December 2026

- Paused/unapproved/inactive-seller campaigns keep queued notifications pending. The
  worker excludes held work so unrelated notifications are not starved. Resume does not
  re-send already sent messages. Customer preference opt-outs still become skipped.
- Dedicated unrestricted-admin resume endpoint supports started, approved, unfinished
  seller campaigns. Seller cannot resume, approve, reject or retry through admin routes.
- Scheduled jobs now retry transient network/429/5xx/push failures with exponential
  backoff (up to one hour) and the existing maximum attempts. Configuration/recipient
  errors are not automatically retried. Legacy transient failures without next-attempt
  timestamps are eligible once. Manual retries are bounded to 1000 rows and respect the
  same total-attempt limit; maxed-out failures remain visible for investigation.
- Queue completion (`queue_completed_at`) is separate from delivery completion
  (`completed_at`). Reconciliation only completes campaigns once no pending, processing
  or failed messages remain. Provider acceptance still means accepted, not handset delivery.
- Serializer delivery counts expose pending/processing/sent/failed/skipped totals. Seller
  and admin review screens show counts; admin offers resume/retry and reject-with-reason.
  Generic broadcast management also has a retry action and WhatsApp channel selection.
- Rejected request reasons are visible to sellers; editing resubmits for review and clears
  the old reason. Seller updates lock the campaign row before reading/validating content,
  preventing a stale pending edit overwriting concurrent approval.
- SMS content over 1600 and WhatsApp parameters over 1024 characters are rejected before
  scheduling. Approved provider templates and credentials remain buyer-supplied.

Apply engagement.0010_notification_next_attempt_at and marketplace.0047 before deploying
these changes, and restart the workers. The data migration separates previously recorded
queue completion from actual pending/failed delivery. Historical skipped notifications
cannot safely be inferred as paused versus opted-out and are not automatically resurrected.
No licensing enforcement change was made. No push performed.

Validation: 76 focused backend tests, 11 frontend tests, TypeScript, scoped ESLint/Ruff,
Django system checks, migration drift and production build passed. Evidence:
`tmp/campaign-fix-final.log`, `tmp/campaign-lifecycle-build.log`. Browser confirmation is
recorded separately in `tmp/campaign-lifecycle-browser.json` when complete.

Scope: fixes to the confirmed campaign lifecycle bugs plus rejection/count controls.
Provider delivery callbacks/read receipts, reusable seller segment management, automatic
price-monitoring triggers and direct arbitrary paid currency-provider integrations remain
separate features; this change does not claim they have been implemented. Previously
reported duplicate-submit, currency-list and layout/locale issues remain separate.
