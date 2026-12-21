# Australia Post native domestic adapter

Adapter key: `australia_post_native`. Uses Shipping and Tracking v1 with official production host `https://digitalapi.auspost.com.au/shipping/v1/`. `sandbox: true` selects the official `/test/shipping/v1/` test bed; the test bed uses stubbed contract data and is not live carrier certification.

Store credentials as backend environment JSON:

```json
{"api_key":"YOUR_KEY","password":"YOUR_PASSWORD","account_number":"0001234567"}
```

This adapter requires a ten-digit Australia Post account number. StarTrack's eight-digit accounts are not enabled. Configure the actual `product_id` from your account in carrier configuration; no demonstration product is silently substituted.

Implemented native operations:

- Account validation, rejecting expired or credit-blocked accounts.
- Shipment pricing in AUD for a domestic Australia metric parcel.
- Order creation including shipment and `CHARGE_TO_ACCOUNT` manifestation.
- Real article tracking reference and PDF label generation/status polling.
- Tracking polling with matching article ID and the carrier event's actual timestamp.

Only one parcel per internal shipment is supported. State abbreviations must be valid Australian state codes. COD, reverse pickup and international shipments are not enabled by this adapter.

The booking journal is saved before manifestation. If that POST has an uncertain outcome, merchant reconciliation is required rather than recreating another charge-account order. Label generation can resume against its saved request ID. Pending labels do not become fake ready shipments.

The documented delete-shipment operation only deletes **unmanifested** shipments. Since this adapter manifests orders, cancellation returns `manifested_shipment_void_requires_carrier_support`; it does not misreport an unmanifested delete as a postage refund. Arrange void/refund handling with the carrier.

Tracking uses authenticated polling, not generic bridge webhooks. The official Track Items documentation specifies a limit of ten requests per minute; deployments must schedule polling within the carrier's account limits. Tests do not exercise live quota behavior.

Merchant onboarding includes Australia Post technical validation of generated labels and order summaries. No live booking, charge, label acceptance or tracking request has been executed by this implementation task.

Sources: [account validation](https://developers.auspost.com.au/content/apis/shipping-and-tracking/info/api-resources/check-account.html), [pricing](https://developers.auspost.com.au/content/apis/shipping-and-tracking/reference-get-shipment-price.html), [manifestation](https://developers.auspost.com.au/content/apis/shipping-and-tracking/reference-create-order-including-shipments.html), [labels](https://developers.auspost.com.au/content/apis/shipping-and-tracking/reference-create-labels.html), [tracking](https://developers.auspost.com.au/content/apis/shipping-and-tracking/reference-track-items.html), [deletion limits](https://developers.auspost.com.au/apis/shipping-and-tracking/reference/delete-shipment).
