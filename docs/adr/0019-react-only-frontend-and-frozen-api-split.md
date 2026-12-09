# 0019. One React frontend and a frozen API across the backend split

The source tree ships one interface: the React app in `src/` (Vite, Tailwind, shadcn-style components), built into `workbench/static/dist` and served by `server.py` at `/`. The former native HTML/CSS/ESM frontend under `workbench/static/` is gone; when the build is missing, the server answers `/` with a Chinese page that names `npm ci` and `npm run build` instead of falling back to a second interface. In parallel, the HTTP/WebSocket contract was frozen before `server.py` was split into an explicit route table plus domain modules (ADR-0017), so the split changed code shape only, never a path, method, request or response.

## Context

Two live frontends and one 7,500-line `server.py` meant every change had to first guess which copy was real. Porting the still-needed native-only abilities into React was cheaper than keeping two implementations in sync, and freezing the API first made the backend split reviewable against a fixed contract.

## Decision

- React is the only frontend. Its build output is the only thing served; a missing build is a build hint, not a fallback UI.
- The route inventory is frozen by `workbench/tests/api_routes_test.py` against `workbench/tests/api_routes.snapshot`. Adding or removing a route fails the test until the snapshot is updated deliberately.
- Business logic moves into domain modules; `server.py` keeps startup, dispatch, the Trusted Local checks and static serving, and no source file other than tests exceeds 1,000 lines.

## Consequences

- A source checkout must run `npm ci && npm run build` before the UI appears; packaged releases ship the build.
- Any route change is an explicit, reviewed snapshot edit rather than an incidental diff.
- The React client in `src/lib/api.ts` is the single typed caller of that frozen API; there is no second client to keep compatible.
