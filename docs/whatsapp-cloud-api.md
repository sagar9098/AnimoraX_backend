# WhatsApp Cloud API

## Admin setup (recommended)

Open **Admin > WhatsApp setup** (`/admin/whatsapp`). Enter Meta Phone Number ID,
server access token, exact approved template names and language codes. Select the
body parameter order matching each approved template. Enable and save, then use
**Verify Meta connection** and **Send test message** with an agreed test recipient.
The form preserves the saved token when blank; entering a new token replaces it.
Tokens are encrypted in the database using a key derived from Django SECRET_KEY and
never returned by the API. Keep SECRET_KEY stable; after rotation re-enter the token.
Only unrestricted admins can read/change these settings or send tests. Test/verify
actions are rate-limited to once per minute per admin.

Apply `python manage.py migrate` (engagement.0008_whatsappsettings) and deploy backend
and frontend together. No additional WhatsApp environment variables are required when
using the admin form. Once saved, admin configuration overrides the legacy environment
configuration, including when disabled. A configured hosting worker must run
`python manage.py run_scheduled_jobs` periodically for scheduled campaigns; the test
button sends immediately without a worker. Credentials/template approval remain supplied
by the buyer's own Meta account. This setup does not create or approve Meta templates.

## Legacy environment setup

Official Meta template-message adapter is available alongside the existing custom bridge.
Configure these backend environment variables through the hosting dashboard (never in frontend):

```text
WHATSAPP_PROVIDER=meta
WHATSAPP_PHONE_NUMBER_ID=<Meta business phone number ID>
WHATSAPP_GRAPH_VERSION=v27.0
NOTIFICATION_WHATSAPP_TOKEN_ENV_VAR=NOTIFICATION_WHATSAPP_TOKEN
NOTIFICATION_WHATSAPP_TOKEN=<server access token>
WHATSAPP_TEMPLATES_JSON={"recommendations":{"name":"approved_sale_template","language":"en_US","body_fields":["subject","body"]}}
```

The template must exist and be approved in your own WhatsApp Manager. Its body placeholders
must match `body_fields` in order. Supported values are `subject` and `body`; use an empty
list for templates without body parameters. Each parameter must be nonempty and at most
1024 characters. Media/header/button parameters are not implemented by this adapter.
Map additional preference categories (`orders`, `price_drop`, `back_in_stock`, `reviews`,
`support`, `general`) separately; optional `default` mapping is supported. No unmapped
template is sent. Customer phone numbers require country code; no country is guessed.

Restart the backend and run the configured scheduled notification worker after setup.
Use Admin > Customer campaigns, choose WhatsApp and opted-in customers/segments. Existing
preferences and paused-campaign checks run before delivery. Keep promotional consent enabled
only for customers who opted in. Provider errors are recorded as sanitized failure codes.

A successful API response records Meta's message ID as provider acceptance, not proof of
delivery/read. Delivery/read webhook tracking is not included. No live message was sent
during implementation; credentials and an authorized test recipient are required to verify
real sending. To retain a custom provider, use `WHATSAPP_PROVIDER=bridge` and the existing
`NOTIFICATION_WHATSAPP_ENDPOINT` configuration.

Reference: https://developers.facebook.com/documentation/business-messaging/whatsapp/overview
