# EasyPost and Shippo native adapters

These are separate adapter keys; existing HTTP bridge accounts retain their original behavior and configuration.

| Setting | EasyPost | Shippo |
| --- | --- | --- |
| Adapter key | `easypost_native` | `shippo_native` |
| API | `https://api.easypost.com/v2/` | `https://api.goshippo.com/`, API version `2018-02-08` |
| Credential environment variable value | Plain API key | Plain API token |
| Native operations | Rates, postage purchase/PDF label, tracking, postage refund | Rates, postage purchase/PDF label, tracking, postage refund |
| COD | Not enabled | Not enabled |
| Return-service allowlist | `return_services: ["Carrier:Service"]` | `return_services: ["service_level_token"]` |

Configure optional `carrier_accounts` to restrict eligible account carriers. Reverse labels require a nonempty `return_services` allowlist because carrier return support differs. EasyPost return labels use the documented original outbound addresses with `is_return`; Shippo uses actual return direction with `extra.is_return`.

International shipments require actual item customs data. Configure `customs_signer` and `customs_certify: true`; Shippo additionally requires an appropriate merchant `eel_pfc`. Do not invent exemption codes or signatures. The merchant remains responsible for declaration correctness and country-specific regulatory fields.

Postage purchase and refunds can be asynchronous. Pending/rejected responses are not reported as confirmed cancellation. A saved booking journal prevents blind postage repurchase or switching carriers after an uncertain purchase. Unknown external results require reconciliation if an exact existing transaction cannot be recovered.

## Tracking callbacks

Set each account's webhook secret environment variable; register the actual callback URL with the provider.

- EasyPost: v2 HMAC headers `X-Timestamp`, `X-Path`, `X-Hmac-Signature-V2`; the signed path must match the actual request path. Freshness and signature are checked with the configured secret.
- Shippo: `Shippo-Auth-Signature` timestamped HMAC. This webhook-security feature must be enabled with Shippo; a generic bridge HMAC is not a substitute.
- Native tracking payloads are normalized into the existing owned-shipment tracking workflow. Unmapped carrier statuses are ignored instead of invented.

Sources: [EasyPost shipments](https://docs.easypost.com/docs/shipments), [EasyPost webhook guide](https://docs.easypost.com/guides/webhooks-guide), [Shippo workflow](https://docs.goshippo.com/guides/choose-your-api-workflow), [Shippo webhook security](https://docs.goshippo.com/tracking/webhook-security).

No live postage, refund or webhook delivery has been performed. Merchant sandbox acceptance remains required.
