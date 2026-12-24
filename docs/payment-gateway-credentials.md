# Payment gateway credentials

Admin > Payments accepts actual gateway credentials in masked fields. Save payment provider encrypts the values in the database. Responses expose only configured/missing status, never saved secrets. Blank inputs preserve existing values; a non-empty value replaces that credential. Existing server environment references remain supported under Advanced gateway options. Saved values take precedence over environment values.

For bKash enter App Key, App Secret, Username and Password in their separate fields. An update may leave unchanged saved fields blank.

For Razorpay and Flutterwave, Generate webhook secret fills the credential field but does not save it until Save payment provider is clicked. Copy the same secret to the gateway. PayPal requires its gateway-issued Webhook ID; Stripe requires its endpoint signing secret. Configure webhook events and URL as shown in the setup card. Configured means credentials are present; it does not prove a real transaction or webhook has been verified.

Apply backend migration 0013_paymentprovider_encrypted_credentials before deploying the corresponding frontend. Existing provider records and environment settings are retained.

Credential encryption is bound to the existing Django SECRET_KEY. Keep that key stable and securely preserve it with deployment configuration during backup/restore or server moves. Database exports contain ciphertext, not plaintext gateway secrets. Changing SECRET_KEY without migrating encrypted values makes them unreadable. Do not put secret keys into source control or public documentation.

Live gateway payment, refund and webhook delivery still require verification with the merchant account and credentials.

## Currency support at checkout

Country support and payment currency support are checked separately. If the store uses USD and a gateway accepts INR, the buyer must enable currency conversion and an active USD-to-INR rate with online checkout enabled and two decimal places. Selecting the gateway then chooses INR, and the backend converts the quote with the configured rate and stores the original base pricing and rate snapshot. The quote, not the browser, determines the amount charged.

When conversion is off, a matching checkout rate is missing, or the rate is not enabled for online checkout, that gateway remains visible but disabled with a currency-not-supported explanation. Gateways accepting the store base currency remain available without conversion. Guest and signed-in checkout use the same eligibility rules.
