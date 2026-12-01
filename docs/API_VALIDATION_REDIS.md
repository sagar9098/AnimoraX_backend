# Backend API validation and Redis caching

Validation runs in Django. Frontend checks remain for immediate user feedback;
they do not authorize actions or set prices. App serializers share strict input
validation: unknown JSON fields, non-finite floats, oversized strings and invalid
model fields are rejected. The JSON parser rejects duplicate object keys,
NaN/Infinity and excessive nesting. Query validation checks pagination, finite
prices/ranges, UUID filters, search lengths, booleans and repeated parameters.
Existing service ownership, stock, payment, amount/currency, OTP and state-machine
checks remain in place. Provider webhooks keep their provider-specific signature
and raw-body handling.

## Redis setup

Install `requirements/base.txt`, then:

```
docker compose -f compose.redis.yml up -d
```

Configure `REDIS_URL=redis://127.0.0.1:6379/1` in Django's environment. On Windows
without Docker/WSL, use a supported native Redis-compatible service such as
Memurai, or provide a remote Redis URL. Production startup rejects read caching
without a shared Redis URL. Local-memory fallback is for single-process development.
The repository does not silently substitute a fake server for a real Redis service.

Use a dedicated cache Redis instance with `noeviction` so refresh-lock keys cannot
be evicted while a leader is computing. Keep Redis private; use authentication/TLS
for remote services. `health/ready/` checks the cache connection.

## Refresh coordination

On a hit, return the cached read. On expiry, acquire a per-key Redis `SET NX PX`
lease. One leader loads the database; followers poll briefly and reuse the result.
The leader renews its lease during slow work. Lua scripts compare the owner token
before publishing/deleting, so an expired leader cannot overwrite a new owner's
data. Default wait is 3 seconds; a waiting request returns 503 + Retry-After if the
leader has not finished. It never starts a second database load. A dead worker's
lease expires, allowing recovery. This is per-key request coalescing, not a FIFO
business-job queue. Redis remains the shared coordination point for all workers.

Cache failure returns a controlled unavailable response instead of flooding the
database. Business writes are never retried automatically or response-cached.

## Policies

| Read | Base TTL seconds |
| --- | ---: |
| Category tree | 601 |
| Catalogue references | 421 |
| Category schema | 313 |
| Product list | 31 |
| Product detail | 43 |
| Product filter metadata | 173 |
| Search assistance | 71 |
| Recommendations | 53 |
| Homepage | 61 |
| Theme resolution | 127 |
| Content list / detail | 181 / 193 |
| Store list / detail | 97 / 107 |
| Offers | 29 |
| Page SEO | 83 |
| Private reports | 19 |
| Branding | 241 |

Key-based jitter spreads expiry within nonoverlapping policy ranges. Publication,
theme and offer schedule boundaries shorten the TTL. Redis key material includes
path, normalized query, locale and host; private reports/homepage additionally
include user/role scope. DRF authentication and permissions execute on every hit.
Database signals invalidate public/report generations after commit. Rollbacks do
not publish invalidation. Separate transaction APIs always query current data.
`X-API-Cache` reports HIT/MISS/WAIT; `X-API-Cache-TTL` reports the chosen lifetime.
HTTP responses remain private/no-store: Redis caching does not authorize a public
CDN to store private payloads.

Never cache checkout quotes, cart totals, payment/refund verification, wallet
balances, downloadable secrets, authentication/OTP, signed media, customer orders
or inventory writes. OAuth/provider access-token caches are separate from response
caching and do not expose tokens to clients.

## Additional web scope

Admin now controls Facebook/Apple login and reCAPTCHA v3 integration. Apple uses
HTTPS form-post callback state cookies, server-signed client secrets and verified
ID-token nonce/issuer/audience. Facebook verifies token app/user/expiry and does
not silently link an existing password account by an unverified email claim.
Staff/sellers continue to use password sign-in. Bot verification is enforced on
login, registration, password reset and OTP sending; hostname/action/score/age
are checked server-side and missing tokens fail closed.

Clearance offers are seller-scoped, require admin approval and return to pending
after seller edits. Admin can approve/reject, configure scheduling and disable
the feature. `/offers` exposes current approved clearance/flash/featured campaigns;
the cart applies discounts using the backend pricing engine.

Page SEO config includes title/description, canonical/share image and crawler
directives. Public paths and HTTPS URLs are validated; private routes cannot be
made indexable using this configuration.

## Verification limits

Concurrency tests exercise Redis command/Lua semantics through fakeredis, including
many simultaneous expired-key readers, lease renewal, bounded waiting and recovery.
Live verification also passed on the signed Memurai for Redis 8.2.1 development
runtime: two expiry rounds, eight separate Python processes, exactly one refresh
per round. Local Django uses `redis://127.0.0.1:6379/1`. Restart that runtime with
`powershell -File ops/start_local_redis.ps1` from backend if needed. This developer
edition is for local testing and shuts down after ten days; use the Docker setup
or an appropriate production Redis service when deploying. External identity/reCAPTCHA credentials are required for live provider
acceptance. Automated inventory is not evidence that every possible payload was
executed on every endpoint; route inventory and regression coverage are provided.
