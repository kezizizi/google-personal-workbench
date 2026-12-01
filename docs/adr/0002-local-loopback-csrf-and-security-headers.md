# 2. Local loopback CSRF token and uniform route protection

Status: accepted

Enforce `trusted_local()` (loopback client IP, strict `Host` allowlist, same-origin checks), `application/json` content-type validation, body size caps, and a per-process random `X-CSRF-Token` across all profiles and routes, while exempting only the `/api/setup/google-callback` OAuth redirect from `Sec-Fetch-Site: cross-site` rejection.

## Context

Binding to `127.0.0.1` alone does not prevent cross-site `text/plain` POST requests or DNS rebinding from malicious browser tabs, and the prior `trusted_local()` guard only covered `COMMERCIAL` routes and `/api/settings*`.

## Consequences

Every non-GET request from the browser must read `<meta name="workbench-csrf">` and send `X-CSRF-Token`, and automated tests that issue POSTs directly must extract that token from `GET /`. Future frontends (including the React/Vite refactor) must preserve this header in their shared API client.
