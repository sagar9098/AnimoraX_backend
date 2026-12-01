# AnimoraX API in Postman

Import [AnimoraX.postman_collection.json](AnimoraX.postman_collection.json) into
Postman. The collection follows the Django OpenAPI schema and includes public,
customer, seller, administrator, and licence-author endpoints.

## Connect to local Django

1. Configure the backend from `.env.example`, create the MySQL database and
   grant your local user access, then run `python manage.py migrate`.
2. Start Django with `python manage.py runserver 127.0.0.1:8000`.
3. In Postman, set `base_url` to `http://127.0.0.1:8000`. Use the Django
   origin with no trailing slash. Requests already include `/api/v1/`.
4. Send **Health and readiness → GET health/ready/**. A healthy response has
   HTTP 200 and `data.database` and `data.cache` both set to `ok`.
5. Set `email` and `password` as private values for a local test account. Send
   **Authentication → POST auth/login/**, then **GET auth/profile/**. Login
   stores the returned access and refresh tokens as collection variables.

Use the Django origin for Postman. The website’s Next.js proxy stores tokens in
HttpOnly cookies and removes them from login response bodies. Postman uses
bearer authentication directly with Django.

| Variable | Purpose |
| --- | --- |
| `base_url` | Django origin |
| `email`, `password` | Credentials for a local test account |
| `access_token` | Filled by login or refresh and inherited by protected requests |
| `refresh_token` | Used by Refresh and Logout. Refresh rotates this value. |
| `upload_token` | Signed token from a local media upload intent |

Keep credentials out of exported collections and shared environments. Leave
token values out of the environment so they do not override the collection’s
rotating values. Sign in with the role required by each workflow. For example,
seller routes expect a seller account, and user role management requires a
superuser.

## Try common workflows

| Workflow | Requests and inputs |
| --- | --- |
| Browse products | Send `GET products/`, copy a returned ID into `GET products/{id}/`, and enable query parameters such as search or ordering as needed. |
| Start a guest cart | Set **No Auth** on `POST cart/session/` and send it. Copy `data.guest_token` into the `X-Cart-Token` header on subsequent guest cart requests, also with **No Auth**. |
| Configure an international tax | Create a category with `POST admin/catalogue/tax-categories/` if needed. Pass its ID, a two-letter `country_code`, an optional `state`, and a rate to `POST admin/catalogue/tax-rules/`. The category must be assigned to the relevant catalogue category for product pricing. |
| Test checkout | Sign in as a customer, add an in-stock variant to the cart, and use an address accepted by a configured shipping method. Send `POST checkout/quotes/`. Pass the returned quote ID as `checkout_quote` and choose a fresh `idempotency_key` when sending `POST orders/`. Reuse the key only for retries of the same order. |
| Upload media | Send `POST uploads/` with the purpose, MIME type, filename, and file size in bytes. For local storage, copy the asset ID and signed token and send `POST uploads/{asset_id}/content/` with the file as multipart data. For remote storage, follow the returned URL, method, and headers before calling `POST uploads/{asset_id}/complete/`. |
| Refresh a session | Send `POST auth/token/refresh/` to update both token values. Send `POST auth/logout/` to revoke the refresh token and clear its local values. |

Path variables use example values. Select the actual IDs from list or creation
responses. Optional query parameters start disabled. Example request bodies are
generated from the schema and may need extra fields for the selected workflow.
Run write requests individually on a test database. A bulk collection run can
create, modify, or delete records.

Provider endpoints may require sandbox credentials, callbacks, or signatures.
Licence-author routes are registered only when the deployment serves that role.
For a licensed customer installation, configure the author’s public key and
licence URL before activating it in Admin.

## Read failures

| Response | What to check |
| --- | --- |
| 400 | Inspect `error.details` for validation errors or unmet workflow requirements. |
| 401 | Sign in again or refresh the access token. |
| 403 | Check the account role, resource ownership, or licence status. |
| 404 | Check the resource ID, role-specific route, and deployment configuration. |
| 429 | Wait for the rate limit to reset. |
| 500 or 503 | Check readiness, pending migrations, the configured database, and the Django log entry for the request. |

Successful JSON responses usually expose the payload in `data`. Paginated
responses put records in `data.results`. Downloads can return binary content.

## Regenerate after API changes

From the backend directory, with the virtual environment active:

```powershell
$previousLicenceRole = $env:LICENSE_SERVER_ROLE
$env:LICENSE_SERVER_ROLE = 'author'
try {
    python manage.py spectacular --format openapi-json --file "$env:TEMP/animorax-openapi.json"
    if ($LASTEXITCODE -eq 0) {
        python ops/generate_postman_collection.py "$env:TEMP/animorax-openapi.json" docs/AnimoraX.postman_collection.json
    }
} finally {
    $env:LICENSE_SERVER_ROLE = $previousLicenceRole
}
```

The role applies to schema export in this shell and includes the author-only
routes in the collection. It does not change a running server.

## Marketplace business tools

The collection now includes database-backed business configuration, wallets,
funding, rewards, comparison, store follows, restock alerts, conversations, CMS,
withdrawals, POS, digital downloads, offline payment review, reports, AI and
Google sign-in endpoints. See [MARKETPLACE.md](MARKETPLACE.md) for setup and
external-provider verification requirements. Generated collection: 631 requests.
