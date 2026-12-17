# SMS setup and campaign administration

Open **Admin > SMS setup** (`/admin/sms`). Choose Twilio or a compatible custom HTTPS
bridge, enter the required details, enable and save. Twilio uses Account SID, Auth
Token and either a sender number with country code or Messaging Service SID.
Credentials are encrypted in the database, never returned to the browser; blank token
input preserves the saved token. Keep Django SECRET_KEY stable; re-enter tokens after
rotating it. Only unrestricted administrators can manage provider credentials or send tests.

**Verify Twilio account** checks the saved account without sending an SMS. The test
form sends a real SMS only after explicit recipient-consent confirmation; provider
charges may apply. Trial accounts require verified recipients. An accepted message ID
does not prove handset delivery. Delivery callbacks/read receipts are not implemented.
The sender and any country-specific registration must be configured with the provider.

The custom bridge receives `{recipient,subject,body,context}` JSON over public HTTPS,
with a server-held Bearer token. It must return `{"message_id":"provider-id"}` on success.
Private destinations and redirects are rejected by the existing egress controls.
Use the test form to check a bridge; the account verification button is Twilio-only.

Admin > Customer campaigns supports individual customer search, reusable filtered
segments, scheduled multi-channel campaigns, preference categories and channel selection
(WhatsApp/SMS/push/in-app/email). Provider setup links and the existing campaign
management/pause screen are linked from that page. Customer opt-outs are checked again
before delivery. Pausing a campaign suppresses queued messages that have not been sent.
Once SMS admin configuration exists it overrides the legacy environment bridge, even
when switched off. Existing unsaved environment integrations otherwise remain available.

Deployment: apply engagement.0009_smssettings and marketplace.0045_currencyconversionsettings_encrypted_token,
along with previous pending migrations, and restart the backend/workers. Hosting must
run `python manage.py run_scheduled_jobs` periodically for scheduled campaigns and
two-hour currency refresh; provider settings do not launch a worker inside web requests.
No live provider message was sent in development.

Verification: 56 focused backend tests and 7 frontend component tests passed. Production
build, scoped lint, migration drift and Django system checks passed. A signed local QA
browser session loaded SMS, WhatsApp and currency setup at 390/768/1440 px with no page
horizontal overflow or JavaScript exceptions. No provider verification/send button was
clicked. Evidence: `tmp/notification-setup-qa/result.json` and screenshots. The new
migrations were applied to disposable local QA/test databases only, not production.

Currency conversion remains managed at `/admin/currency-conversion`: manual JSON,
individual rates via the linked currency tool, free Frankfurter refresh and compatible
paid HTTPS bridge. Paid access tokens can now be entered in the form and stored
encrypted; the environment-variable field remains an optional alternative. Blank tokens
preserve the saved value. The paid bridge must return `{base,rates}` JSON, as documented
in `campaigns-currency-2026-12-17.md`; this is not a universal adapter for arbitrary APIs.
Disabling conversion hides public display currencies and prevents new alternate currency
quotes. It does not rewrite existing order snapshots. Native app currency selection is
not added by this change.

Twilio request contract: https://www.twilio.com/docs/messaging/api/message-resource
