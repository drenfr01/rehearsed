# Project Instructions


## Architecture
- Follow the repository pattern
- Follow test driven development:
    - define a test, verify it fails
    - write functionality
    - verify test succeeds
- Keep backend services stateless across requests (no process-local mutable globals or RAM caches for multi-user state; persist shared state in Postgres / ADK / GCS)
- Inject external and stateful dependencies at the boundary (FastAPI `Depends` / Angular `inject()`) so business logic stays unit-testable without monkeypatching globals


## Python
### Code Style
- Write class and function docstrings
- Keep functions small, ideally less than 25 lines
- Avoid deeply nested conditions, exception handling, etc. Use helper functions
- Use modern Python 3.12+ features whenever possible (`list[str]`, `X | None`, `StrEnum`, `type` aliases, `pathlib.Path` over `os.path`)
- Use strong typing with dataclasses or pydantic models, avoid large untyped dicts
- Enforce data invariants at the boundary with Pydantic v2 ("parse, don't validate"): prefer `Field(...)` bounds, `ConfigDict(allow_inf_nan=False)`, `Base64Bytes`, `BeforeValidator` / `@field_validator` / `@model_validator`, and discriminated unions over imperative validation guards or bags of optional fields in routes and services
- Prefer `StrEnum` over bare string literals for finite config values, modes, roles, statuses, and event types—especially in Pydantic request/response DTOs so FastAPI's OpenAPI schema and Hey API generate strict TypeScript enums/unions rather than plain `string` (persist them in Postgres as `VARCHAR` + `CHECK` constraints rather than native Postgres `ENUM` types to keep Alembic migrations simple)
- Avoid long parameter lists (> 5–6 args, enforced via `ruff` `PLR0913`); group related, repeated parameters passed across functions into frozen `slots=True` dataclasses (packing flat public CLI/API kwargs into internal bundles at the boundary)
- Utilize protocols and ABCs to have layers of abstraction and extensibility
- Avoid magic numbers and utilize config.py files or .env for modularity / easy changes

### Async, Data & Reliability
- Never run blocking I/O (sync DB drivers, sync SDK clients, `time.sleep`) inside `async def` routes, SSE streams, or WebSocket handlers; use async clients or offload unavoidable sync calls via `asyncio.to_thread`
- Manage database transactions with a request-scoped `AsyncSession` (Unit of Work) rather than committing repeatedly inside repository methods
- Use explicit Pydantic request/response DTOs at API boundaries rather than returning raw ORM models directly
- Use `structlog` with structured key-value fields (never `print()` or interpolated log strings), and catch specific exceptions instead of swallowing errors in broad `except Exception` blocks
- Keep touched files clean under `ruff` (lint + format), `ty`, and `complexipy` (remove refactored files from `[tool.ty.src].exclude` and any `[tool.complexipy]` ignore list as they are cleaned up)


## Angular (v22+)
### Architecture & Project Layout (Smart Services, Dumb Components)
- Respect folder boundaries and one-construct-per-file: `core/` (singleton services, API `*.model.ts` interfaces, pure `*.util.ts` helpers, app shell), `features/<route>/` (route-aligned screens and feature-private children), and `shared/` (reusable dumb UI components and Material dialogs); prefer `tsconfig.json` path aliases (`@core/*`, `@shared/*`, `@features/*`) over deep relative imports
- Follow the **smart services, dumb components** pattern:
    - Services own application state, business logic, HTTP/SSE/WebSocket orchestration, and browser I/O (`MediaRecorder`, `AudioContext`, `HTMLAudioElement`, `localStorage`, Blob URLs)
    - Components stay thin and presentational: read state from services/inputs, render templates, and emit user intents via `output()`
    - Feature/container components wire services to reusable dumb child components via `input()` / `input.required()`, `model()`, and `output()`
- Build all REST/WebSocket URLs from `environment.baseUrl` inside `core/services/` (never hardcode origins in components/templates) and rely on functional `HttpInterceptorFn`s for `Authorization` headers (explicitly passing Bearer headers only for raw `fetch()` SSE streams)
- Protect route subtrees with lightweight functional guards (`canMatch: [authGuard]`), lazy-load feature routes via `loadComponent` / `loadChildren`, and bind route/query params via `withComponentInputBinding()` into signal `input()`s instead of reading `ActivatedRoute.snapshot`

### Reactivity (Signals, Resource APIs & RxJS Interop)
- Separate **synchronous state (Signals)**, **reactive async reads (Resource APIs)**, and **asynchronous event streams/mutations (RxJS)**, bridging them declaratively instead of wiring manual `.subscribe()` calls
- Store mutable state privately inside services using `private readonly _state = signal<T>(...)` and expose read-only signals (`readonly state = this._state.asReadonly()`) plus derived `computed()` signals—never expose writable signals publicly; prefer `signal()` / `computed()` over `BehaviorSubject` / `combineLatest` + `| async` for state
- Use **`linkedSignal()`** for locally writable state that should automatically derive/reset when an upstream signal or resource updates (e.g., resetting a selected student or editable draft when the active scenario changes) instead of syncing state inside `effect()`
- Replace manual `GET` `.subscribe()` boilerplate with **Resource APIs** (reads only—never for `POST`/`PUT`/`DELETE` mutations):
    - **`httpResource()`** for direct REST `GET` requests with automatic cancellation, loading/error state, and `.reload()`
    - **`rxResource()`** when a reactive read needs RxJS operators (`debounceTime`, `distinctUntilChanged`, custom stream composition) or wraps an existing Observable service
    - **`resource()`** for generic Promise-based async reads
    - Wrap non-triggering signal reads inside loaders with `untracked()` to prevent unintended re-fetches
- Use **RxJS** for mutations (`POST`/`PUT`/`DELETE`), SSE/WebSocket streams, retries, and ordered async workflows (`switchMap`, `exhaustMap`, `concatMap`); never nest `.subscribe()` calls or fire-and-forget ordered async work inside `tap()`
- Use `@angular/core/rxjs-interop` to bridge RxJS and Signals declaratively:
    - `toSignal()` to expose Observable streams as read-only signals—pass `{ initialValue: ... }` (or `{ requireSync: true }` for sync streams) to avoid unnecessary `T | undefined` checks in templates
    - `toObservable()` when feeding signal changes into an RxJS pipeline
    - `takeUntilDestroyed()` for automatic subscription cleanup (prefer over manual `Subject` + `ngOnDestroy`)
- Reserve `effect()` strictly for imperative side effects (canvas/DOM sync, storage, logging)—use `computed()` for derived values, `linkedSignal()` for dependent writable state, and `afterNextRender()` / `afterEveryRender()` for browser-only DOM/canvas initialization or measurement

### Modern Angular (v22+), Signal Forms, Accessibility & Testing Hygiene
- Target **Angular 22** zoneless, signal-first execution: drop `zone.js`, avoid manual `ChangeDetectorRef.markForCheck()`, rely on default `OnPush` change detection (never introduce `ChangeDetectionStrategy.Eager` on new components), and use standalone components, `inject()`, signal queries (`viewChild()`, `contentChild()`), signal `input()` / `model()` / `output()`, and built-in template control flow (`@if`, `@for` with `track`, `@switch`, `@defer`)
- Avoid importing `CommonModule` when only built-in control flow is used (import individual pipes as needed)
- Use `protected readonly` for template-bound component members, `private` for internal logic, and avoid calling methods directly in templates (prefer `computed()` signals, pure pipes, or shared `core/utils/` helpers)
- Use **Signal Forms (`@angular/forms/signals`)** for all new and refactored forms: hold a typed model `signal<T>(...)`, wrap it with `form()` + declarative schema validators (`required()`, `minLength()`, `email()`, etc.), and bind controls via `[formField]`; use `SignalFormControl` only as a temporary bridge for legacy Reactive Forms during migration
- For Material dialogs, export explicit `<Name>DialogData` and `<Name>DialogResult` interfaces and type `MatDialogRef<Component, Result>`
- Use **Angular Aria** primitives and semantic ARIA attributes (e.g., `aria-live="polite"` for dynamic canvas/chat updates) for custom accessible UI
- Enforce strict TypeScript (v6+)—avoid `any` (use `unknown` + type guards or typed DTO interfaces), prefer Hey API–generated enum/union types (or `as const` string-literal unions) over bare string literals for config values, modes, roles, and statuses—and keep touched files clean under `angular-eslint` (including template accessibility and `sonarjs/cognitive-complexity`) and `prettier`
- Clean up imperative resources (WebSockets, `AudioContext`, `MediaStream`, `Blob` URLs, Konva stages, listeners) via `DestroyRef.onDestroy()` or `takeUntilDestroyed()`
- Write behavioral unit tests (using zoneless `TestBed`, `provideHttpClient()` + `provideHttpClientTesting()`, and testing signal/resource state transitions, service interactions, and mocked HTTP/WebSocket flows) rather than empty `should create` stubs
