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
- Remove each refactored file from `[tool.ty.src].exclude` as part of its PR, and generate TypeScript DTOs from OpenAPI (`openapi-typescript`) so backend/frontend contracts never drift.

### Area B: Lean Modularity & Stateless Cloud Run Foundations
- **Keep abstractions lean (3 real seams, not speculative wrappers):** Wire dependencies in `main.py` lifespan + FastAPI `Depends` only at boundaries that genuinely vary or need test doubles:
  1. **AI Orchestration (`ClassroomOrchestrator` + ADK Runner boundary)** — faked cleanly in contract tests.
  2. **Object Storage (`ArtifactStore`)** — GCS in production (storing canonical `gs://` object keys and minting short-lived signed URLs on read), in-memory/tempdir in tests.
  3. **Voice Synthesis (`TextToSpeech`)** — for turn-based classroom voice synthesis.
- **Use request-scoped `AsyncSession` (Unit of Work)** via FastAPI `Depends` instead of a global engine singleton or a 7-repo `DataStore` wrapper, ensuring multi-table operations (`copy_scenario_to_user`, session creation) commit atomically.
- **Delete process-local caching & cross-router invalidation:** Drop in-memory caching of scenarios, agents, and LLM configs (reading them fresh from Postgres takes ~3–5 ms per turn). Delete `invalidate_scenario()` / `invalidate_models()` and all router-to-router imports—admin edits take effect immediately across every Cloud Run container.
- **Pure `BoardNarrator` helper:** A deterministic, zero-latency Python compiler shared across turn-based ADK, live ADK, and `FeedbackService` to translate structured whiteboard state and turn diffs into relationship-explicit mathematical descriptions (and also feed an Angular `aria-live` region for screen-reader accessibility).

### Area C: Multi-User Correctness, Security & Operational Hygiene
- Delete the global `current_scenario` variable; persist `scenario_id`, an immutable `scenario_snapshot` (for research provenance if a scenario is edited mid-study), and `orchestrator_backend` (for clean LangGraph → ADK session cutover) on Rehearsed's `public.session` table via Alembic.
- Enforce `scenario.owner_id is None or scenario.owner_id == user.id` across **all** scenario-touching endpoints: `/scenario/get-all`, `/scenario/get-by-id/{id}`, `copy_scenario_to_user`, `/chatbot/chat`, `/chatbot/chat/stream`, `/chatbot/messages`, `/gemini-live/ws`, and `/gemini-live/summary-feedback`.
- Tighten CORS (`ALLOWED_ORIGINS` must be explicit origins when `allow_credentials=True`), fix the hardcoded production database name in `DatabaseService._get_connection_url()`, migrate to async SQLAlchemy (`asyncpg`), add Uvicorn `--proxy-headers` and `--timeout-graceful-shutdown`, move dev packages out of production `pyproject.toml` dependencies, unify Docker onto `uv sync --frozen --no-dev` with a non-root user, move seeding to an idempotent CLI command, and consolidate duplicate `admin.py`/`user_content.py` CRUD.
- Fix frontend reliability bugs and modernize to **Angular 22**: strip MP3 blobs from `localStorage`, chain `login()` → `createSession()`, add explicit UI states for reconnects/mic denial/board sync errors, step Angular/Material from `20 → 21 → 22` (TypeScript 6+, Node 22.22.3+/24+, `OnPush`-by-default/zoneless-ready, lazy-loaded feature routes), and adopt **Signal Forms (`@angular/forms/signals`)** across login, registration, and Material edit dialogs.

### Area D: Go All-In on Google ADK (`DatabaseSessionService`) + SSE Streaming + Guardrails
- **Single Source of Truth in ADK:** Use ADK's `DatabaseSessionService` (isolated in a dedicated `adk` PostgreSQL schema so it never collides with Rehearsed's `public.session` auth table or Alembic migrations) as the **single unified session & event store** for conversation turns, whiteboard state (`session.state["whiteboard"]`), turn diffs, GCS snapshot keys, and async inline feedback (persisted via `session_service.append_event(...)`). No separate `session_whiteboard_history` table or split-brain storage.
- **SSE (`StreamingMode.SSE`) for Turn-Based Classrooms:** Stream each classroom turn from FastAPI to Angular over a single `POST` Server-Sent Events stream (consumed via `fetch()` + `ReadableStream` with `Authorization: Bearer` headers, `X-Accel-Buffering: no`):
  1. `student_text` (streamed or structured response + validated `whiteboard_ops`)
  2. `student_audio` (synthesized TTS audio in the student's voice)
  3. `inline_feedback` (emitted as soon as the parallel feedback call finishes and appended to ADK via `append_event`)
  4. `done`
  This **completely eliminates** `feedback_cache`, `tts_audio_cache`, `/feedback/{id}`, `/tts/{id}`, client polling loops, and any need for Redis—keeping Cloud Run 100% stateless.
- **Deterministic Guardrails & Fast Routing:**
  - Run teacher input appropriateness guardrails in ADK's **`before_agent_callback`** (once per turn—*not* `before_model_callback`, which re-fires on tool follow-ups/retries).
  - Add an **unambiguous 0 ms fast-path router** (explicit UI `target_agent_id` click or unambiguous single-student vocative address; anything referencing multiple students or ambiguous falls back to the lightweight classifier).
  - Fix double-history stuffing in `pick_answering_student.py`, drop unused `duckduckgo_search` tool bindings, and optionally pass recorded classroom voice clips directly to Gemini multimodal audio input so we can retire blocking `google-cloud-speech`.

### Area E: Live Voice via ADK `Runner.run_live()` + WebSockets
- **Transport split is explicit and clean:**
  - **Turn-based classrooms** use **HTTP + SSE (`StreamingMode.SSE`)** over ADK `Runner.run_async()`.
  - **Real-time 1-on-1 voice** uses **WebSockets** between Angular ↔ FastAPI (required for bidirectional 16 kHz mic uplink, 24 kHz audio downlink, and instant barge-in), while FastAPI delegates upstream Gemini Live API WebSocket management to **ADK's `Runner.run_live()` + `LiveRequestQueue` (`StreamingMode.BIDI`)**.
- Moving 1-on-1 Live onto ADK `Runner.run_live()` lets us retire the custom `GeminiLiveSession` wrapper, share the exact same `DatabaseSessionService` (`adk` schema), `BoardNarrator`, and whiteboard tools across both Classroom and 1-on-1 modes, and get unified OTel/Langfuse tracing.
- Harden 1-on-1 Live UX: move JWT auth from `?token=` into the first `setup` frame (with a strict 5 s pre-auth timeout and frame-size cap), handle `interrupted` events to immediately stop queued Web Audio nodes, enable `session_resumption` + `context_window_compression`, add idle-silence auto-disconnect + max session duration caps, and revoke AudioWorklet Blob URLs.
- **Pragmatic Classroom Voice Strategy:** Classroom SSE + streaming TTS (Area D) already supports 2–20+ distinct student voices cleanly without VAD/routing collisions, works with deterministic whiteboard turns, and scales horizontally on Cloud Run. Keep a **Multi-Session ADK Live Pool** as an optional, spike-gated Phase 2 enhancement (only pursued if SSE + streaming TTS doesn't meet naturalness/latency goals after validating VAD gating, `send_client_content` interleaving, partial-drop recovery, and 3–4× cost/quota).

### Area F: Interactive Shared Whiteboard (ADK-Native, Turn-Based First, Live-Compatible)
- **Ship Turn-Based ADK Whiteboard First:** Build the whiteboard core as a transport-agnostic subsystem backed directly by ADK `session.state["whiteboard"]` + ADK `Event`s so V1 ships on turn-based classrooms (PR 8) and plugs straight into 1-on-1 ADK Live (`Runner.run_live()` + `NON_BLOCKING` function calls) in PR 9 with zero rewrite.
- **Angular Canvas (Konva.js + Rough.js) with 100% Frontend-Owned Layout:**
  - Logical virtual coordinate space (e.g., `1200×800`) scaled for HiDPI/resize so drawings never misalign across screens.
  - **Turn-0 Seed State** (`scenario.initial_whiteboard_state`), minimal desktop-first teacher toolbar (pen, text, eraser, undo/redo, clear, **Pin/Select (`focused_element_id`)** pointing proxy, and **Scenario Primitives**).
  - **V1 Primitives (Start Focused):** `equal_groups` and `coordinate_plane` (matching our two golden eval scenarios *Fish Tank* and *Systems of Linear Equations*), extensible to `number_line`, `array`, and `counters`.
  - **Visual Distinction & Authentic Imperfections:** Student primitives render in each student's `display_text_color` with Rough.js hand-drawn style and optional imperfection flags (`missing_labels`, `unequal_spacing`, `crossed_out`).
- **Server-Authoritative State, Lossless Refresh & Canonical GCS Keys:**
  - Server owns `session.state["whiteboard"]` with a monotonic `board_version` and idempotent `turn_id`s. Angular submits teacher ops (`board_diff` + `base_version`) and simplified freehand stroke vectors (so mid-session refreshes restore both primitives *and* teacher freehand ink).
  - Keep `session.state` small (current state only); ADK's append-only `events` table serves as the non-destructive `board_history` (explicitly logging `erase`, `clear_board`, and teacher overwrites of student objects).
  - Upload compressed PNG/JPEG snapshots to GCS **concurrently** (`asyncio.gather`) with LLM inference so GCS adds 0 ms to turn latency. Store **canonical object keys** (`gs://bucket/...`) in ADK events/Langfuse and mint short-lived signed URLs on read (or bundle PNGs in an offline ZIP export).
- **Structural vs. Pedagogical Validation:**
  - **Hard structural/render-safety validator (fallback to dialogue-only):** finite numbers, valid primitive types/IDs, bounded counts/coords (e.g., `1 <= item_count <= 50`), op cap ≤ 10.
  - **Soft pedagogical/misconception consistency check (logged to Langfuse, not hard-blocked):** ensures authentic K–12 student math mistakes are preserved rather than silently censored.
- **Independent Study Toggles, Langfuse Auditability & Paired Research Export:**
  - Gate `whiteboard_enabled` and `in_the_moment_feedback_enabled` independently per scenario; log raw vs. post-validation actions, `fallback_triggered`, `internal_reasoning`, prompt/scenario versions, and canonical GCS keys to Langfuse.
  - Provide a **Paired Turn-by-Turn Research Export** reading directly from ADK `session.events` + `public.session` metadata, returning pseudonymized (`research_subject_id`) JSON/CSV or an offline-safe ZIP bundle (JSON + CSV + referenced PNGs).

---

## Section 3: Suggested PR Roadmap (In Order)

Each PR is independently reviewable and keeps `main` deployable at every step.

| PR # | Title | Area | Plain-English Goal | Dependencies / Risk | Exit Criteria |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **PR 1** | Test DB isolation, Postgres CI & Alembic baseline | Test Hardening & Ops | Fix per-test DB isolation, add a PostgreSQL service container in CI, initialize Alembic migrations (removing `create_all()` from app startup), and add pre-deploy migration runner. | None (Low) | Clean baseline Alembic migration runs on fresh & existing DBs; Postgres CI job green. |
| **PR 2** | Backend API/WS tests & Frontend core behavioral tests | Test Hardening | Cover Scenario, Admin, User-Content CRUD + authZ, DB repositories, and `/gemini-live/ws`; replace frontend `should create` stubs on Classroom, 1-on-1, `GeminiLiveService`, and interceptors + Playwright smoke suite. | PR 1 (Low) | Backend repo/API/WS and frontend Classroom/Live coverage >80%; scenario privacy leaks documented by tests. |
| **PR 3** | API-boundary classroom contract tests & golden pedagogical eval suite | Test Hardening | Write multi-turn classroom contract tests (faking only external AI/TTS) and a 12–15 turn math-scenario eval harness (*Systems of Linear Equations*, *Fish Tank*) scoring routing, persona fidelity, guardrails, and latency. | PR 1 (Low) | Baseline LangGraph eval scores & p50/p95 latencies recorded; contract tests pass without mocking LangGraph internals. |
| **PR 4** | Fix critical bugs & security leaks | Bug Fixes & Security | Delete global `current_scenario`; add `session.scenario_id` + `scenario_snapshot` + `orchestrator_backend` via Alembic; enforce scenario ownership on *all* endpoints (incl. `/gemini-live/summary-feedback`, `/chatbot/chat/stream`, `copy_scenario_to_user`); fix CORS `*` + credentials; strip MP3s from `localStorage`; chain `login()` → `createSession()`. | PR 1, PR 2 (Low–Med) | Concurrent two-user test passes; cross-tenant authZ matrix passes; zero `QuotaExceededError` or login 401 race. |
| **PR 5** | Async SQLAlchemy (`asyncpg`), Unit-of-Work DI, Angular 22 + Signal Forms & Ops Cleanup | Modularity & Ops | Migrate DB to async `asyncpg` + request-scoped `AsyncSession`; fix hardcoded prod DB URL; add `ArtifactStore` + `TextToSpeech` protocols; drop cross-router cache invalidation; deduplicate `admin.py`/`user_content.py` CRUD; CLI seeding; move dev deps out of prod `pyproject.toml`; non-root `uv` Dockerfile with `--proxy-headers` & graceful shutdown; add scenario whiteboard/feedback config columns via Alembic; upgrade Angular/Material `20 → 21 → 22` (TS 6+, lazy routes, zoneless-ready) and migrate dialogs/auth forms to **Signal Forms (`@angular/forms/signals`)**. | PR 2, PR 4 (Med) | Event loop unblocked under concurrent load; ~1,200+ lines of duplicate CRUD removed; refactored files removed from `[tool.ty.src].exclude`; Angular 22 build & behavioral tests green with Signal Forms. |
| **PR 6** | Migrate Turn-Based Classroom to Google ADK + SSE Streaming + Guardrails | All-In ADK & SSE | Implement `ADKClassroomOrchestrator` on `DatabaseSessionService` (`adk` Postgres schema); expose `POST /chatbot/turn` SSE stream (`student_text`, `student_audio`, `inline_feedback`, `done`); add `before_agent_callback` input guardrail + unambiguous 0 ms fast-path router; fix double-history prompt & unused tool bindings; pin `session.orchestrator_backend` for clean cutover; delete `feedback_cache`, `tts_audio_cache`, and LangGraph once verified. | PR 3, PR 5 (Med–High) | Same contract tests pass on ADK; golden evals match/beat LangGraph with lower latency & active guardrails; multi-instance Cloud Run works with zero polling caches. |
| **PR 7** | Migrate 1-on-1 Gemini Live to ADK `Runner.run_live()` + Live UX Hardening | ADK Live Voice | Port `/gemini-live/ws` to ADK `Runner.run_live()` + `LiveRequestQueue` (`StreamingMode.BIDI`) sharing `DatabaseSessionService`; move WS auth into `setup` frame (with 5 s timeout & size cap); handle `interrupted` audio cutoff; enable `session_resumption` + `context_window_compression`; add idle/max-duration caps; unify OTel/Langfuse flush in `lifespan`; revoke AudioWorklet Blob URLs. | PR 2, PR 6 (Med) | Barge-in stops queued audio immediately; >15-min sessions resume seamlessly; 1-on-1 transcripts persist directly in ADK `DatabaseSessionService`. |
| **PR 8** | Turn-Based Interactive Shared Whiteboard in ADK + Paired Research Export | Whiteboard (V1) | Build Angular Konva.js/Rough.js whiteboard (HiDPI virtual coords, Turn-0 seed, toolbar, `focused_element_id` pin, V1 primitives `equal_groups` & `coordinate_plane` + freehand vectors, `aria-live` accessibility); server-authoritative `board_version` in ADK `session.state`; `BoardNarrator`; parallel GCS uploads (`gs://` keys); structural vs. pedagogical validation + dialogue-only fallback; Langfuse telemetry; ADK-event-backed Paired JSON/CSV/ZIP Research Export; OpenAPI→TS codegen. | PR 6 (Med–High) | Teacher draws/stamps/pins → student responds over SSE with dialogue + validated board ops; browser refresh restores primitives + freehand ink; independent feature toggles verified; latency overhead ≤ 2–3 s; offline ZIP/CSV/JSON export verified. |
| **PR 9** | Connect Interactive Whiteboard to 1-on-1 ADK Live | Live Voice + Whiteboard | Expose the same semantic whiteboard primitives as `NON_BLOCKING` ADK tools inside `Runner.run_live()` with `board_version` conflict handling so students draw progressively while speaking; sync teacher `pointerup` diffs + snapshots into `LiveRequestQueue`. | PR 7, PR 8 (Med) | Teacher draws in 1-on-1 Live → student interprets accurately and draws back while talking; turns & snapshots export cleanly via the same ADK export pipeline. |
| **PR 10** *(Optional / Spike-Gated)* | Multi-Session ADK Live Classroom Pool | Classroom Live | *Only if PR 6 SSE + streaming TTS classroom voice doesn't meet naturalness/latency goals.* Preceded by a spike validating VAD gating (`automatic_activity_detection`), `send_client_content` interleaving, partial-session drop recovery, and 3–4× quota/cost on target Vertex AI / Developer API. | PR 8, PR 9 (High) | Spike passes all criteria; 2–4 distinct student voices respond sub-second with whiteboard sync and clean partial-failure recovery. |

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


@dataclass(frozen=True)
class WhiteboardContext:
    image_bytes: bytes | None = None        # compressed PNG/JPEG (validated ≤ 2 MB)
    snapshot_key: str | None = None         # canonical gs://bucket/key (never a signed URL)
    base_version: int = 0                   # optimistic concurrency version from client
    board_diff: list[dict[str, Any]] = field(default_factory=list)
    freehand_strokes: list[dict[str, Any]] = field(default_factory=list)
    focused_element_id: str | None = None
    narrated_board: str = ""                # deterministic output from BoardNarrator


@dataclass(frozen=True)
class TurnStreamEvent:
    """Typed events emitted over SSE on POST /api/v1/chatbot/turn."""
    type: Literal[
        "guardrail_blocked",
        "student_delta",
        "student_response",
        "student_audio",
        "inline_feedback",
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
from app.core.domain import TurnStreamEvent, WhiteboardContext


class ClassroomOrchestrator(Protocol):
    async def stream_turn(
        self,
        *,
        session_id: str,
        user_id: int,
        scenario_id: int,
        turn_id: str,
        teacher_text: str | None = None,
        teacher_audio: bytes | None = None,
        target_agent_id: str | None = None,
        whiteboard: WhiteboardContext | None = None,
    ) -> AsyncIterator[TurnStreamEvent]: ...

    async def get_session_snapshot(self, session_id: str, user_id: int) -> dict: ...
    async def clear_session(self, session_id: str, user_id: int) -> None: ...


class ArtifactStore(Protocol):
    async def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        """Upload bytes and return canonical storage key (e.g. gs://bucket/key)."""
        ...

    async def get_bytes(self, key: str) -> bytes: ...
    async def get_signed_url(self, key: str, *, ttl_seconds: int = 900) -> str: ...


class TextToSpeech(Protocol):
    async def synthesize(self, *, prompt: str, text: str, voice_name: str) -> bytes: ...
```

#### Composition Root & Unit-of-Work (`backend/app/main.py` & `backend/app/api/v1/deps.py`)
- Initialize shared resources once in FastAPI `lifespan` (`async_engine`, `async_sessionmaker`, ADK `DatabaseSessionService` pointed at the `adk` schema, `ArtifactStore`, `TextToSpeech`, OTel/Langfuse exporter) and cleanly shut them down/flush on exit.
- Inject a **request-scoped `AsyncSession`** via `Depends(get_db_session)` so multi-table writes (such as `copy_scenario_to_user`) execute inside a single atomic transaction instead of multiple `session.commit()` calls.
- Load scenario, agents, and LLM model names directly from PostgreSQL per turn (`selectinload`, ~3–5 ms)—eliminating all in-memory scenario/LLM caches and cross-router `invalidate_*()` calls.
- Tests override `get_orchestrator`, `get_artifact_store`, or `get_tts` via `app.dependency_overrides` and test DB repositories directly against Postgres with per-test rollback.

---

### 4.2 Multi-User Correctness, Security, Async I/O & Stateless Cloud Run

1. **Alembic-first schema management & clean ADK schema isolation:**
   - Remove `SQLModel.metadata.create_all()` from app startup; manage all `public.*` tables exclusively via Alembic migrations executed as a pre-deploy step.
   - Keep `public.session` as Rehearsed's **thin auth, ownership, and provenance index** (`id`, `user_id`, `scenario_id`, `scenario_snapshot: JSONB`, `orchestrator_backend`, `research_subject_id`, `created_at`), sharing the same `session_id` UUID with ADK.
   - Configure ADK's `DatabaseSessionService` to use a separate PostgreSQL schema (`adk`) so ADK's `sessions`/`events`/`app_states`/`user_states` tables never collide with `public.session` or Alembic diffs.
   - Add per-scenario configuration columns via Alembic: `whiteboard_enabled: bool`, `in_the_moment_feedback_enabled: bool`, `initial_whiteboard_state: JSONB`, and `representation_rules: text`. Use SQLAlchemy `.with_variant(JSON(), "sqlite")` if any lightweight unit tests still run on SQLite, while running integration tests against Postgres in CI.
2. **Complete authorization & security hardening:**
   - Remove `ScenarioRepository.current_scenario`, `get_current_scenario()`, and `set_scenario()`.
   - Enforce `scenario.owner_id is None or scenario.owner_id == user.id` on `GET /scenario/get-by-id/{id}`, `copy_scenario_to_user`, `POST /chatbot/turn`, `GET /chatbot/messages`, `/gemini-live/ws`, and `POST /gemini-live/summary-feedback`.
   - Fix `GET /scenario/get-all` when unauthenticated to filter `Scenario.owner_id.is_(None)`.
   - Replace `ALLOWED_ORIGINS=["*"]` default with explicit configured origins whenever `allow_credentials=True`.
   - Enforce payload limits on whiteboard uploads (≤ 2 MB image, magic-byte PNG/JPEG check, EXIF strip, element/stroke count caps) and sanitize/delimit teacher-typed whiteboard labels before `BoardNarrator` injects them into prompts.
3. **Non-blocking async I/O & Cloud Run production readiness:**
   - Migrate `DatabaseService` from sync `psycopg2` to `sqlalchemy.ext.asyncio.create_async_engine` (`asyncpg`), fixing the hardcoded `@/rehearsed` production DB name to use `settings.POSTGRES_DB` and verifying Cloud SQL Unix socket syntax (`postgresql+asyncpg://user:pass@/db?host=/cloudsql/...`).
   - Run Uvicorn with `--proxy-headers --forwarded-allow-ips="*"` (so `slowapi` sees real client IPs behind Cloud Run's load balancer) and `--timeout-graceful-shutdown 30` (so in-flight SSE/WebSockets drain cleanly on deploy). Back rate limiting with shared storage or Cloud Armor for multi-instance accuracy.
   - Move dev tools (`black`, `pylint`, `mypy`, `isort`, `pytest-cov`) out of production `dependencies` in `pyproject.toml`, standardize on `ruff` + `ty`, and build the container via `uv sync --frozen --no-dev` running as a non-root user.
4. **Frontend fixes & Angular 22 + Signal Forms upgrade:**
   - `chat-graph.service.ts`: Strip `audio_base64` before writing to `localStorage`; hold audio in an in-memory `Map<string, string>` (with size eviction); wrap `localStorage.setItem` in `try/catch`.
   - `auth.service.ts`: Replace fire-and-forget `tap(() => this.createSession().subscribe())` with `switchMap(() => this.createSession())`.
   - Consume turn-based SSE via `fetch()` + `ReadableStream` (sending `Authorization: Bearer` headers—never query-string tokens) with client-generated idempotency `turn_id`s to prevent double-submit duplicates.
   - **Upgrade Angular & Angular Material `20 → 21 → 22`:** Bump Node floor (`^22.22.3` or `^24.15.0`) and TypeScript 6+, run Angular's automated signal schematics (`@angular/core:signal-input-migration`, `output-migration`, `signal-queries-migration`), lazy-load feature routes (`loadComponent`), replace manual `GET` `.subscribe()` fetches incrementally with `httpResource()`/`rxResource()`, adopt Angular 22's `OnPush`-by-default / zoneless change detection (removing `zone.js` once components are signal-driven), and migrate auth + Material edit dialogs (`edit-scenario-dialog`, `edit-agent-dialog`, `edit-feedback-dialog`, `edit-personality-dialog`, `edit-user-dialog`) from untyped `FormGroup` to **Signal Forms (`@angular/forms/signals`)** (`signal()` model + `form()` + `[formField]` + schema validators). *(Optionally migrate Karma → Vitest during the v22 upgrade for faster CI runs.)*

---

### 4.3 All-In Google ADK Turn-Based Classroom + SSE Streaming

```mermaid
flowchart LR
    T["Teacher Turn (Text/Audio + Board Ops + Pin + Image)"] --> V["Apply Ops & Bump board_version"]
    V --> BN["BoardNarrator (0 ms) + Parallel GCS Snapshot Upload"]
    BN --> G1["ADK before_agent_callback (Input Guardrail)"]
    G1 -- "Blocked" --> R0["SSE guardrail_blocked + done"]
    G1 -- "Allowed" --> RT{"Unambiguous Fast-Path Router"}
    RT -- "UI Click / Single Vocative (0 ms)" --> S["Selected Student ADK Agent"]
    RT -- "Ambiguous / Multi-Name" --> RC["Lightweight Choice Classifier"] --> S
    S --> G2["Structural Validator (Hard) + Pedagogical Check (Soft Log)"]
    G2 --> SSE1["SSE student_response (Dialogue + Validated Board Ops)"]
    SSE1 --> TTS["Parallel TTS -> SSE student_audio"]
    BN -. "If in_the_moment_feedback_enabled" .-> FB["Parallel Inline Feedback -> append_event + SSE inline_feedback"]
```

- **Why SSE (`StreamingMode.SSE`) fits ADK and Cloud Run:**
  - ADK's `Runner.run_async()` natively yields structured `Event`s as they happen. Exposing `POST /api/v1/chatbot/turn` as a `StreamingResponse(..., media_type="text/event-stream")` with `Cache-Control: no-cache` and `X-Accel-Buffering: no` streams `student_response`, `student_audio`, and `inline_feedback` over the **same HTTP request**, deleting `feedback_cache`, `tts_audio_cache`, and client polling completely.
- **Unified ADK Persistence (`adk` schema):**
  - ADK's `DatabaseSessionService` stores all conversation events and `session.state["whiteboard"]`.
  - All out-of-band updates (async `inline_feedback` completing after the student reply, or teacher-initiated `clear_board` between turns) are persisted via `await session_service.append_event(session, Event(author="system", custom_metadata=..., actions=EventActions(state_delta=...)))` so ADK's event log stays atomic and authoritative.
  - Because `public.session.orchestrator_backend` pins each session at creation time (`"langgraph"` vs `"adk"`), in-flight LangGraph sessions finish cleanly during rollout before LangGraph is deleted.
- **Guardrails in the right ADK hook:**
  - Teacher input appropriateness runs in **`before_agent_callback`** (executes once per turn before invoking the student agent; if blocked, short-circuits and emits `guardrail_blocked`). Do *not* place it in `before_model_callback`, which re-fires on internal tool-call loops or retries.
  - Output hygiene (non-empty text, grade-appropriate brevity, stripping accidental `[StudentName]:` self-prefixes) and **structural whiteboard validation** run after the student response before committing `board_version` and streaming `student_response`.
- **Latency & audio simplification:**
  - Upload PNG/JPEG snapshots to GCS concurrently with LLM inference (`asyncio.gather`) while passing raw in-memory bytes to the multimodal student model—adding **0 ms** GCS latency to the turn critical path.
  - Eliminate double-history prompt injection in `pick_answering_student.py` and remove unused `duckduckgo_search` tool bindings.
  - Unambiguous 0 ms fast-path router checks explicit `target_agent_id` UI clicks or unambiguous single-student vocative address (e.g., `"^Ash[,:]"` when no other student is named); multi-student references (*"Ash, what do you think of Sage's graph?"*) fall back to the classifier.
  - Because Gemini natively understands audio bytes (`Part.from_bytes`), recorded teacher voice clips can be passed directly to Gemini instead of requiring a separate blocking `google-cloud-speech` round-trip.

---

### 4.4 Live Voice via ADK `Runner.run_live()` + WebSockets

- **Transport architecture (1-on-1 Live Voice):**
  - **Angular ↔ FastAPI:** Full-duplex **WebSocket** (`/api/v1/gemini-live/ws`) for streaming 16 kHz PCM mic audio up, 24 kHz PCM audio down, instant `interrupted` barge-in frames, and live whiteboard sync. (Cloud Run supports WebSockets up to 60 min; configure service request timeout accordingly.)
  - **FastAPI ↔ Gemini Live API:** Managed by **ADK `Runner.run_live()` + `LiveRequestQueue` (`StreamingMode.BIDI`)** using the same `DatabaseSessionService` (`adk` schema), `BoardNarrator`, and `NON_BLOCKING` whiteboard tools—retiring the custom `GeminiLiveSession` class in `backend/app/services/gemini_live.py`.
- **WebSocket security & session resilience:**
  - Move JWT authentication out of `?token=...` into the first `{ "type": "setup", "token": "...", "scenario_id": ..., "agent_id": ... }` frame. Enforce a **5-second pre-auth timeout**, reject any non-`setup` frames before auth completes, verify `scenario.owner_id`, and cap WebSocket message frame sizes.
  - Handle `interrupted` events in `GeminiLiveService` by stopping all scheduled `AudioBufferSourceNode`s and resetting `nextPlaybackTime = 0`.
  - Enable `session_resumption` (persisting resumption handles for transparent reconnect past ~10–15 min), `context_window_compression` (preventing audio context overflow), explicit `language_code="en-US"`, idle-silence auto-disconnect (e.g., 5 min), and max session duration caps for cost control.
  - Revoke AudioWorklet Blob URLs on stop/disconnect, and flush OTel/Langfuse via batch export + `lifespan` shutdown rather than blocking per-disconnect `flush()`.
- **Multi-Student Classroom Voice Strategy:**
  - **Primary (PR 6):** Classroom SSE + streaming TTS provides distinct voices for 2–20+ students with zero VAD collisions, clean turn-ordered whiteboard updates, and effortless horizontal scaling.
  - **Optional Phase 2 (PR 10, Spike-Gated):** A Multi-Session ADK Live Pool (1 Live session per student for 2–4 students) introduces significant protocol complexity (server-side VAD vs. turn-routing races, `send_realtime_input` vs. `send_client_content` interleaving, 3–4× concurrent Live quotas/cost, and 1-of-$N$ reconnect failure modes). Only build PR 10 after a dedicated spike validates VAD gating (`automatic_activity_detection`), interleaving, and cost on the target Vertex AI / Developer API endpoint.

---

### 4.5 Interactive Shared Whiteboard (ADK-Native Design)

The whiteboard is built as a **transport-agnostic subsystem** stored inside ADK `session.state` + `Event`s, shipping first on **turn-based ADK + SSE (PR 8)** and connecting to **1-on-1 ADK Live (PR 9)** without rewriting the canvas, narrator, or storage stack.

#### Frontend Canvas & 100% Deterministic Layout Ownership (Angular + Konva.js + Rough.js)
- **Konva.js + Rough.js** inside a dedicated Angular `WhiteboardComponent`:
  - **Logical Coordinate Space & HiDPI Scaling:** Normalize all coordinates to a fixed logical canvas (e.g., `1200×800`) scaled to the container and `devicePixelRatio` so primitives and freehand ink stay aligned across window resizes and screen sizes.
  - **Turn-0 Seed State:** Load `scenario.initial_whiteboard_state` (tagged `created_by: "task_seed"`) into `session.state["whiteboard"]` at session start.
  - **Teacher Toolbar (Minimal, Desktop-First):** Freehand pen (2–3 colors), text/label tool, eraser, undo/redo, clear board, **Pin / Highlight / Select (`focused_element_id`)** pointing proxy, and **Scenario Primitives / Stamps**.
  - **Deterministic Frontend Layout Ownership:** Angular owns 100% of pixel positioning for structured primitives. The backend emits pure semantic mathematical parameters:
    - **V1 Primitives:** `equal_groups` (e.g., `add_group(item_count=3, label="Tank 1")`) and `coordinate_plane` (e.g., `plot_linear_equation(slope, y_intercept, label)`), plus semantic annotations (`update_element`, `label_element`, `highlight`, `link_color`, `no_change`). Extensible to `number_line`, `array`, and `counters` once V1 schemas stabilize.
  - **Visual Distinction & Authentic Student Imperfections:** Render student primitives in each student's `display_text_color` with Rough.js hand-drawn styling (teacher marks stay crisp) and optional semantic imperfection flags (`missing_labels`, `unequal_spacing`, `crossed_out`).
  - **Accessibility:** Pipe `BoardNarrator`'s text summary into an `aria-live="polite"` region alongside the Konva canvas.

#### Server-Authoritative State, Lossless Refresh & Canonical GCS Keys
- **Single Source of Truth in ADK:**
  - `session.state["whiteboard"]` stores the compact **current** state only: `{ "board_version": 4, "template": "equal_groups", "elements": [...], "freehand_strokes": [...] }` (with simplified/capped polylines so refreshing the browser restores both structured primitives *and* teacher freehand ink).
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
  - **Optimistic Concurrency & Idempotency:** Angular sends teacher ops (`board_diff`), `base_version`, `focused_element_id`, simplified freehand delta, and `turn_id`—not the full authoritative state. The server validates `base_version`, applies ops transactionally, bumps `board_version`, computes the canonical diff, and returns the authoritative updated state.
  - **Non-Destructive History in ADK `events`:** Every teacher/student turn—including `erase`, `clear_board`, and teacher overwrites of student objects—is appended to ADK's `events` table with `{ turn_id, board_version, focused_element_id, board_diff, snapshot_key }`.
- **Canonical GCS Keys (`ArtifactStore`):**
  - Upload compressed PNG/JPEG snapshots to a private IAM-only GCS bucket with configured retention/lifecycle policies.
  - Store **only canonical keys** (`gs://bucket/sessions/{session_id}/turn_{n}.png`) in ADK events and Langfuse—never raw Base64 blobs and never expiring pre-signed URLs. Mint short-lived signed URLs on demand for UI display, or package PNGs directly into downloadable export ZIPs.

#### Input & Output Pipelines (BoardNarrator + Two-Tier Validation)
- **Deterministic `BoardNarrator`:** Compiles `current_board_state`, `current_turn_board_diff` (explicitly separated from prior history), and `focused_element_id` into a relationship-explicit mathematical description (e.g., *"Board contains 4 equal-group containers; Tank 1 has 3 fish, is pinned/highlighted by the teacher this turn, and is linked to divisor 3 in 12 ÷ 3 = 4"*). Passed alongside the in-memory compressed snapshot image (for teacher freehand sketches) and `scenario.representation_rules`.
- **Student Output & Two-Tier Validation:**
  - **Turn-Based ADK (PR 8):** Student ADK agent returns a Pydantic structured payload `{dialogue, whiteboard_actions, focused_element_id?, internal_reasoning?, template_rule_triggered?}` (audit fields stripped before SSE emission and logged only to Langfuse).
  - **1-on-1 ADK Live (PR 9):** Same semantic primitive schemas exposed as `NON_BLOCKING` ADK function tools (`draw_on_whiteboard`) with server-side `board_version` merge.
  - **Tier 1 — Hard Structural/Render-Safety Validator (fallback to dialogue-only, `fallback_triggered=True`):** Verifies finite numbers, valid primitive types/IDs, bounded counts/ranges (e.g., `1 <= item_count <= 50`), valid target references, and op cap ≤ 10 so Konva can never hang or crash.
  - **Tier 2 — Soft Pedagogical/Misconception Check (logged to Langfuse/evals, never silently dropped):** Checks alignment with `representation_rules` and intended student misconceptions without censoring authentic K–12 math mistakes.
- **Latency Target:** Whiteboard narration, parallel GCS upload, and multimodal inference add ≤ 2–3 seconds over the text-only baseline in turn-based ADK mode.

#### Telemetry (Langfuse) & Paired Turn-by-Turn Research Export
- **Langfuse Trace Fields (Per Turn):** `board_version`, `current_turn_board_diff`, `focused_element_id`, raw LLM output vs. post-validation `whiteboard_actions`, `fallback_triggered`, `pedagogical_flags`, `prompt_template_version`, `scenario_version`, `internal_reasoning` / `template_rule_triggered` (turn-based only), and canonical `snapshot_key`.
- **Paired Turn-by-Turn Research Export (Required for V1):** Single linear scan over ADK `session.events` joined with `public.session` metadata, exporting pseudonymized (`research_subject_id`) session header metadata (`scenario_snapshot`, model IDs, `whiteboard_enabled`, `in_the_moment_feedback_enabled`, turn latencies) + turn records:
  `{turn_index, actor, utterance_text, focused_element_id, board_diff, board_version, snapshot_file, feedback_text, fallback_triggered}`
  available as JSON, CSV, or an **offline-safe ZIP bundle** (JSON + CSV + snapshot PNGs so exports never suffer from expired URLs).
- **V1 Out of Scope:** Real-time simultaneous CRDT drawing, AI freehand pixel sketching, full LaTeX equation editors, and mobile/tablet optimization (desktop browser is the V1 target).

---

### 4.6 Pre-Refactor Test, Type-Check & Golden Eval Blueprint

1. **Test DB isolation & Postgres CI (`backend/tests/conftest.py`, `.github/workflows/backend-ci.yml`):**
   - Replace shared committed test state with per-test transactional rollback against a PostgreSQL service container in CI (catching `JSONB`, `asyncpg`, and Alembic issues early).
2. **Backend test additions (PRs 1–3):**
   - `tests/integration/test_api/test_scenario.py`, `test_admin.py`, `test_user_content.py`: full CRUD + 401/403 cross-tenant ownership matrix (covering `/gemini-live/summary-feedback`, `/chatbot/chat/stream`, and `copy_scenario_to_user`) + concurrent two-user scenario isolation.
   - `tests/integration/test_database/`: query coverage for `agents`, `scenarios`, `feedback`, `sessions`, and `llm_config` repositories prior to the `asyncpg` migration.
   - `tests/integration/test_api/test_gemini_live_api.py` + `tests/unit/test_services/test_gemini_live.py`: `TestClient.websocket_connect` tests covering `setup`-frame auth + timeout, audio/text relay, `tool_call`, `interrupted`, resumption, and teardown.
   - `tests/integration/test_api/test_classroom_contract.py`: multi-turn SSE contract tests faking only external AI/TTS boundaries (initial turn → named student → follow-up → inline feedback event → audio event → summary feedback).
3. **Frontend, Schema & E2E additions (PR 2 & PR 8):**
   - Mocked `WebSocket` tests in `gemini-live.service.spec.ts` (including `interrupted` audio stop, reconnect, `setup` auth, and `generateSummaryFeedback`).
   - Behavioral tests in `classroom.spec.ts`, `one-on-one-conversation.spec.ts`, and `app.config.spec.ts`.
   - OpenAPI → TypeScript type generation (`openapi-typescript`) in CI to keep SSE/whiteboard DTOs locked across Python and Angular.
   - Pay down `[tool.ty.src].exclude` as each backend module is touched.
   - 2 Playwright smoke E2E flows: (a) Login → Scenario Select → Classroom SSE turn + feedback; (b) 1-on-1 connect → text turn → summary feedback.
4. **Golden Pedagogical Eval Suite (`backend/evals/golden/`):**
   - Two scripted multi-turn conversations (*Systems of Linear Equations* and *Fish Tank*, 12–15 turns total) invoked directly against `ClassroomOrchestrator`.
   - Automated scoring for: **routing accuracy**, **persona & misconception fidelity** (Gemini LLM-as-judge + brevity checks), **guardrail trigger accuracy**, and **p50/p95 latency** (TTFT and total turn time).
   - Once PR 8 lands, extend with whiteboard turns scoring semantic primitive validity, structural safety, and offline error labels mirroring the MathemaTikZ taxonomy (`spatial_placement`, `geometric_or_proportional_constraint`, `pedagogical_diagram_convention`, `mathematical_relationship_preservation`).

---

### 4.7 Open Decisions

1. **Classroom voice audio input (PR 6):** Confirm retiring `google-cloud-speech` (`SpeechToTextService`) in favor of passing recorded teacher audio clips directly to Gemini multimodal input (simpler stack, one fewer GCP API and latency hop).
2. **Whiteboard library (PR 8):** Confirm **Konva.js + Rough.js** vs. embedding Excalidraw/tldraw.
3. **Multi-Session Live Classroom Pool (PR 10):** Confirm shipping **SSE + streaming TTS** as the primary multi-student classroom voice mode (PR 6) and gating Multi-Session ADK Live behind a post-V1 spike.
4. **DrawEduMath grounding (Non-Commercial Research Only):** Because the Hugging Face DrawEduMath dataset is licensed **CC-BY-NC-4.0**, keep it strictly out of core product code and default database seeds; use it only as an optional external reference when authoring non-commercial research scenario templates (e.g., ZDM study) and offline eval fixtures.
5. **In-app Turn History Viewer:** Paired turn-by-turn JSON/CSV/ZIP export is in scope for V1 (PR 8); confirm keeping a read-only in-app Turn History scrubber deferred to post-V1 (ADK's append-only `events` table and canonical GCS keys make it straightforward to add later).
