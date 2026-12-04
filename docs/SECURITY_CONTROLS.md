# Request protection and strict showcase mode

## Environment

The normal application defaults to `READ_ONLY_DEMO=false`. Both `READ_ONLY_DEMO` and the requested lower-case alias `read_only_demo` are accepted; the uppercase setting takes precedence when nonempty. Configure the flag in **both** the Django environment and the Next.js environment, then restart the services.

```dotenv
READ_ONLY_DEMO=false
```

Set it to `true` for a showcase. Existing accounts can sign in, refresh their sessions and sign out using the exact password-login/session endpoints. These endpoints retain their normal authentication checks, rate limits and refresh/blacklist bookkeeping. All business mutations remain disabled for every role, including superusers: registration/OTP, checkout, refunds, webhooks, uploads and profile/settings updates. Social sign-in remains disabled because it may create accounts. Next.js enforces the same exception before forwarding. The flag does not bypass passwords or account permissions.

Export/backup/restore paths and common export query formats are blocked, including format aliases such as `export.json` and `.csv`. Ordinary synchronous Django request SQL is guarded against writes and SELECT INTO OUTFILE/DUMPFILE, including lazy writes made by GET handlers and synchronous streams. Seed the required settings before enabling the flag. Keep background workers disabled for a frozen showcase: the HTTP policy does not make shell commands, external processes or database administrators read-only.

Readable information can always be copied from a browser or API. This flag prevents mutation/export actions; it is not DRM and does not replace permissions, synthetic demo data or a dedicated database. Never publish real customer/private financial records as showcase fixtures. Admin database export/verified-import tools are super-admin-only and are disabled in read-only mode, including archive downloads. See [database administration](DATABASE_ADMIN.md).

## Token buckets

Django applies a global API bucket for each cryptographically validated JWT user ID. Unauthenticated or invalid-token traffic uses the caller IP. Endpoint-specific login/OTP/provider throttles remain in place. Changing endpoint paths or object IDs does not obtain another user bucket.

```dotenv
API_TOKEN_BUCKET_ENABLED=true
API_TOKEN_BUCKET_CAPACITY=60
API_TOKEN_BUCKET_REFILL_PER_SECOND=1
API_TRUSTED_PROXY_CIDRS=
```

Defaults: burst capacity 60, refill **one token per second**. Every API request except health probes and OPTIONS consumes one token. An empty bucket returns HTTP 429 plus `Retry-After`. Health endpoints retain their existing DRF protection; they are excluded only from this global bucket. Ordinary business responses carry limit/remaining/refill headers, also forwarded by Next.js.

Redis uses one Lua operation with Redis server time to atomically refill, consume and expire a bucket across workers. Bucket keys contain hashed identities, not raw credentials or request bodies. When Redis is unavailable, normal mode uses `common_apiratebucket` in MySQL under an atomic row lock, preserving shared enforcement and cached API availability. Stale fallback records are cleaned when new fallback identities appear. Redis and MySQL fallback stores are separate counters: brief transitions may permit an additional bounded burst; this is abuse protection, not a financial quota ledger. Financial limits remain transactionally enforced in their own services.

If neither shared store is available, production fails closed with 503; DEBUG development can use a bounded process-local fallback. Strict demo mode never writes fallback limiter rows and requires Redis; without it, protected reads fail closed. Do not disable the limiter to fix missing production infrastructure.

Apply migration `common.0003_api_rate_bucket` before enabling the new code on a deployment. It stores only a hashed key, token count and timestamp. The rollout migration was applied locally.

## Trusted proxies and anonymous visitors

An account's verified JWT identity takes precedence over network address. For anonymous users behind Next.js, configure the ingress so real client IPs can be trusted safely. Default behavior ignores user-controlled forwarded IPs; otherwise visitors behind the same backend socket share an IP budget.

1. Keep Django private behind the trusted Next.js/reverse-proxy network.
2. Configure the public reverse proxy to replace incoming `X-Forwarded-For` with the actual client IP/controlled chain.
3. Set Next.js `TRUST_PROXY_IP_HEADERS=true` only with that trusted ingress. Default is false.
4. Set Django `API_TRUSTED_PROXY_CIDRS` to the actual trusted proxy networks. Default is empty. The backend removes only trusted hops from the right side of the chain.

Do not trust arbitrary public CIDRs or enable forwarding while allowing clients to connect directly to the unprotected application ports.

## Browser sessions and outbound connections

Apply `accounts.0013_browser_refresh_rotation` before deploying the frontend. Fresh sign-ins issue a random HttpOnly browser-binding cookie alongside the HttpOnly JWT cookies. Parallel refresh exchanges serialize on the MySQL user row and reuse one encrypted rotation result for the same binding for ten seconds. A different binding, expired exchange, disabled/deleted account, changed password or blacklisted child is rejected. The normal JWT refresh endpoint remains single-use. Existing sessions without a binding use their legacy single-use refresh until renewed; sign in again when deploying to start a bound session. Backend outages return retryable 503 responses without clearing session cookies.

Next.js sends a fresh nonce-based CSP on HTML responses. Framework/theme scripts receive the nonce; `strict-dynamic` permits their dependency loaders. Inline event handlers, parser-injected scripts without the nonce, objects and framing are blocked. Dynamic HTML is private/no-store so a CDN cannot replay a page nonce. Development alone allows eval for tooling; production enables HTTPS upgrades and HSTS. Inline styles remain allowed for the existing theme engine. Verify the selected third-party integrations on the buyer's actual HTTPS host.

External adapters use `apps.common.outbound.urlopen`: public HTTPS destinations only, reject mixed public/private DNS answers, pin the connection to the verified IP while checking the original TLS hostname, disable redirects/proxies and cap responses at 8 MiB. Configure the final provider URL, not a redirecting URL. Local HTTP is permitted only for localhost in DEBUG development. Private/internal service URLs are rejected in production; configured provider bridges must expose a public HTTPS endpoint. Private-media object keys never become public CDN paths.

## Optional public image CDN

Apply `storefront.0010_public_asset_cdn`. In **Admin → Branding & SEO → Public image CDN**, enter a public HTTPS base URL and enable the checkbox. The default is off. Configure the CDN origin to serve the website's `/images/` paths, including an optional base-path prefix. Product/category/promotion/carousel images on those paths use the CDN and retry their original URL if it fails. A second image failure displays the existing unavailable-image placeholder. Authenticated uploads, downloads, API responses and JavaScript/CSS bundles are not rewritten. Disabling the toggle retains the URL and returns public images to the origin.

Trusted client IP forwarding is applied consistently to public server rendering, locale lookup, browser API requests and session exchanges when the explicit ingress setting is enabled. Keep the trusted network/origin setup above; otherwise anonymous visitors share the backend socket's IP budget. Automated UI sweeps may need a temporary larger burst; restore the configured limit afterwards and test the limiter independently.

## Verification and buyer deployment

Fresh remediation evidence is in `qa/chromium/RELEASE_FIXES.md`; historical findings remain in `qa/chromium/SECURITY_AUDIT.md`. Provider contract tests use synthetic/mocked integrations. Real payment, OTP, email, carrier and CDN acceptance requires the buyer's selected credentials and infrastructure. Domain TLS, trusted ingress, database firewall/least-privilege access, production Redis, backups/restoration and worker supervision must be verified on that deployment.

## First-run installer exception

The public /install page needs no prior login or licence activation on a fresh
installation. Only its exact status/configuration/completion bootstrap endpoints
are exempt from the read-only demo middleware. Configuration and completion still
require a private expiring setup key and no existing users/completion receipt.
A MySQL lock and transaction serialize first-owner creation. Completion consumes
the key and saves a permanent database receipt; there is no web reset endpoint.
Normal business APIs retain their licence, role, ownership and demo-write checks.
