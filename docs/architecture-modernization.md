# Architecture Modernization: Test Hardening, All-In Google ADK, SSE/WebSockets & Interactive Whiteboard

**Status:** Proposed  
**Related docs:** [System design](../DESIGN.md) | [Backend design](../backend/DESIGN.md) | [Frontend design](../frontend/DESIGN.md) | [LLM model improvements](./llm-model-improvements.md) | [Auth redesign](./auth-redesign.md)

---

## Section 1: Problems We Are Seeing (Plain English)

Rehearsed has grown from an early prototype into a multi-user teacher-training platform supporting both multi-student classrooms and 1-on-1 live voice practice. Several early shortcuts are now creating **high latency, multi-user bugs, fragile deployments, and high maintenance cost**.

### 1. Slow, choppy classroom conversations
- Every classroom turn runs **two sequential, non-streaming AI calls** (one to pick which student speaks, then a second to generate that student's response) before the teacher sees any text. Worse, the student-picker currently embeds the full conversation history **twice** in the same prompt, doubling input tokens on every turn.
- Voice input in the classroom records the full clip, posts it over HTTP, and runs a blocking speech-to-text call. Student voice synthesis doesn't even start until *after* the text reply completes, forcing the browser to poll repeatedly for an MP3.
- The guardrails that LangGraph was originally meant to provide (checking whether teacher input is appropriate and detecting when learning goals are achieved) are still stubbed placeholders. The app pays LangGraph's checkpointing and orchestration overhead without getting its core value.

### 2. Multi-user bugs, privacy leaks, and scaling walls
- **One shared global "current scenario":** The backend keeps the active scenario in a single in-memory variable on the database service singleton. If Teacher A is practicing *Systems of Linear Equations* and Teacher B selects *Fish Tank*, Teacher A's next turn silently switches to *Fish Tank*. After any server restart or cold start, `current_scenario` is empty and classroom chat crashes with a 500 error.
- **Unauthenticated & cross-tenant access to private scenarios:** Unauthenticated callers hitting `/scenario/get-all` or `/scenario/get-by-id/{id}` can read private user-created scenarios; anyone can overwrite the server's active scenario; and `/gemini-live/summary-feedback`, `/chatbot/chat/stream`, and `copy_scenario_to_user` omit scenario ownership checks. Meanwhile, CORS defaults to `ALLOWED_ORIGINS=["*"]` with `allow_credentials=True`.
- **Locked to a single server instance:** Active scenario, async inline feedback (`feedback_cache`), generated TTS audio (`tts_audio_cache`), cached LangGraph workflows, and `slowapi` rate limits all live in one process's RAM (and Uvicorn runs without `--proxy-headers`, so Cloud Run's load balancer collapses all users into one rate-limit IP). As soon as Cloud Run scales past one instance, audio and feedback polling randomly return 404 errors, and admin edits only invalidate caches on one container.
- **Blocking I/O stalls live voice:** Database queries (`psycopg2`) and speech-to-text run synchronously inside `async def` routes, blocking Uvicorn's single event loop and causing audio stutter for concurrent Gemini Live voice calls.

### 3. Tight coupling & split state
- LangGraph and LangChain leak across every layer of the codebase—into API routes, shared feedback services (`BaseMessage`), admin endpoints, and even the Angular frontend (which explicitly sends `is_resumption` and parses `interrupt_task` / `interrupt_value`).
- Admin, user-content, and LLM-config routes directly import the chatbot router's global `LangGraphAgent` instance just to invalidate in-memory caches—creating tight coupling and multi-instance staleness to save a ~3 ms Postgres read.
- Classroom chat stores conversation state inside LangGraph checkpoint tables while 1-on-1 Gemini Live holds transcripts only in the browser, leaving no unified session/event timeline across modes.

### 4. Live voice and frontend rough edges
- **No barge-in audio cutoff:** When a teacher interrupts an AI student in 1-on-1 Gemini Live, Gemini stops generating, but the browser keeps playing audio chunks that were already scheduled.
- **Abrupt disconnects on longer sessions:** Gemini Live WebSocket sessions time out after ~10–15 minutes with no session resumption, context compression, or auto-reconnect, and auth tokens are passed in WebSocket query strings.
- **Browser `localStorage` quota bomb:** The classroom service attaches raw base64 MP3 audio directly onto chat messages and writes the whole array to `localStorage` on every update, which hits the ~5 MB browser limit after ~10–15 spoken turns.
- **Login race condition:** Logging in triggers session creation as a fire-and-forget side effect instead of waiting for it, allowing fast navigation to race against session creation and trigger spurious 401 logouts.

### 5. Testing blind spots and maintenance debt
- **Low coverage in the riskiest code:** Overall backend coverage is 54%, inflated by 100%-covered schemas and model definitions. The actual business logic we plan to refactor is largely untested: database repositories (15–41%), admin/user-content APIs (22–24%), scenario API (33%), Gemini Live WebSocket (24%), and LangGraph orchestration (24%). Twenty-five core backend files are grandfathered out of `ty` type-checking.
- **Core Angular screens are mostly `should create` stubs:** The 508-line Classroom screen, Scenario Selection, Overview, Feedback, and 1-on-1 screens lack real behavioral tests, and `GeminiLiveService` has zero WebSocket tests.
- **Tests lock in LangGraph instead of behavior:** Chatbot tests mock out `LangGraphAgent` completely, and `backend/evals/` only scores generic template metrics on old traces rather than benchmarking Rehearsed's math scenarios for persona fidelity, routing accuracy, guardrails, and latency.
- **Operational and code duplication debt:** `admin.py` (1,527 lines) and `user_content.py` (1,141 lines) duplicate ~60% of the backend API; Alembic migrations are empty (relying on `SQLModel.metadata.create_all`, which cannot `ALTER TABLE`); seed scripts run synchronously at import time on every cold start; `pyproject.toml` installs dev tools (`black`, `pylint`, `mypy`, `pytest-cov`) into production `dependencies`; and `Dockerfile` installs from `requirements.txt` as `root`.

---

## Section 2: Proposed Fixes by Area (Plain English)

### Area A: Test Hardening, Alembic Baseline & Behavioral Safety Net (First Priority)
- **Initialize Alembic *before* any schema changes** (replacing `SQLModel.metadata.create_all()` at startup and running migrations as a pre-deploy step) and add a real **PostgreSQL service container** in CI alongside per-test transactional rollback isolation.
- Write **API-boundary contract tests** (faking only external AI/voice calls) covering scenarios, admin/user-content authorization, database repositories, Gemini Live WebSockets, and full multi-turn classroom sessions. Because these validate user-facing behavior rather than LangGraph internals, they remain green across the entire ADK migration.
- Replace boilerplate frontend `should create` tests on Classroom, 1-on-1, `GeminiLiveService`, and auth interceptors with real behavioral unit tests, plus a small Playwright smoke suite.
- Replace the generic template evaluator in `backend/evals/` with a **golden pedagogical eval suite** (*Systems of Linear Equations* and *Fish Tank*) measuring student-routing accuracy, persona/misconception fidelity, guardrail enforcement, and p50/p95 latency before and after every major change.
- **Harden deterministic CI/CD & pre-commit quality gates:** Add **`complexipy`** (Python cognitive complexity) and sync **`ty check`** into GitHub Actions CI, expand `ruff` (`ruff format --check`, `I`, `UP`, `ASYNC`, `T20`, `S`, `PLR0913`), add `uv lock --check`, `import-linter` (blocking router-to-router imports), `alembic check` + single-head migration verification, `gitleaks` secret scanning, and frontend **`angular-eslint` + `sonarjs/cognitive-complexity` + `prettier --check` + `knip`** + `pip-audit`/`npm audit`. Split fast static gates onto `pre-commit` (<5 s) and heavier builds/tests onto `pre-push` + CI.
- Remove each refactored file from `[tool.ty.src].exclude` (and any `[tool.complexipy]` ignore list) as part of its PR, and generate TypeScript DTOs, Angular SDK services, and `httpResource()` wrappers from FastAPI's OpenAPI schema via **Hey API (`@hey-api/openapi-ts` + `@hey-api/client-angular` + `@angular/common`)** with a CI drift check so backend/frontend contracts never drift.

### Area B: Lean Modularity & Stateless Cloud Run Foundations
- **Keep abstractions lean (3 real seams, not speculative wrappers):** Wire dependencies in `main.py` lifespan + FastAPI `Depends` only at boundaries that genuinely vary or need test doubles:
  1. **AI Orchestration (`ClassroomOrchestrator` + ADK Runner boundary)** — faked cleanly in contract tests, with a `ConfiguredGemini` ADK model subclass so Classroom (Vertex AI) and Gemini Live 1 (temporarily paid-tier AI Studio API key, later Vertex AI) run side-by-side without env-var collisions.
  2. **Object Storage (`ArtifactStore`)** — private GCS in production (storing canonical `gs://` object keys and streaming images through an authenticated FastAPI proxy route—no signed URLs or Cloud Run `signBlob` keys needed), in-memory/tempdir in tests.
  3. **Voice Synthesis (`TextToSpeech`)** — for turn-based classroom voice synthesis.
- **Use request-scoped `AsyncSession` (Unit of Work)** via FastAPI `Depends` instead of a global engine singleton or a 7-repo `DataStore` wrapper, ensuring multi-table operations (`copy_scenario_to_user`, simulation run creation) commit atomically. Budget connection pools explicitly across Rehearsed's engine and ADK's engine (e.g., 5 connections each) so scaling Cloud Run never exhausts Cloud SQL `max_connections`.
- **Delete process-local caching & cross-router invalidation (while keeping shared SDK clients):** Drop in-memory caching of scenarios, agents, and LLM configs (reading them fresh from Postgres takes ~3–5 ms per turn, and `simulation_session.scenario_snapshot` eliminates repeated multi-table joins). Delete `invalidate_scenario()` / `invalidate_models()` and all router-to-router imports—admin edits (including model & `thinking_level` changes) take effect immediately across every Cloud Run container. Keep the underlying `google.genai.Client`, `TextToSpeechAsyncClient`, and GCS clients as **lifespan singletons** (warmed up at startup) so we never pay fresh TCP/TLS handshakes or OAuth token fetches per turn.
- **Pure `BoardNarrator` helper:** A deterministic, zero-latency Python compiler shared across turn-based ADK, live ADK, and `FeedbackService` to translate structured whiteboard state and turn diffs into relationship-explicit mathematical descriptions (and also feed an Angular `aria-live` region for screen-reader accessibility).

### Area C: Multi-User Correctness, Security & Operational Hygiene
- Delete the global `current_scenario` variable and **separate login auth (`public.session`) from practice runs (`public.simulation_session`)**. Each classroom or 1-on-1 run gets its own `simulation_session` row (`id` UUID = ADK `session_id`, `user_id`, `scenario_id`, `mode`, immutable `scenario_snapshot`, `orchestrator_backend`, `research_subject_id`), routed via `/api/v1/sessions/{run_id}/...` so switching scenarios or opening multiple tabs never clobbers state or mixes ADK histories.
- Enforce `scenario.owner_id is None or scenario.owner_id == user.id` across **all** scenario-touching endpoints: `/scenario/get-all`, `/scenario/get-by-id/{id}`, `copy_scenario_to_user`, `/chatbot/chat`, `/chatbot/chat/stream`, `/chatbot/messages`, `/gemini-live/ws`, and `/gemini-live/summary-feedback`.
- Tighten CORS (`ALLOWED_ORIGINS` must be explicit origins when `allow_credentials=True`), fix the hardcoded production database name in `DatabaseService._get_connection_url()`, migrate to async SQLAlchemy (`asyncpg`), add Uvicorn `--proxy-headers` and `--timeout-graceful-shutdown`, move dev/unused packages out of production `pyproject.toml` dependencies (replacing unmaintained `passlib` with `pwdlib`/`bcrypt`), unify Docker onto `uv sync --frozen --no-dev` with a non-root user, move seeding to an idempotent CLI command, and consolidate duplicate `admin.py`/`user_content.py` CRUD.
- Fix frontend reliability bugs and modernize to **Angular 22** (in its own dedicated PR): strip MP3 blobs from `localStorage`, chain `login()` → `createSession()`, build a reusable `SseClient` (Bearer auth, 401/403/429 handling, `AbortController`, `: keep-alive` heartbeats, and synchronous `<audio>` unlock on teacher submit), serve the AudioWorklet as a static file in `frontend/public/` (CSP-safe), step Angular/Material from `20 → 21 → 22` (TypeScript 6+, Node 22.22.3+/24+, `OnPush`-by-default/zoneless-ready with Signal-driven callbacks), and run a quick Material 22 spike before migrating auth and edit dialogs to **Signal Forms (`@angular/forms/signals`)**.

### Area D: Go All-In on Google ADK (`DatabaseSessionService`) + Clean SSE + Guardrails
- **Single Source of Truth in Cloud SQL (Postgres) via ADK:** Stay on Postgres (Python ADK natively ships `DatabaseSessionService`, not Firestore, avoiding a second database or custom wrapper) and isolate ADK inside a dedicated `adk` PostgreSQL schema (`CREATE SCHEMA IF NOT EXISTS adk`, `asyncpg` `search_path=adk`, excluded from Alembic autogenerate) as the **single unified session & event store** for conversation turns, whiteboard state (`session.state["whiteboard"]`), turn diffs, GCS snapshot keys, and async inline feedback (persisted via `session_service.append_event(...)`).
- **Target `gemini-helium` (with `gemini-4-neon` option) & DB-Backed, Admin-Configurable `thinking_level`:** Narrow the DB model seed (`llm_seed_data.py`) to just **`gemini-helium`** (default) and **`gemini-4-neon`** (retiring `gemini-4-carbon` and `gemini-4-hydrogen`), and add a `thinking_level` column (`minimal` | `low` | `medium` | `high` | `xhigh`) to `agent_llm_config`—exposed alongside the model picker in the Admin **App Config** view (`AdminAppConfig`) for live latency/quality testing. Because `gemini-helium` defaults to `high` thinking (and rejects legacy numeric `thinking_budget`), wiring ADK `BuiltInPlanner(thinking_config=...)` from DB defaults (`minimal` for ingress/guardrail/routing, `low` for student replies and inline feedback, `medium` for summary feedback) avoids multi-second hidden reasoning overhead on every turn.
- **Low-Latency Streaming SSE & Streaming TTS for Turn-Based Classrooms:** On `POST /api/v1/sessions/{run_id}/turn`:
  - **When `whiteboard_enabled=False`:** Stream student dialogue tokens directly (`student_text_delta`) via ADK `StreamingMode.SSE` (dropping the `GeneralResponse` JSON wrapper) and pipe clauses straight into **streaming TTS** (`StreamingSynthesize` → 24 kHz PCM `student_audio_chunk` events) for sub-second TTFT and TTFA.
  - **When `whiteboard_enabled=True`:** Emit constrained-decoded structured JSON (`dialogue` first, `whiteboard_actions` bounded by dynamic JSON Schema constraints to eliminate retries), validate/commit `board_version`, stream `student_response` + streaming `student_audio_chunk`s, and emit `inline_feedback` as soon as the parallel disconnect-safe feedback task finishes, followed by `done` (`X-Accel-Buffering: no`, `: keep-alive` heartbeats).
  This **completely eliminates** `feedback_cache`, `tts_audio_cache`, `/feedback/{id}`, `/tts/{id}`, client polling loops, and any need for Redis—while Postgres `UNIQUE (session_id, turn_id)` deduplication prevents duplicate turns on retries.
- **Unified Server-Side Summary Feedback:** Add `POST /api/v1/sessions/{run_id}/summary-feedback` (reading directly from ADK `DatabaseSessionService`) + an explicit "End Session" flow for both Classroom and 1-on-1 modes, retiring browser-supplied transcripts.
- **Zero-Overhead Parallel Guardrails, Fast Routing & Single-Call Voice Ingress:**
  - **Text turns:** Use the **unambiguous 0 ms fast-path router** (explicit UI `target_agent_id` click or unambiguous single-student vocative address). Run the input appropriateness guardrail **speculatively in parallel** with student generation when fast-path resolves (discarding the reply on the <1% chance it blocks—0 ms guardrail latency on the happy path), or in parallel with the lightweight enum router (`max_output_tokens=16`, last 3–4 turns only, no images) when ambiguous.
  - **Voice turns (retiring blocking `google-cloud-speech`):** Collapse audio transcription, input appropriateness guardrail, and student routing into a **single** async `gemini-helium` (`thinking_level="minimal"`) structured call so recorded voice turns pay **1 RTT instead of 3** before student generation starts, immediately emitting `utterance_transcribed` for the teacher's chat bubble.
  - Fix double-history stuffing in `pick_answering_student.py`, drop unused `duckduckgo_search` tool bindings, keep static system prompt prefixes immutable for Vertex AI **implicit context caching**, cap `max_output_tokens` per role, and add ADK rolling history compaction for long sessions.

### Area E: Live Voice via ADK `Runner.run_live()` (`gemini-live-1`) + WebSockets
- **Transport split is explicit and clean:**
  - **Turn-based classrooms** use **HTTP + SSE** over ADK `Runner.run_async()`.
  - **Real-time 1-on-1 voice** uses **WebSockets** between Angular ↔ FastAPI (required for bidirectional 16 kHz mic uplink, 24 kHz audio downlink, and instant barge-in), while FastAPI delegates upstream Gemini Live API WebSocket management to **ADK's `Runner.run_live()` + `LiveRequestQueue` (`StreamingMode.BIDI`)**.
- **Target Gemini Live 1 (`gemini-live-1`) with Seamless Backend Toggle:** Use a `ConfiguredGemini` ADK model subclass driven by `GEMINI_LIVE_MODEL`, `GEMINI_LIVE_BACKEND` (`"ai_studio"` | `"vertexai"`), `GEMINI_LIVE_API_KEY`, and `GEMINI_LIVE_LOCATION` (separate from `GOOGLE_CLOUD_LOCATION` for text/multimodal). This lets us run `gemini-live-1` immediately via a paid-tier AI Studio API key alongside Vertex AI classroom models, and flip Live to Vertex AI later (or evaluate `gemini-live-duplex-1` / fall back to `gemini-3.8-live`) via env vars alone.
- Moving 1-on-1 Live onto ADK `Runner.run_live()` lets us retire the custom `GeminiLiveSession` wrapper, share the exact same `DatabaseSessionService` (`adk` schema), `BoardNarrator`, and whiteboard tools across both Classroom and 1-on-1 modes, and unify telemetry onto a single OTel → Langfuse pipeline (avoiding duplicate traces).
- Harden 1-on-1 Live UX & latency: move JWT auth from `?token=` into the first `setup` frame (with a strict 5 s pre-auth timeout and frame-size cap), switch audio frames between Angular ↔ FastAPI from JSON/base64 to **binary WebSocket frames** in 20–40 ms PCM chunks, tune `automatic_activity_detection` VAD sensitivity + minimal thinking in `LiveConnectConfig`, handle `interrupted` events to immediately stop queued Web Audio nodes, enable `session_resumption` + `context_window_compression`, add idle-silence auto-disconnect + max session duration caps, and serve the AudioWorklet statically from `frontend/public/`.
- **Pragmatic Classroom Voice Strategy:** Classroom SSE + streaming TTS (Area D) already supports 2–20+ distinct student voices cleanly without VAD/routing collisions, works with deterministic whiteboard turns, and scales horizontally on Cloud Run. Keep a **Multi-Session ADK Live Pool** as an optional, spike-gated Phase 2 enhancement (only pursued if SSE + streaming TTS doesn't meet naturalness/latency goals after validating VAD gating, `send_client_content` interleaving, partial-drop recovery, and 3–4× cost/quota).

### Area F: Interactive Shared Whiteboard (ADK-Native, Turn-Based First, Live-Compatible)
- **Ship Turn-Based ADK Whiteboard First:** Build the whiteboard core as a transport-agnostic subsystem backed directly by ADK `session.state["whiteboard"]` + ADK `Event`s so V1 ships on turn-based classrooms (PR 8) and plugs straight into 1-on-1 ADK Live (`Runner.run_live()` + `NON_BLOCKING` function calls) in PR 9 with zero rewrite.
- **Angular Canvas (Konva.js + Rough.js) with 100% Frontend-Owned Layout:**
  - Logical virtual coordinate space (e.g., `1200×800`) scaled for HiDPI/resize so drawings never misalign across screens, with `crossOrigin="anonymous"` enforced for any external assets so canvas export never taints.
  - **Turn-0 Seed State** (`scenario.initial_whiteboard_state`), minimal desktop-first teacher toolbar (pen, text, eraser, undo/redo, clear, **Pin/Select (`focused_element_id`)** pointing proxy, and **Scenario Primitives**).
  - **V1 Primitives (Start Focused):** `equal_groups` and `coordinate_plane` (matching our two golden eval scenarios *Fish Tank* and *Systems of Linear Equations*), extensible to `number_line`, `array`, and `counters`.
  - **Visual Distinction & Authentic Imperfections:** Student primitives render in each student's `display_text_color` with Rough.js hand-drawn style and optional imperfection flags (`missing_labels`, `unequal_spacing`, `crossed_out`).
- **Server-Authoritative State, Serialized Writes, Lossless Refresh & Authenticated Artifact Proxy:**
  - Server owns `session.state["whiteboard"]` with a monotonic `board_version`, serialized per `simulation_session` via Postgres advisory/row locks (`pg_advisory_xact_lock` / `SELECT ... FOR UPDATE`), and idempotent `turn_id`s. Angular submits teacher ops (`board_diff` + `base_version`), simplified/capped freehand stroke vectors (Ramer-Douglas-Peucker), and reconciles `409 Conflict` responses without erasing in-progress ink.
  - Keep `session.state` small (current state only); ADK's append-only `events` table serves as the non-destructive `board_history` (explicitly logging `erase`, `clear_board`, and teacher overwrites of student objects).
  - Only capture/upload compressed snapshots (downscaled ~`768×512` JPEG/WebP for inference with `media_resolution="MEDIA_RESOLUTION_LOW"`/`MEDIUM`) when freehand ink changed since the last turn—never replaying historical turn PNGs into the LLM context—and upload to private GCS **concurrently** (`asyncio.gather`) with LLM inference so GCS adds 0 ms to turn latency. Keep DB locks scoped strictly to short pre-LLM and post-LLM transactions (never held across LLM inference). Store **canonical object keys** (`gs://bucket/...`) in ADK events/Langfuse and serve images to the UI through an authenticated FastAPI proxy endpoint (`GET /api/v1/sessions/{run_id}/artifacts/{turn_id}`)—or bundle PNGs in an offline ZIP export.
- **Constrained Decoding + Structural vs. Pedagogical Validation:**
  - **Constrained decoding + Tier-1 structural/render-safety validator (1 fast retry, then fallback to dialogue-only):** Pass bounded counts/ranges (`1 <= item_count <= 50`, `maxItems <= 10`) and an `enum` of active `element_id`s directly in the turn's dynamic Gemini JSON Schema so constrained decoding prevents most structural failures with zero retries; keep the validator + single retry as a safety net.
  - **Soft pedagogical/misconception consistency check (logged to Langfuse, not hard-blocked):** ensures authentic K–12 student math mistakes are preserved rather than silently censored.
  - Avoid adding `internal_reasoning` as a visible JSON output field in production (to avoid extra decode latency on top of Helium thinking tokens); use `include_thoughts=True` or eval-only gating when reasoning audit traces are needed.
- **Independent Study Toggles, Langfuse Auditability & Paired Research Export:**
  - Gate `whiteboard_enabled` and `in_the_moment_feedback_enabled` independently per scenario; log raw vs. post-validation actions, `fallback_triggered`, `internal_reasoning`, prompt/scenario versions, and canonical GCS keys to Langfuse.
  - Provide a **Paired Turn-by-Turn Research Export** reading directly from ADK `session.events` + `public.simulation_session` metadata, returning pseudonymized (`research_subject_id`) JSON/CSV or an offline-safe ZIP bundle (JSON + CSV + referenced PNGs).

### Area G: Final Production Hardening, Privacy/IRB Compliance & Resilience (Dedicated Final PR)
- Fold cross-cutting production hardening into a dedicated final PR once core features land: WebSocket `Origin` validation, AI endpoint rate/concurrency/cost caps (max 1–2 concurrent Live sessions per user + turn/duration limits), uniform `401` auth errors in `auth.py`, IRB/FERPA hygiene (scrubbing emails from logs, sending `research_subject_id` to Langfuse, stamping `app_version` git SHA + `prompt_template_version` + resolved model names & `thinking_level`s on sessions, cascade delete across Postgres/ADK/GCS, GCS lifecycle TTLs), **Terraform IaC (`infra/terraform/`)** provisioning the private IAM-only GCS artifacts bucket, Cloud Run env/secret wiring (`GCS_ARTIFACTS_BUCKET`, App Engine `ALLOWED_ORIGINS`, `--min-instances`), and race-free Cloud Run Job pre-deploy migrations + App Engine hosting consolidation, plus explicit non-fatal SSE degradation & `turn_status`/`parent_turn_id` hooks for future Session Resume and "Retry Turn".

---

## Section 3: Suggested PR Roadmap (In Order)

Each PR is independently reviewable and keeps `main` deployable at every step.

| PR # | Title | Area | Plain-English Goal | Dependencies / Risk | Exit Criteria |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **PR 1** | Test DB isolation, Postgres CI, Alembic baseline & CI/pre-commit quality gates | Test Hardening & Ops | Fix per-test DB isolation, add a PostgreSQL service container in CI, initialize Alembic migrations (removing `create_all()` from app startup) with `alembic check` + single-head CI guards, add pre-deploy migration runner, harden `.gitignore` (`.api_key`, `.env*.local`, `.env.test`, `.terraform/`, `*.tfstate*`, `*.tfvars`), sync `ty check` into GitHub Actions CI, add `complexipy`, `gitleaks`, `uv lock --check`, `pip-audit`, `npm audit --audit-level=high`, frontend `prettier --check`, and expanded `ruff` rules (`format`, `I`, `UP`, `ASYNC`, `T20`, `S`, `PLR0913`), and split fast static checks (`pre-commit`) from heavy test suites (`pre-push`/CI). | None (Low) | Clean baseline Alembic migration runs on fresh & existing DBs; Postgres CI job, `ty`, `ruff`, `complexipy`, `prettier`, `pip-audit`, `npm audit`, and `gitleaks` green. |
| **PR 2a** | Backend API/WS tests & Frontend core behavioral tests | Test Hardening | Cover Scenario, Admin, User-Content CRUD + authZ, DB repositories, and `/gemini-live/ws`; replace frontend `should create` stubs on Classroom, 1-on-1, `GeminiLiveService`, and interceptors + Playwright smoke suite (establishing the safety net before the Node/Angular upgrade). | PR 1 (Low) | Backend repo/API/WS and frontend Classroom/Live coverage >80%; scenario privacy leaks documented by tests. |
| **PR 2b** | Node 24 LTS + Angular 22 Upgrade, Signal Forms, Frontend Linting & Static AudioWorklet | Frontend Modernization | Upgrade local/CI Node to latest Node 24 LTS (`^24.15.0`, add `.nvmrc`, update `frontend-ci.yml` to `24.x`) and upgrade Angular & Material `20 → 21 → 22` (TS 6+, lazy routes, zoneless-ready with Signal-driven callbacks); add `angular-eslint` (`prefer-inject`, `OnPush`, template control-flow & a11y, `no-explicit-any`, folder boundaries, `sonarjs/cognitive-complexity`), `knip`, and bundle budgets to pre-commit & CI; run a Material 22 `[formField]` spike on one dialog before migrating auth + edit dialogs to **Signal Forms (`@angular/forms/signals`)**; serve AudioWorklet statically from `frontend/public/` (CSP-safe); optionally migrate Karma → Vitest. | PR 2a (Med) | Node 24 LTS + Angular 22 build, lint (`angular-eslint`/`prettier`/`knip`), & PR 2a behavioral tests green; zero `zone.js` callback drift; CSP-safe AudioWorklet verified. |
| **PR 2c** | Hey API (`@hey-api/openapi-ts`) Types, Angular SDK & `httpResource` Codegen | API Contract & DX | Configure clean FastAPI `generate_unique_id_function` `operationId`s and an offline OpenAPI export script (`APP_ENV=test`); add `@hey-api/openapi-ts` (`@hey-api/typescript`, `@hey-api/sdk`, `@hey-api/client-angular`, and `@angular/common` with `httpRequests: true` & `httpResources: true` on Angular 22) wired via `provideHeyApiClient` (preserving `HttpInterceptorFn` & `HttpTestingController`), with a `git diff --exit-code` CI drift check; adopt incrementally across PRs 4–8 (using types-only for hand-written SSE/WebSocket clients). | PR 2b (Low) | Offline OpenAPI export + Hey API codegen clean; CI fails on schema/client drift; `HttpInterceptorFn` & `HttpTestingController` verified with generated client. |
| **PR 3** | API-boundary classroom contract tests & golden pedagogical eval suite | Test Hardening | Write multi-turn classroom contract tests (faking only external AI/TTS) and a 12–15 turn math-scenario eval harness (*Systems of Linear Equations*, *Fish Tank*) scoring routing, persona fidelity, guardrails, and latency. | PR 1 (Low) | Baseline LangGraph eval scores & p50/p95 latencies recorded; contract tests pass without mocking LangGraph internals. |
| **PR 4** | Fix critical bugs, separate practice runs & close security leaks | Bug Fixes & Security | Delete global `current_scenario`; add `public.simulation_session` table (`id`, `user_id`, `scenario_id`, `mode`, `scenario_snapshot`, `orchestrator_backend`, `research_subject_id`) separate from login auth (`public.session`); enforce scenario & run ownership on *all* endpoints (incl. `/gemini-live/summary-feedback`, `/chatbot/chat/stream`, `copy_scenario_to_user`); fix CORS `*` + credentials; strip MP3s from `localStorage`; chain `login()` → `createSession()`. | PR 2a, PR 2c (Low–Med) | Concurrent two-user & two-tab tests pass; cross-tenant authZ matrix passes; zero `QuotaExceededError` or login 401 race. |
| **PR 5a** | Async SQLAlchemy (`asyncpg`), Unit-of-Work DI, DB `thinking_level` Config & CRUD Deduplication | Modularity & Data | Migrate DB to async `asyncpg` + request-scoped `AsyncSession` with sized connection pools; fix hardcoded prod DB URL; add `ArtifactStore` + streaming `TextToSpeech` protocols; keep `genai.Client`/TTS/GCS clients as lifespan singletons while dropping scenario/LLM-config caches & cross-router invalidation; deduplicate `admin.py`/`user_content.py` CRUD; add `adk` schema (excluded from Alembic autogenerate), scenario whiteboard/feedback config columns, narrow `llm_seed_data.py` to just `gemini-helium` (default) and `gemini-4-neon` (removing `gemini-4-carbon`/`gemini-4-hydrogen`), and add `agent_llm_config.thinking_level` + `input_guardrail` role exposed in `/api/v1/llm-config` and `AdminAppConfig` UI. | PR 2a, PR 4 (Med) | Event loop unblocked under concurrent load; ~1,200+ lines of duplicate CRUD removed; admins can configure both model (`gemini-helium` / `gemini-4-neon`) and `thinking_level` per role with immediate effect; refactored files removed from `[tool.ty.src].exclude`. |
| **PR 5b** | Backend Ops, Packaging & Dependency Cleanup | Ops | Move dev tools out of prod `pyproject.toml` dependencies; drop unused deps (`supabase`, `langchain-openai`, `ddgs`, `duckduckgo-search`, `starlette-prometheus`, `black`, `isort`, `pylint`, `mypy`); replace unmaintained `passlib` with `pwdlib`/`bcrypt`; add `import-linter` (enforcing layer boundaries) in CI; move seeding to an idempotent CLI command; non-root `uv` Dockerfile with `--proxy-headers` & graceful shutdown. | PR 5a (Low) | Slim non-root container builds from `uv.lock`; CLI seed idempotent; clean `ruff`/`ty`/`complexipy`/`import-linter`/`pip-audit` and test suite. |
| **PR 6** | Migrate Turn-Based Classroom to Google ADK (`gemini-helium`) + Streaming SSE/TTS + Parallel Guardrails + Summary Feedback | All-In ADK & SSE | Implement `ADKClassroomOrchestrator` on `DatabaseSessionService` (`adk` schema, `search_path=adk`, sized pool) with lifespan-shared `genai.Client` and DB-driven `BuiltInPlanner(thinking_config=...)` + per-role `max_output_tokens` (removing `MAX_TOKENS=200000` & unverified prod sampling penalties); expose `POST /api/v1/sessions/{run_id}/turn` streaming `student_text_delta` (when `whiteboard_enabled=False`) + streaming 24 kHz PCM TTS (`StreamingSynthesize` → `student_audio_chunk`), `inline_feedback`, and `done` (+ `: keep-alive` heartbeats); add disconnect-safe background persistence + Postgres `UNIQUE (session_id, turn_id)` deduplication; add reusable frontend `SseClient` (401/403/429, `AbortController`, submit-gesture audio unlock, Web Audio PCM chunk player); run speculative parallel guardrail + 0 ms fast-path / tiny enum router on text turns, and a single-call `gemini-helium` (`minimal`) audio ingress (transcription + guardrail + routing) on voice turns (retiring Cloud STT); preserve static prompt prefixes for implicit context caching + add rolling history compaction; add per-phase latency + `thoughts_token_count` / `cached_content_token_count` metrics; add unified `POST /api/v1/sessions/{run_id}/summary-feedback` + End Session flow; pin `simulation_session.orchestrator_backend` for clean cutover and delete `feedback_cache`, `tts_audio_cache`, and LangGraph once verified. | PR 2b, PR 2c, PR 3, PR 5a (Med–High) | Same contract tests pass on ADK; golden evals match/beat LangGraph with significantly lower TTFT/TTFA & active guardrails; multi-instance Cloud Run works with zero polling caches; summary feedback reads directly from ADK. |
| **PR 7** | Migrate 1-on-1 Gemini Live to ADK `Runner.run_live()` (`gemini-live-1`) + Live UX & Latency Hardening | ADK Live Voice | Port `/gemini-live/ws` to ADK `Runner.run_live()` + `LiveRequestQueue` (`StreamingMode.BIDI`) sharing `DatabaseSessionService`; add `ConfiguredGemini` ADK wrapper supporting `GEMINI_LIVE_MODEL=gemini-live-1` + `GEMINI_LIVE_BACKEND` (`ai_studio` paid-tier API key now, seamless flip to `vertexai` later) and separate `GOOGLE_CLOUD_LOCATION` vs `GEMINI_LIVE_LOCATION`; verify Live API parity (`api_version`, `session_resumption`, `context_window_compression`, `NON_BLOCKING` tools); switch WS audio to binary frames (20–40 ms PCM chunks), tune `automatic_activity_detection` VAD & minimal thinking in `LiveConnectConfig`; retire browser-sent transcripts on summary feedback (use unified ADK endpoint); move WS auth into `setup` frame (5 s timeout & size cap); handle `interrupted` audio cutoff; add idle/max-duration caps; unify onto a single OTel → Langfuse tracing pipeline. | PR 2a, PR 6 (Med) | Barge-in stops queued audio immediately; binary audio frames & tuned VAD verified; >15-min sessions resume seamlessly on `gemini-live-1`; 1-on-1 transcripts persist directly in ADK `DatabaseSessionService` with single unified traces. |
| **PR 8** | Turn-Based Interactive Shared Whiteboard in ADK + Authenticated Artifact Proxy + Research Export | Whiteboard (V1) | Build Angular Konva.js/Rough.js whiteboard (HiDPI virtual coords, `crossOrigin="anonymous"`, Turn-0 seed, toolbar, `focused_element_id` pin, V1 primitives `equal_groups` & `coordinate_plane`, simplified/capped freehand vectors, `409` re-sync, `aria-live` accessibility); server-authoritative `board_version` in ADK `session.state` using two short Postgres lock transactions (pre-LLM & post-LLM—never held during inference); `BoardNarrator` injected in user turn (preserving static system prefix for implicit caching); strip historical board images in `before_model_callback`, downscale current freehand-changed image (~`768×512` JPEG/WebP, `MEDIA_RESOLUTION_LOW`/`MEDIUM`), and upload to GCS in parallel (`gs://` keys); authenticated FastAPI proxy `GET /api/v1/sessions/{run_id}/artifacts/{turn_id}`; dynamic JSON Schema constrained decoding (`dialogue` first, active `element_id` enum, numeric bounds) + Tier-1 validator (1 fast retry → dialogue-only fallback) + Tier-2 soft pedagogical log (no `internal_reasoning` JSON field in prod; use `include_thoughts` / eval flag); Langfuse telemetry; ADK-event-backed Paired JSON/CSV/ZIP Research Export; regenerated Hey API DTOs/SDK. | PR 6 (Med–High) | Teacher draws/stamps/pins → student responds over SSE with dialogue + validated board ops; browser refresh restores primitives + freehand ink; historical images never bloat prompt; authenticated proxy serves snapshots cleanly on Cloud Run; independent feature toggles verified; latency overhead ≤ 1–2 s; offline ZIP/CSV/JSON export verified. |
| **PR 9** | Connect Interactive Whiteboard to 1-on-1 ADK Live (`gemini-live-1`) | Live Voice + Whiteboard | Expose the same semantic whiteboard primitives as `NON_BLOCKING` ADK tools inside `Runner.run_live()` with short Postgres lock & `board_version` conflict handling so students draw progressively while speaking; debounce teacher `pointerup` diffs + snapshots (~1–1.5 s quiet window) before pushing into `LiveRequestQueue`, flushing immediately if teacher speech starts. | PR 7, PR 8 (Med) | Teacher draws in 1-on-1 Live → student interprets accurately and draws back while talking without flooding `LiveRequestQueue` or stalling speech-right-after-drawing; turns & snapshots export cleanly via the same ADK export pipeline. |
| **PR 10** | Production Hardening, Terraform IaC, Privacy/IRB Compliance & Resilience | Hardening & Ops | Enforce WebSocket `Origin` check against `ALLOWED_ORIGINS`; add AI endpoint rate limits, per-user max concurrent Live WS caps (1–2), and per-session turn/duration/token caps; standardize `auth.py` token/session errors to uniform `401`; IRB/FERPA hygiene (scrub emails from logs, send `research_subject_id` to Langfuse, stamp `app_version` git SHA + `prompt_template_version` + resolved model names & `thinking_level`s on `simulation_session`, cascade-delete across Postgres + ADK + GCS, GCS retention lifecycle rules); add **`infra/terraform/`** provisioning the private GCS artifacts bucket (uniform IAM, public access prevention, retention lifecycle, Cloud Run SA grant), Cloud Run service env/secret wiring (`GCS_ARTIFACTS_BUCKET`, App Engine `ALLOWED_ORIGINS`, `--min-instances`, regional vs global Vertex endpoint), and Cloud Run Job pre-deploy Alembic runner; consolidate frontend hosting onto App Engine (`app.yaml`, ensuring direct Cloud Run API URLs and static AudioWorklet serving); codify non-fatal SSE degradation matrix + `turn_status`/`parent_turn_id` metadata hooks for future Session Resume & "Retry Turn". | PR 5b, PR 8, PR 9 (Low–Med) | WS `Origin` & concurrency caps verified; zero PII in logs/Langfuse; `terraform validate`/`plan` clean; cascade delete & Cloud Run Job migration tested; degraded TTS/GCS/feedback paths complete turns cleanly. |
| **PR 11** *(Optional / Spike-Gated)* | Multi-Session ADK Live Classroom Pool | Classroom Live | *Only if PR 6 SSE + streaming TTS classroom voice doesn't meet naturalness/latency goals.* Preceded by a spike validating VAD gating (`automatic_activity_detection`), `send_client_content` interleaving, partial-session drop recovery, and 3–4× quota/cost on target Vertex AI / Developer API. | PR 8, PR 9 (High) | Spike passes all criteria; 2–4 distinct student voices respond sub-second with whiteboard sync and clean partial-failure recovery. |

---

## Section 4: Technical Details

### 4.1 Lean Modularity, Protocols & FastAPI DI

#### Current coupling hotspots to remove
- `backend/app/api/v1/admin.py:20`, `user_content.py:20`, and `llm_config.py:20` directly import `from app.api.v1.chatbot import agent as langgraph_agent` to invalidate caches.
- `backend/app/api/v1/chatbot.py:40-41` instantiates module-level `agent = LangGraphAgent()` and `speech_to_text_service = SpeechToTextService()`.
- `backend/app/api/v1/gemini_live.py:171` directly instantiates `GeminiLiveSession(...)` inside the WebSocket loop and calls `get_client().flush()` per disconnect.
- `backend/app/services/summary_feedback.py` and `feedback_cache.py` import `langchain_core.messages` (`BaseMessage`, `HumanMessage`, `AIMessage`, `SystemMessage`) and `database_service` directly.
- `backend/app/schemas/chat.py` and `frontend/src/app/core/models/chat-graph.model.ts` expose LangGraph internals (`is_resumption`, `resumption_text`, `interrupt_task`, `interrupt_value`).

#### Framework-free domain & streaming DTOs (`backend/app/core/domain.py`)

```python
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class WhiteboardContext:
    image_bytes: bytes | None = None        # compressed PNG/JPEG (validated ≤ 2 MB)
    snapshot_key: str | None = None         # canonical gs://bucket/key (never a signed URL)
    base_version: int = 0                   # optimistic concurrency version from client
    board_diff: list[dict[str, Any]] = field(default_factory=list)
    freehand_strokes: list[dict[str, Any]] = field(default_factory=list)
    focused_element_id: str | None = None
    narrated_board: str = ""                # deterministic output from BoardNarrator


@dataclass(frozen=True, slots=True)
class TurnRequest:
    """Bundled turn inputs passed across orchestrator layers (satisfies PLR0913)."""
    run_id: str
    user_id: int
    scenario_id: int
    turn_id: str
    teacher_text: str | None = None
    teacher_audio: bytes | None = None
    target_agent_id: str | None = None
    whiteboard: WhiteboardContext | None = None


@dataclass(frozen=True, slots=True)
class TurnStreamEvent:
    """Typed events emitted over SSE on POST /api/v1/sessions/{run_id}/turn."""
    type: Literal[
        "utterance_transcribed",
        "guardrail_blocked",
        "student_text_delta",
        "student_response",
        "student_audio_chunk",
        "student_audio",
        "inline_feedback",
        "warning",
        "error",
        "done",
    ]
    turn_id: str
    payload: dict[str, Any]
```

#### Lean Core Protocols (`backend/app/core/protocols.py`)

Instead of wrapping every internal repository and helper behind speculative interfaces, keep `Protocol` seams strictly at external/testable boundaries:

```python
from typing import AsyncIterator, Protocol
from app.core.domain import TurnRequest, TurnStreamEvent


class ClassroomOrchestrator(Protocol):
    async def stream_turn(self, request: TurnRequest) -> AsyncIterator[TurnStreamEvent]: ...
    async def get_session_snapshot(self, run_id: str, user_id: int) -> dict: ...
    async def clear_session(self, run_id: str, user_id: int) -> None: ...


class ArtifactStore(Protocol):
    async def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        """Upload bytes and return canonical storage key (e.g. gs://bucket/key)."""
        ...

    async def get_bytes(self, key: str) -> bytes: ...
    async def delete_prefix(self, prefix: str) -> None: ...


class TextToSpeech(Protocol):
    async def synthesize(self, *, prompt: str, text: str, voice_name: str) -> bytes: ...
    async def synthesize_stream(
        self, *, prompt: str, text_stream: AsyncIterator[str], voice_name: str
    ) -> AsyncIterator[bytes]: ...
```

#### Composition Root & Unit-of-Work (`backend/app/main.py` & `backend/app/api/v1/deps.py`)
- Initialize shared resources once in FastAPI `lifespan` (`async_engine`, `async_sessionmaker`, ADK `DatabaseSessionService` pointed at the `adk` schema via `connect_args={"server_settings": {"search_path": "adk"}}`, **shared `google.genai.Client` instances** for Vertex AI and AI Studio with eager ADC token warmup, `ArtifactStore`, `TextToSpeech` with shared `TextToSpeechAsyncClient`, a lifespan-scoped background task registry for disconnect-safe persistence, and unified OTel → Langfuse exporter) and cleanly shut them down/flush on exit. Never recreate `genai.Client` or gRPC/HTTP clients per request.
- Explicitly budget Postgres connection pools across both engines (e.g., `pool_size=5, max_overflow=5` each) and cap Cloud Run `--max-instances` so multi-container scaling never exhausts Cloud SQL `max_connections`.
- Inject a **request-scoped `AsyncSession`** via `Depends(get_db_session)` so multi-table writes (such as `copy_scenario_to_user`) execute inside a single atomic transaction instead of multiple `session.commit()` calls.
- Load `simulation_session` (which already carries `scenario_snapshot`) and `agent_llm_config` (model + `thinking_level`) directly from PostgreSQL in one lightweight query per turn (~3–5 ms)—eliminating all in-memory scenario/LLM-config caches and cross-router `invalidate_*()` calls while preserving singleton SDK clients.
- Tests override `get_orchestrator`, `get_artifact_store`, or `get_tts` via `app.dependency_overrides` and test DB repositories directly against Postgres with per-test rollback.

---

### 4.2 Multi-User Correctness, Security, Async I/O & Stateless Cloud Run

1. **Alembic-first schema management, separate practice runs & clean ADK schema isolation:**
   - Remove `SQLModel.metadata.create_all()` from app startup; manage all `public.*` tables exclusively via Alembic migrations executed as a pre-deploy step (formalized as a Cloud Run Job in PR 10).
   - **Separate Auth from Practice Runs:** Keep `public.session` strictly for login authentication. Introduce `public.simulation_session` (`id` UUID shared as ADK `session_id`, `user_id`, `scenario_id`, `mode` (`"classroom"` | `"one_on_one"`), `scenario_snapshot: JSONB`, `orchestrator_backend`, `research_subject_id`, `created_at`) plus a `turn_idempotency` constraint (`UNIQUE (session_id, turn_id)`) so switching scenarios, opening multiple tabs, or retrying dropped requests never corrupts provenance or mixes ADK histories.
   - **Stay on Cloud SQL (Postgres) for ADK:** Python `google-adk` natively ships `DatabaseSessionService` (SQLAlchemy/Postgres) and `VertexAiSessionService` (not Firestore). Create the `adk` schema via Alembic (`CREATE SCHEMA IF NOT EXISTS adk`), configure ADK's `asyncpg` engine with `connect_args={"server_settings": {"search_path": "adk"}}`, and exclude the `adk` schema in Alembic `env.py` (`include_schemas=False` / `include_object`) so autogenerate never tries to drop ADK tables.
   - Add per-scenario configuration columns via Alembic: `whiteboard_enabled: bool`, `in_the_moment_feedback_enabled: bool`, `initial_whiteboard_state: JSONB`, and `representation_rules: text`.
   - **DB-backed `thinking_level`, Narrowed Model Seed & Admin App Config UI (PR 5a):** Narrow `LLM_MODEL_NAMES` in `llm_seed_data.py` to just **`gemini-helium`** (default for all roles, also updating `config.py` fallbacks from `gemini-4-hydrogen`) and **`gemini-4-neon`** (removing `gemini-4-carbon` and `gemini-4-hydrogen`, letting the seed script remap any existing configs cleanly). Add a `ThinkingLevel` enum (`minimal`, `low`, `medium`, `high`, `xhigh`) and `thinking_level` column to `agent_llm_config`, add `input_guardrail` to `AgentType` (covering text appropriateness checks and single-call voice ingress), and seed latency-first defaults (`student_agent: low`, `student_choice_agent: minimal`, `input_guardrail: minimal`, `inline_feedback: low`, `summary_feedback: medium`). Expose `thinking_level` in `GET`/`POST /api/v1/llm-config` and add a **Thinking Level** dropdown beside **Active Model** on each card in `AdminAppConfig` (`frontend/src/app/features/admin-app-config/`) so admins can tune and A/B-test reasoning depth vs. latency live with immediate effect across all Cloud Run containers.
   - Use SQLAlchemy `.with_variant(JSON(), "sqlite")` if any lightweight unit tests still run on SQLite, while running integration tests against Postgres in CI.
2. **Complete authorization & security hardening:**
   - Remove `ScenarioRepository.current_scenario`, `get_current_scenario()`, and `set_scenario()`.
   - Enforce `scenario.owner_id is None or scenario.owner_id == user.id` on `GET /scenario/get-by-id/{id}`, `copy_scenario_to_user`, `POST /api/v1/sessions`, `POST /api/v1/sessions/{run_id}/turn`, `GET /api/v1/sessions/{run_id}/messages`, `GET /api/v1/sessions/{run_id}/artifacts/{turn_id}`, `/gemini-live/ws`, and `POST /api/v1/sessions/{run_id}/summary-feedback` (plus `run.user_id == user.id` on all `{run_id}` routes).
   - Fix `GET /scenario/get-all` when unauthenticated to filter `Scenario.owner_id.is_(None)`.
   - Replace `ALLOWED_ORIGINS=["*"]` default with explicit configured origins whenever `allow_credentials=True` (`http://localhost:4200` in local dev; the deployed App Engine URL `https://<project-id>.<region>.r.appspot.com` and any custom domain in production, wired via Terraform).
   - Enforce payload limits on whiteboard uploads (≤ 2 MB image, magic-byte PNG/JPEG check, EXIF strip, element/stroke count caps) and sanitize/delimit teacher-typed whiteboard labels before `BoardNarrator` injects them into prompts.
3. **Non-blocking async I/O & Cloud Run production readiness:**
   - Migrate `DatabaseService` from sync `psycopg2` to `sqlalchemy.ext.asyncio.create_async_engine` (`asyncpg`), fixing the hardcoded `@/rehearsed` production DB name to use `settings.POSTGRES_DB` and verifying Cloud SQL Unix socket syntax (`postgresql+asyncpg://user:pass@/db?host=/cloudsql/...`).
   - Run Uvicorn with `--proxy-headers --forwarded-allow-ips="*"` (so `slowapi` sees real client IPs behind Cloud Run's load balancer) and `--timeout-graceful-shutdown 30` (so in-flight SSE/WebSockets drain cleanly on deploy).
   - Move dev tools (`black`, `pylint`, `mypy`, `isort`, `pytest-cov`) and unused packages (`supabase`, `langchain-openai`, `ddgs`, `duckduckgo-search`, `starlette-prometheus`) out of production `pyproject.toml` dependencies, replace unmaintained `passlib` (incompatible with newer `bcrypt`) with `pwdlib` or direct `bcrypt`, standardize on `ruff` + `ty`, and build the container via `uv sync --frozen --no-dev` running as a non-root user.
4. **Frontend fixes & Node 24 LTS + Angular 22 + Signal Forms upgrade (PR 2b / PR 2c):**
   - `chat-graph.service.ts`: Strip `audio_base64` before writing to `localStorage`; hold audio in an in-memory `Map<string, string>` (with size eviction); wrap `localStorage.setItem` in `try/catch`.
   - `auth.service.ts`: Replace fire-and-forget `tap(() => this.createSession().subscribe())` with `switchMap(() => this.createSession())`.
   - Build a reusable **`SseClient`** over `fetch()` + `ReadableStream` (sending `Authorization: Bearer` headers—never query-string tokens) with client-generated idempotency `turn_id`s, explicit `401` auto-logout / `403` / `429` handling (since `fetch()` bypasses `HttpClient` interceptors), `AbortController` teardown on navigation, SSE `: keep-alive` heartbeat handling, and synchronous `<audio>`/`AudioContext` unlock inside the teacher's submit click gesture so Chrome/Safari never block delayed `student_audio` playback.
   - Serve the AudioWorklet processor as a static JS file in `frontend/public/` (avoiding Blob URLs blocked by strict CSP).
   - **Upgrade Angular & Angular Material `20 → 21 → 22`:** Bump Node floor (`^22.22.3` or `^24.15.0`) and TypeScript 6+, run Angular's automated signal schematics (`@angular/core:signal-input-migration`, `output-migration`, `signal-queries-migration`), lazy-load feature routes (`loadComponent`), replace manual `GET` `.subscribe()` fetches incrementally with `httpResource()`/`rxResource()`, adopt Angular 22's `OnPush`-by-default / zoneless change detection (ensuring all Konva, WebSocket, AudioWorklet, and `ReadableStream` callbacks mutate `signal()`s directly before removing `zone.js`), and run a quick Material 22 `[formField]` compatibility spike on one dialog before migrating auth + shared edit dialogs (`edit-scenario-dialog`, `edit-agent-dialog`, `edit-feedback-dialog`, `edit-personality-dialog`, `edit-user-dialog`) from untyped `FormGroup` to **Signal Forms (`@angular/forms/signals`)**. *(Optionally migrate Karma → Vitest during the v22 upgrade for faster CI runs.)*

---

### 4.3 All-In Google ADK Turn-Based Classroom (`gemini-helium`) + Streaming SSE/TTS + Parallel Guardrails

```mermaid
flowchart LR
    T["Teacher Turn (Text/Audio + Board Ops + Pin + Image)"] --> DB1["Tx 1 (Short Lock): Dedup turn_id + Bump board_version + Read Snapshot & LLM Config"]
    DB1 --> BN["BoardNarrator (0 ms) + Parallel GCS Upload (if freehand changed)"]
    BN --> IN{"Text or Audio?"}
    IN -- "Audio Turn" --> AUD["Single gemini-helium (minimal) Call: Transcribe + Guardrail + Route"]
    AUD --> U1["SSE utterance_transcribed"]
    AUD -- "Blocked" --> R0["SSE guardrail_blocked + done"]
    AUD -- "Allowed" --> S["Selected Student ADK Agent (gemini-helium, DB thinking_level)"]
    IN -- "Text + Fast-Path Target (0 ms)" --> PAR1["Parallel: Guardrail (minimal) || Student ADK Agent"]
    PAR1 -- "Blocked (discard reply)" --> R0
    PAR1 -- "Allowed" --> OUT["Emit Text + Streaming TTS"]
    IN -- "Text + Ambiguous" --> PAR2["Parallel: Guardrail (minimal) || Enum Router (minimal, last 3-4 turns)"]
    PAR2 -- "Blocked" --> R0
    PAR2 -- "Allowed" --> S
    S --> G2["If Whiteboard: Constrained JSON + Tier-1 Validator (1 retry -> dialogue-only) + Tx 2 Commit"]
    G2 --> OUT
    OUT --> SSE1["SSE student_text_delta / student_response + Streaming 24 kHz PCM student_audio_chunk"]
    BN -. "If in_the_moment_feedback_enabled (disconnect-safe task)" .-> FB["Parallel Inline Feedback (DB thinking_level) -> append_event + SSE inline_feedback"]
```

- **Target `gemini-helium` & DB-Driven `ThinkingConfig` + Tight Output Caps:**
  - `gemini-helium` defaults to `thinking_level="high"` and rejects legacy numeric `thinking_budget` (`400 INVALID_ARGUMENT`). Every ADK agent constructs `BuiltInPlanner(thinking_config=types.ThinkingConfig(thinking_level=...))` from `agent_llm_config` (configured live via `AdminAppConfig`):
    - `input_guardrail` / voice ingress: default `minimal`, `max_output_tokens=128` (text) / `256` (voice)
    - `student_choice_agent` (fallback router): default `minimal`, `max_output_tokens=16`, `response_mime_type="text/x.enum"` over valid student IDs, receiving only 1-line student summaries + last 3–4 turns (never whiteboard images)
    - `student_agent`: default `low` (benchmark `minimal` vs `low` on golden evals), `max_output_tokens=512` (text) / `1024` (whiteboard, accounting for thinking + JSON headroom)
    - `inline_feedback`: default `low`, `max_output_tokens=512`
    - `summary_feedback`: default `medium`, `max_output_tokens=2048`
  - Replace the legacy `MAX_TOKENS=200000` default in `config.py` and drop unverified production `presence_penalty` / `frequency_penalty` kwargs from `llm.py` to avoid unsupported-parameter retries on `gemini-helium`.
- **Two-Mode Streaming SSE + Streaming TTS (`StreamingSynthesize`):**
  - **`whiteboard_enabled=False` (Text-Only Classroom):** Drop the `GeneralResponse` JSON wrapper completely and run ADK with `StreamingMode.SSE`, emitting `student_text_delta` chunks directly as tokens arrive and piping clauses into Google Cloud TTS `StreamingSynthesize` (`student_audio_chunk` 24 kHz PCM chunks played by Angular's shared Web Audio PCM player) for sub-second TTFT and TTFA.
  - **`whiteboard_enabled=True`:** Emit constrained-decoded structured JSON with `dialogue` as the first field, validate `whiteboard_actions` (+ single retry fallback), commit `board_version` in a short post-LLM DB transaction, emit `student_response`, and stream `student_audio_chunk` via `StreamingSynthesize` (benchmarking `gemini-3.1-flash-tts-preview` vs `gemini-2.5-flash-lite-preview-tts` / Chirp 3 HD for TTFA).
  - Always stream `inline_feedback` and `done` on the same SSE response (`Cache-Control: no-cache`, `X-Accel-Buffering: no`, `: keep-alive\n\n` heartbeats), deleting `feedback_cache`, `tts_audio_cache`, `/feedback/{id}`, `/tts/{id}`, and client polling completely.
- **Zero-Overhead Parallel Guardrails & Single-Call Voice Ingress:**
  - **Text turns:** Do *not* pay a synchronous guardrail RTT on every happy-path turn. When the 0 ms fast-path router resolves the student (explicit `target_agent_id` UI click or unambiguous single-student vocative address like `"^Ash[,:]"`), run the input appropriateness guardrail **in parallel** with the student agent via `asyncio.gather()`—discarding the student response (and skipping DB commit + TTS) only on the <1% chance the guardrail trips. When ambiguous (e.g., *"Ash, what do you think of Sage's graph?"*), run `Guardrail || Enum Router` concurrently.
  - **Voice turns (retiring `google-cloud-speech`):** Instead of running transcription → guardrail → router sequentially (3 RTTs), run a **single** async `gemini-helium` (`thinking_level="minimal"`) multimodal structured call on the uploaded teacher audio returning `{utterance_text, is_appropriate, appropriate_explanation, target_student_id}`. Immediately emit `utterance_transcribed` so the teacher sees their message bubble right away while the selected student generates.
- **Two Short Postgres Transactions (Never Hold Locks Across LLM Calls):**
  - Split turn persistence into **Transaction 1** (acquire `pg_advisory_xact_lock`, dedup `UNIQUE (session_id, turn_id)`, apply teacher board ops, read `simulation_session.scenario_snapshot` + `agent_llm_config`, commit and release connection) → **LLM + TTS execution with no open DB transaction** → **Transaction 2** (re-acquire lock, apply student board ops / append ADK event, commit). This prevents exhausting `pool_size=5` under concurrent teachers.
- **Implicit Context Caching & Rolling History Compaction:**
  - Modern Gemini models (`gemini-helium` / Gemini 3+) automatically apply **implicit prefix caching** starting around ~4,096 tokens when the prefix is byte-identical across turns. Keep the static scenario/persona/rules prompt completely immutable at the top of the system instruction and inject all per-turn dynamic content (`BoardNarrator`, `focused_element_id`, board diffs, current image) strictly inside the **latest user turn message**.
  - Prefer a **regional Vertex AI endpoint co-located with Cloud Run** (e.g., `us-central1`) over `global` when testing shows higher implicit KV-cache hit rates (`cached_content_token_count`) and lower RTT (benchmarking regional vs `global` in PR 6/PR 10).
  - Add an ADK rolling history compaction / `before_model_callback` windowing policy (e.g., keep full turns for the last 12–16 turns and compact older turns; never store base64 audio or PNGs in `adk.events`) so prefill latency stays flat across 30-turn lessons.
- **Disconnect-Safe Persistence, Unified ADK Storage & Server-Side Summary Feedback:**
  - Spawn `inline_feedback` and GCS persistence in a lifespan-tracked, cancellation-shielded task so browser disconnects never drop research data; persist out-of-band updates via `await session_service.append_event(...)` under a short per-session Postgres lock.
  - Expose a single unified `POST /api/v1/sessions/{run_id}/summary-feedback` endpoint for both Classroom and 1-on-1 modes (triggered via an explicit "End Session" action) reading directly from ADK `DatabaseSessionService`—retiring browser-sent transcripts.
  - Pin `public.simulation_session.orchestrator_backend` (`"langgraph"` vs `"adk"`) at run creation so in-flight LangGraph sessions drain cleanly during rollout before LangGraph is deleted.
  - Eliminate double-history prompt injection in `pick_answering_student.py` and remove unused `duckduckgo_search` tool bindings.

---

### 4.4 Live Voice via ADK `Runner.run_live()` (`gemini-live-1`) + WebSockets

- **Transport architecture (1-on-1 Live Voice):**
  - **Angular ↔ FastAPI:** Full-duplex **WebSocket** (`/api/v1/gemini-live/ws`) for streaming 16 kHz PCM mic audio up, 24 kHz PCM audio down, instant `interrupted` barge-in frames, and live whiteboard sync. (Cloud Run supports WebSockets up to 60 min; configure service request timeout accordingly.)
  - **FastAPI ↔ Gemini Live API:** Managed by **ADK `Runner.run_live()` + `LiveRequestQueue` (`StreamingMode.BIDI`)** using the same `DatabaseSessionService` (`adk` schema), `BoardNarrator`, and `NON_BLOCKING` whiteboard tools—retiring the custom `GeminiLiveSession` class in `backend/app/services/gemini_live.py`.
- **Targeting `gemini-live-1` & Mixed Vertex AI / AI Studio Configuration:**
  - By default, ADK's `Gemini` model reads process-global `GOOGLE_GENAI_USE_VERTEXAI` env vars, which collides when Classroom runs on Vertex AI while Live runs on an AI Studio API key. Subclass `google.adk.models.google_llm.Gemini` (`ConfiguredGemini`) overriding `api_client` / `_live_api_client` from explicit settings:
    - `GEMINI_LIVE_MODEL` (default `gemini-live-1`; `gemini-3.8-live` as Vertex fallback; `gemini-live-duplex-1` as a future evaluation target)
    - `GEMINI_LIVE_BACKEND` (`"ai_studio"` or `"vertexai"`)
    - `GEMINI_LIVE_API_KEY` (paid-tier AI Studio API key while temporary, so real teacher/study audio is not used for model training)
    - `GEMINI_LIVE_LOCATION` (regional, e.g., `us-central1` when on Vertex AI—kept separate from `GOOGLE_CLOUD_LOCATION` for text/multimodal models)
  - Flipping `gemini-live-1` from AI Studio to Vertex AI later requires only an env-var change. In PR 7, verify `api_version`, `session_resumption`, `context_window_compression`, and `NON_BLOCKING` function calling parity on `gemini-live-1`.
- **WebSocket security, latency, tracing & session resilience:**
  - Move JWT authentication out of `?token=...` into the first `{ "type": "setup", "token": "...", "run_id": ..., "scenario_id": ..., "agent_id": ... }` frame. Enforce a **5-second pre-auth timeout**, reject any non-`setup` frames before auth completes, verify `scenario.owner_id` / `run.user_id`, and cap WebSocket message frame sizes.
  - **Low-latency binary audio & VAD tuning:** Switch Angular ↔ FastAPI PCM audio frames from JSON-wrapped base64 to **binary WebSocket frames** (keeping JSON only for control/transcript events) and stream small **20–40 ms** uplink PCM chunks from the AudioWorklet (~33% less bandwidth and lower jitter). Explicitly tune `realtime_input_config.automatic_activity_detection` (`end_of_speech_sensitivity` and `silence_duration_ms`, ~400–500 ms tuned for teacher pacing) and disable/minimize thinking in `LiveConnectConfig` if supported on `gemini-live-1`.
  - Handle `interrupted` events in `GeminiLiveService` by stopping all scheduled `AudioBufferSourceNode`s and resetting `nextPlaybackTime = 0`.
  - Enable `session_resumption` (persisting resumption handles for transparent reconnect past ~10–15 min), `context_window_compression` (preventing audio context overflow), explicit `language_code="en-US"`, idle-silence auto-disconnect (e.g., 5 min), and max session duration caps for cost control.
  - Standardize on a single OpenTelemetry → Langfuse trace pipeline (flushed via batch export + `lifespan` shutdown rather than per-disconnect `flush()` or mixed `@observe` + ADK OTel tracers).
- **Multi-Student Classroom Voice Strategy:**
  - **Primary (PR 6):** Classroom SSE + streaming TTS provides distinct voices for 2–20+ students with zero VAD collisions, clean turn-ordered whiteboard updates, and effortless horizontal scaling.
  - **Optional Phase 2 (PR 11, Spike-Gated):** A Multi-Session ADK Live Pool (1 Live session per student for 2–4 students) introduces significant protocol complexity (server-side VAD vs. turn-routing races, `send_realtime_input` vs. `send_client_content` interleaving, 3–4× concurrent Live quotas/cost, and 1-of-$N$ reconnect failure modes). Only build PR 11 after a dedicated spike validates VAD gating (`automatic_activity_detection`), interleaving, and cost on the target Vertex AI / Developer API endpoint.

---

### 4.5 Interactive Shared Whiteboard (ADK-Native Design)

The whiteboard is built as a **transport-agnostic subsystem** stored inside ADK `session.state` + `Event`s, shipping first on **turn-based ADK + SSE (PR 8)** and connecting to **1-on-1 ADK Live (PR 9)** without rewriting the canvas, narrator, or storage stack.

#### Frontend Canvas & 100% Deterministic Layout Ownership (Angular + Konva.js + Rough.js)
- **Konva.js + Rough.js** inside a dedicated Angular `WhiteboardComponent`:
  - **Logical Coordinate Space, HiDPI Scaling & Safe Export:** Normalize all coordinates to a fixed logical canvas (e.g., `1200×800`) scaled to the container and `devicePixelRatio` so primitives and freehand ink stay aligned across window resizes and screen sizes. Enforce `crossOrigin="anonymous"` on any external background image so `stage.toBlob()` never throws a canvas-taint `SecurityError`.
  - **Turn-0 Seed State:** Load `scenario.initial_whiteboard_state` (tagged `created_by: "task_seed"`) into `session.state["whiteboard"]` at session start.
  - **Teacher Toolbar (Minimal, Desktop-First):** Freehand pen (2–3 colors), text/label tool, eraser, undo/redo, clear board, **Pin / Highlight / Select (`focused_element_id`)** pointing proxy, and **Scenario Primitives / Stamps**.
  - **Deterministic Frontend Layout Ownership:** Angular owns 100% of pixel positioning for structured primitives. The backend emits pure semantic mathematical parameters:
    - **V1 Primitives:** `equal_groups` (e.g., `add_group(item_count=3, label="Tank 1")`) and `coordinate_plane` (e.g., `plot_linear_equation(slope, y_intercept, label)`), plus semantic annotations (`update_element`, `label_element`, `highlight`, `link_color`, `no_change`). Extensible to `number_line`, `array`, and `counters` once V1 schemas stabilize.
  - **Visual Distinction & Authentic Student Imperfections:** Render student primitives in each student's `display_text_color` with Rough.js hand-drawn styling (teacher marks stay crisp) and optional semantic imperfection flags (`missing_labels`, `unequal_spacing`, `crossed_out`).
  - **Accessibility:** Pipe `BoardNarrator`'s text summary into an `aria-live="polite"` region alongside the Konva canvas.

#### Server-Authoritative State, Serialized Writes, Lossless Refresh & Authenticated Artifact Proxy
- **Single Source of Truth in ADK:**
  - `session.state["whiteboard"]` stores the compact **current** state only: `{ "board_version": 4, "template": "equal_groups", "elements": [...], "freehand_strokes": [...] }` (using Ramer-Douglas-Peucker polyline simplification + hard caps on stroke/point count so refreshing the browser restores both structured primitives *and* teacher freehand ink without bloating session state).
  - Every structured object carries server-stamped authorship metadata:
    ```json
    {
      "id": "el_tank_1",
      "kind": "equal_groups",
      "created_by": "student_ash",
      "created_at_turn": 2,
      "last_modified_by": "teacher",
      "last_modified_at_turn": 3,
      "params": { "item_count": 3, "label": "Tank 1" }
    }
    ```
  - **Per-Session Write Serialization (Two Short Transactions), Optimistic Concurrency & Idempotency:** Angular sends teacher ops (`board_diff`), `base_version`, `focused_element_id`, simplified freehand delta, and `turn_id`—not the full authoritative state. In **Transaction 1 (pre-LLM)**, the server acquires a per-session Postgres lock (`pg_advisory_xact_lock` or `SELECT ... FOR UPDATE` on `simulation_session`), checks `turn_id` deduplication and `base_version`, applies teacher ops, bumps `board_version`, commits, and **releases the DB connection before calling the LLM**. After student generation/validation, **Transaction 2 (post-LLM)** briefly re-acquires the lock to apply student board ops and commit. On `409 Conflict`, Angular re-syncs the authoritative board state without discarding in-progress teacher strokes.
  - **Non-Destructive History in ADK `events`:** Every teacher/student turn—including `erase`, `clear_board`, and teacher overwrites of student objects—is appended to ADK's `events` table with `{ turn_id, board_version, focused_element_id, board_diff, snapshot_key }`.
- **Canonical GCS Keys, Multimodal Token Hygiene & Authenticated Proxy (`ArtifactStore`):**
  - Only upload a new compressed snapshot when `board_version` or freehand ink actually changed since the previous turn, storing it in a private IAM-only GCS bucket.
  - **Multimodal prefill optimization:** Downscale the inference snapshot client-side to ~`768×512` JPEG/WebP (~50–100 KB), pass it with `media_resolution="MEDIA_RESOLUTION_LOW"` (or `MEDIUM`, verified in evals) **only when freehand ink changed** (structured primitives alone are already fully described by `BoardNarrator` at 0 vision tokens), and strip all historical turn images in an ADK `before_model_callback` so prior PNGs never accumulate in prompt history.
  - Store **only canonical keys** (`gs://bucket/sessions/{run_id}/turn_{n}.png`) in ADK events and Langfuse—never raw Base64 blobs and never signed URLs.
  - Serve snapshots to the UI via an **authenticated FastAPI proxy route** (`GET /api/v1/sessions/{run_id}/artifacts/{turn_id}`) that checks `run.user_id == current_user.id` and streams bytes from GCS (avoids Cloud Run `signBlob` private-key failures, shareable bearer links, and bucket CORS), or bundle PNGs directly into downloadable offline export ZIPs.

#### Input & Output Pipelines (BoardNarrator + Constrained Decoding + Two-Tier Validation)
- **Deterministic `BoardNarrator` (Injected in User Turn for Cache Locality):** Compiles `current_board_state`, `current_turn_board_diff` (explicitly separated from prior history), and `focused_element_id` into a relationship-explicit mathematical description (e.g., *"Board contains 4 equal-group containers; Tank 1 has 3 fish, is pinned/highlighted by the teacher this turn, and is linked to divisor 3 in 12 ÷ 3 = 4"*). Appended to the **latest user turn message** (never the static system instruction, preserving implicit prefix caching) alongside the downscaled snapshot image (only when freehand changed) and `scenario.representation_rules`.
- **Student Output, Constrained Decoding & Two-Tier Validation:**
  - **Turn-Based ADK (PR 8):** Student ADK agent returns a constrained-decoded Pydantic structured payload `{dialogue, whiteboard_actions, focused_element_id?}` (`dialogue` placed first). Do **not** include `internal_reasoning` as an output JSON field in production (it adds visible decode tokens on top of Helium's native thinking tokens; use `include_thoughts=True` or an eval-only flag when reasoning audit traces are required).
  - **1-on-1 ADK Live (PR 9):** Same semantic primitive schemas exposed as `NON_BLOCKING` ADK function tools (`draw_on_whiteboard`) with short per-session Postgres locking and `board_version` merge. Teacher `pointerup` updates are debounced (~1–1.5 s quiet window) before pushing diffs/snapshots into `LiveRequestQueue`, **flushing immediately if teacher speech starts** (`activity_start` / mic VAD) so speaking right after drawing never stalls.
  - **Constrained Decoding + Tier 1 Hard Structural/Render-Safety Validator (1 fast retry → fallback to dialogue-only, `fallback_triggered=True`):** Inject numeric bounds (`1 <= item_count <= 50`, `maxItems <= 10`) and an `enum` of active `element_id`s directly into the turn's dynamic Gemini JSON Schema so constrained decoding prevents most structural violations at generation time with **zero retries**. Keep the Tier-1 validator + single fast self-correction retry as a safety net (preventing students from referring to drawings that were silently dropped).
  - **Tier 2 — Soft Pedagogical/Misconception Check (logged to Langfuse/evals, never silently dropped):** Checks alignment with `representation_rules` and intended student misconceptions without censoring authentic K–12 math mistakes.
- **Latency Target:** Whiteboard narration, parallel GCS upload, and multimodal inference add ≤ 1–2 seconds over the text-only baseline in turn-based ADK mode.

#### Telemetry (Langfuse) & Paired Turn-by-Turn Research Export
- **Langfuse Trace Fields (Per Turn):** `board_version`, `current_turn_board_diff`, `focused_element_id`, raw LLM output vs. post-validation `whiteboard_actions`, `fallback_triggered`, `pedagogical_flags`, `prompt_template_version`, `scenario_version`, `thinking_level`, `thoughts_token_count`, `cached_content_token_count`, native thinking summary (when `include_thoughts=True` or eval-only mode is enabled), and canonical `snapshot_key`.
- **Paired Turn-by-Turn Research Export (Required for V1):** Single linear scan over ADK `session.events` joined with `public.simulation_session` metadata, exporting pseudonymized (`research_subject_id`) session header metadata (`scenario_snapshot`, model IDs + `thinking_level`s, `whiteboard_enabled`, `in_the_moment_feedback_enabled`, turn latencies) + turn records:
  `{turn_index, actor, utterance_text, focused_element_id, board_diff, board_version, snapshot_file, feedback_text, fallback_triggered}`
  available as JSON, CSV, or an **offline-safe ZIP bundle** (JSON + CSV + snapshot PNGs so exports never depend on remote URLs).
- **V1 Out of Scope:** Real-time simultaneous CRDT drawing, AI freehand pixel sketching, full LaTeX equation editors, and mobile/tablet optimization (desktop browser is the V1 target).

---

### 4.6 Final Production Hardening, Privacy/IRB & Resilience (PR 10)

Folded into a dedicated final PR once core features land:
1. **Security & AI Cost Guardrails:**
   - Validate WebSocket `Origin` header against `ALLOWED_ORIGINS` before accepting `/gemini-live/ws` (`CORSMiddleware` does not guard WebSocket upgrades).
   - Add rate limits on `/gemini-live/ws` and `/api/v1/sessions/{run_id}/summary-feedback`, plus per-user max concurrent Live WebSocket sessions (1–2) and per-session turn/duration/token caps.
   - Standardize invalid token/session failures in `auth.py` to uniform `401` (replacing `404`/`422` so errors never leak state and always trigger the frontend's 401 handler).
2. **IRB/FERPA Privacy & Study Reproducibility:**
   - Scrub raw emails from structured logs; emit opaque `research_subject_id` (not raw `user_id`) to Langfuse attributes.
   - Stamp `app_version` (git SHA), `prompt_template_version`, and resolved model names + `thinking_level`s onto `simulation_session` metadata.
   - Implement a cascade-delete helper (removing `public.simulation_session`, ADK `adk.sessions`/`adk.events`, and GCS prefix via `ArtifactStore.delete_prefix`) alongside GCS bucket retention lifecycle rules.
3. **Deployment, Terraform IaC & Hosting Hygiene:**
   - Manage GCP infrastructure declaratively in **`infra/terraform/`** (with `.terraform/`, `*.tfstate*`, and `*.tfvars` gitignored):
     - Private IAM-only **GCS artifacts bucket** (`uniform_bucket_level_access = true`, `public_access_prevention = "enforced"`, lifecycle retention rule, `roles/storage.objectAdmin` granted to the Cloud Run runtime service account), automatically populating `GCS_ARTIFACTS_BUCKET` on Cloud Run.
     - **Cloud Run service** env/secret wiring (populating `ALLOWED_ORIGINS` from the deployed App Engine URL, Secret Manager bindings, Cloud SQL attachment, `--min-instances=1` during active study/classroom windows, and regional vs. `global` Vertex AI endpoint configuration).
     - Race-free pre-deploy **Cloud Run Job** (`gcloud run jobs execute`) for expand-and-contract Alembic migrations.
   - Consolidate frontend hosting onto App Engine ([frontend/app.yaml](file:///Users/duncanrenfrow/Documents/Projects/rehearsed/frontend/app.yaml), retiring stale `firebase.json` rewrites if unused), verify `app.yaml` matches Angular's actual `dist/` build output path and serves static AudioWorklet JS files, and guarantee the SPA calls the Cloud Run API URL directly.
4. **Graceful Degradation & Rehearsal Feature Hooks:**
   - Codify non-fatal SSE degradations: TTS failure emits a `warning` without failing text; GCS upload failure proceeds with in-memory bytes + `BoardNarrator`; `inline_feedback` failure emits a soft warning and still completes `done`.
   - Include lightweight `turn_status` and `parent_turn_id` metadata fields in ADK turn events so **Session Resume / Past-Run Review** and **"Retry Turn"** can be enabled cheaply post-V1.

---

### 4.7 Pre-Refactor Test, Type-Check & Golden Eval Blueprint

1. **Test DB isolation, Postgres CI & deterministic quality gates (`backend/tests/conftest.py`, `.pre-commit-config.yaml`, `.github/workflows/`):**
   - Replace shared committed test state with per-test transactional rollback against a PostgreSQL service container in CI (catching `JSONB`, `asyncpg`, and Alembic issues early), plus `alembic check` (no unmigrated model drift) and single-head migration verification.
   - **Backend gates:** Sync `ty check` into GitHub Actions CI, add **`complexipy`** (cognitive complexity cap, e.g. `max-complexity-allowed = 15`, grandfathering legacy files via `[tool.complexipy]` and ratcheting down alongside `[tool.ty.src].exclude`), expand `ruff` (`ruff format --check`, `I`, `UP`, `ASYNC`, `T20`, `S`, `PLR0913` — pairing with `AGENTS.md` frozen `slots=True` parameter dataclasses), and add `uv lock --check` + `pip-audit` (PR 1) and `import-linter` (blocking router-to-router imports, PR 5b).
   - **Frontend gates:** Add `prettier --check` and `npm audit --audit-level=high` in PR 1, then upgrade to Node 24 LTS (`.nvmrc`, `frontend-ci.yml` on `24.x`) and add `angular-eslint` + `typescript-eslint` (`no-explicit-any`, `prefer-inject`, `OnPush`, template control flow & accessibility, folder boundaries, and `sonarjs/cognitive-complexity`), `knip` (dead code/unused deps), and Angular bundle budgets on Angular 22 in PR 2b.
   - **Repo-wide & DX:** Harden `.gitignore` (`.api_key`, `.env*.local`, `.env.test`, `.terraform/`, `*.tfstate*`, `*.tfvars`) and add `gitleaks` secret scanning in PR 1, and add **Hey API (`@hey-api/openapi-ts`)** offline OpenAPI → TypeScript DTOs + Angular SDK + `httpResource` codegen with a `git diff --exit-code` CI drift check in PR 2c. Run fast static checks (`ruff`, `ty`, `complexipy`, `eslint`, `prettier`, `gitleaks`) on `pre-commit` (<5 s) and heavier builds/tests (`pytest`, `ng build`, unit tests) on `pre-push` + GitHub Actions.
2. **Backend test additions (PRs 1–3):**
   - `tests/integration/test_api/test_scenario.py`, `test_admin.py`, `test_user_content.py`: full CRUD + 401/403 cross-tenant ownership matrix (covering `/gemini-live/summary-feedback`, `/chatbot/chat/stream`, and `copy_scenario_to_user`) + concurrent two-user scenario isolation.
   - `tests/integration/test_database/`: query coverage for `agents`, `scenarios`, `feedback`, `sessions`, and `llm_config` repositories prior to the `asyncpg` migration.
   - `tests/integration/test_api/test_gemini_live_api.py` + `tests/unit/test_services/test_gemini_live.py`: `TestClient.websocket_connect` tests covering `setup`-frame auth + timeout, audio/text relay, `tool_call`, `interrupted`, resumption, and teardown.
   - `tests/integration/test_api/test_classroom_contract.py`: multi-turn SSE contract tests faking only external AI/TTS boundaries (initial turn → named student → follow-up → inline feedback event → audio event → summary feedback).
3. **Frontend, Schema & E2E additions (PR 2a, PR 2b & PR 2c):**
   - Mocked `WebSocket` tests in `gemini-live.service.spec.ts` (including `interrupted` audio stop, reconnect, `setup` auth, and `generateSummaryFeedback`).
   - Behavioral tests in `classroom.spec.ts`, `one-on-one-conversation.spec.ts`, and `app.config.spec.ts`.
   - Offline FastAPI OpenAPI export + **Hey API (`@hey-api/openapi-ts` + `@hey-api/client-angular` + `@angular/common` `httpResources: true`)** with CI drift check (`git diff --exit-code`) in PR 2c to keep REST DTOs/SDKs and SSE/whiteboard payload types locked across Python and Angular.
   - Pay down `[tool.ty.src].exclude` as each backend module is touched.
   - 2 Playwright smoke E2E flows: (a) Login → Scenario Select → Classroom SSE turn + feedback; (b) 1-on-1 connect → text turn → summary feedback.
4. **Golden Pedagogical Eval Suite (`backend/evals/golden/`):**
   - Two scripted multi-turn conversations (*Systems of Linear Equations* and *Fish Tank*, 12–15 turns total) invoked directly against `ClassroomOrchestrator`.
   - Automated scoring for: **routing accuracy**, **persona & misconception fidelity** (Gemini LLM-as-judge + brevity checks), **guardrail trigger accuracy**, and **per-phase latency & token telemetry** (`stt_ms`, `guardrail_ms`, `router_ms`, `student_ttft_ms`, `student_total_ms`, `tts_ttfa_ms`, `e2e_audio_ms`, plus `usage_metadata.thoughts_token_count` and `usage_metadata.cached_content_token_count`) logged to Langfuse + structured logs.
   - Once PR 8 lands, extend with whiteboard turns scoring semantic primitive validity, structural safety, and offline error labels mirroring the MathemaTikZ taxonomy (`spatial_placement`, `geometric_or_proportional_constraint`, `pedagogical_diagram_convention`, `mathematical_relationship_preservation`).

---

### 4.8 Open Decisions & Locked-In Choices

1. **Primary classroom models & configurable `thinking_level` (PR 5a / PR 6 — Resolved):** Narrow the DB model seed (`llm_seed_data.py`) to just **`gemini-helium`** (default) and **`gemini-4-neon`** (retiring `gemini-4-carbon` and `gemini-4-hydrogen`), paired with a DB-backed, per-role `thinking_level` (`minimal` | `low` | `medium` | `high` | `xhigh`) stored on `agent_llm_config` and exposed in `AdminAppConfig` for live testing (`minimal` for ingress/guardrail/router, `low` for student & inline feedback, `medium` for summary feedback).
2. **Classroom voice audio input & streaming TTS (PR 6 — Resolved):** Retire `google-cloud-speech` (`SpeechToTextService`) in favor of a **single** async `gemini-helium` (`thinking_level="minimal"`) multimodal call combining audio transcription, input guardrail, and student routing (emitting `utterance_transcribed` upfront), and use **streaming TTS (`StreamingSynthesize`)** over SSE (`student_audio_chunk`) + streaming `student_text_delta` when `whiteboard_enabled=False`.
3. **Gemini Live model & backend (PR 7 — Resolved):** Target **`gemini-live-1`** via a `ConfiguredGemini` ADK subclass using a paid-tier AI Studio API key (`GEMINI_LIVE_BACKEND=ai_studio`) while keeping Classroom/TTS on Vertex AI, flipping to `vertexai` via env var once enabled on the GCP project (`gemini-live-duplex-1` noted for future evaluation), using binary WebSocket audio frames (20–40 ms PCM chunks) and tuned VAD.
4. **Whiteboard image serving & ADK storage (PR 5a / PR 8 — Resolved):** Stay on **Cloud SQL (Postgres)** with ADK's built-in `DatabaseSessionService` (`adk` schema, sized pools, two short lock transactions per turn) rather than Firestore, and serve whiteboard snapshots through an **authenticated FastAPI proxy route** (`GET /api/v1/sessions/{run_id}/artifacts/{turn_id}`) instead of GCS signed URLs.
5. **Whiteboard library (PR 8):** Confirm **Konva.js + Rough.js** vs. embedding Excalidraw/tldraw.
6. **Multi-Session Live Classroom Pool (PR 11):** Confirm shipping **SSE + streaming TTS** as the primary multi-student classroom voice mode (PR 6) and gating Multi-Session ADK Live behind a post-V1 spike.
7. **DrawEduMath grounding (Non-Commercial Research Only):** Because the Hugging Face DrawEduMath dataset is licensed **CC-BY-NC-4.0**, keep it strictly out of core product code and default database seeds; use it only as an optional external reference when authoring non-commercial research scenario templates (e.g., ZDM study) and offline eval fixtures.
8. **In-app Turn History Viewer:** Paired turn-by-turn JSON/CSV/ZIP export is in scope for V1 (PR 8); confirm keeping a read-only in-app Turn History scrubber deferred to post-V1 (ADK's append-only `events` table, canonical GCS keys, and `turn_status`/`parent_turn_id` hooks make it straightforward to add later).
