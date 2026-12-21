# Easyship native adapter

Adapter key: `easyship_native`. Uses the official public API `2024-09` at `https://public-api.easyship.com/2024-09/` with a bearer token stored in the selected backend credential environment variable.

Required merchant scopes include `public.shipment:read`, `public.shipment:write`, `public.rate:read`, and `public.label:write`. The rates scope may require enabling advanced access. Use merchant-issued sandbox/test credentials for acceptance tests; no test-mode success is fabricated locally.

The adapter implements native rate requests, a fixed selected courier service, synchronous label purchase, an actual carrier label URL/tracking number, cancellation with confirmation, and authenticated tracking polling. It requires one metric parcel, full contact addresses including phone/email, positive integer quantities, actual unit values/currency and HS codes. Missing item classification is not replaced with a made-up category.

Shipment creation carries the internal shipment reference in `metadata.animorax_shipment_id` and `order_data.platform_order_number`. After an uncertain POST, the adapter searches for the exact existing reference before continuing. It does not blindly repurchase labels. A response with a pending, absent or failed label does not become a successful ready shipment; the saved shipment is polled again on retry. Cases with no exact match require merchant reconciliation.

Cancellation is limited to the documented label and pre-transit states. A success message alone is followed by an authenticated read confirming `shipment_state: cancelled`. In-transit shipments cannot be cancelled through this adapter.

COD and reverse pickup are not enabled in the administrator-created account capabilities. This adapter uses authenticated tracking polling; native webhook ingestion is not implemented and is explicitly rejected. Existing generic bridge accounts remain separate.

Sources: [rates](https://developers.easyship.com/reference/rates_request), [create shipment](https://developers.easyship.com/reference/shipments_create), [get shipment](https://developers.easyship.com/reference/shipments_show), [list shipments](https://developers.easyship.com/reference/shipments_index), [cancel shipment](https://developers.easyship.com/reference/shipments_cancel).

Validation uses mocked transport responses. No merchant booking, postage charge, cancellation or live delivery has been performed.
