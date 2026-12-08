# Architecture Modernization: Test Hardening, Modularity, ADK, Gemini Live & Whiteboard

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
- **Unauthenticated access to private scenarios:** Unauthenticated callers hitting the scenario listing or detail endpoints can currently read private user-created scenarios, and anyone can overwrite the server's active scenario.
- **Locked to a single server instance:** Active scenario, async inline feedback, generated TTS audio, cached LangGraph workflows, and rate limits all live in one process's RAM. As soon as Cloud Run scales past one instance (e.g., a cohort of student teachers practicing together), audio and feedback polling randomly return 404 errors, and admin edits only invalidate caches on one container.
- **Blocking I/O stalls live voice:** Database queries and speech-to-text run synchronously inside `async def` routes, blocking Uvicorn's single event loop and causing audio stutter for concurrent Gemini Live voice calls.

### 3. Tight coupling makes framework swaps painful
- LangGraph and LangChain leak across every layer of the codebase—into API routes, shared feedback services, admin endpoints, and even the Angular frontend (which explicitly sends `is_resumption` and parses `interrupt_task` / `interrupt_value`).
- Admin, user-content, and LLM-config routes directly import the chatbot router's global `LangGraphAgent` instance to invalidate caches, and core services import global database/cache singletons directly rather than receiving dependencies through interfaces. Swapping LangGraph for Google ADK (or swapping database backends) currently ripples across the entire repo.

### 4. Live voice and frontend rough edges
- **No barge-in audio cutoff:** When a teacher interrupts an AI student in 1-on-1 Gemini Live, Gemini stops generating, but the browser keeps playing audio chunks that were already scheduled.
- **Abrupt disconnects on longer sessions:** Gemini Live WebSocket sessions time out after ~10–15 minutes with no session resumption or auto-reconnect.
- **Browser `localStorage` quota bomb:** The classroom service attaches raw base64 MP3 audio directly onto chat messages and writes the whole array to `localStorage` on every update, which hits the ~5 MB browser limit after ~10–15 spoken turns.
- **Login race condition:** Logging in triggers session creation as a fire-and-forget side effect instead of waiting for it, allowing fast navigation to race against session creation and trigger spurious 401 logouts.

### 5. Testing blind spots and maintenance debt
- **Low coverage in the riskiest code:** Overall backend coverage is 54%, inflated by 100%-covered schemas and model definitions. The actual business logic we plan to refactor is largely untested: database repositories (15–41%), admin/user-content APIs (22–24%), scenario API (33%), Gemini Live WebSocket (24%), and LangGraph orchestration (24%).
- **Core Angular screens are mostly `should create` stubs:** The 508-line Classroom screen, Scenario Selection, Overview, Feedback, and 1-on-1 screens lack real behavioral tests, and `GeminiLiveService` has zero WebSocket tests.
- **Tests lock in LangGraph instead of behavior:** Chatbot tests mock out `LangGraphAgent` completely, and `backend/evals/` only scores generic template metrics on old traces rather than benchmarking Rehearsed's math scenarios for persona fidelity, routing accuracy, guardrails, and latency.
- **Operational and code duplication debt:** `admin.py` (1,527 lines) and `user_content.py` (1,141 lines) duplicate ~60% of the backend API; Alembic migrations are empty; seed scripts run synchronously at import time on every cold start; and `Dockerfile` installs from `requirements.txt` while local dev uses `pyproject.toml` + `uv.lock`.

---

## Section 2: Proposed Fixes by Area (Plain English)

### Area A: Test Hardening & Behavioral Safety Net (First Priority)
- Write **API-boundary contract tests** (faking only the external LLM/voice APIs) covering scenarios, admin/user-content authorization, database repositories, Gemini Live WebSockets, and full multi-turn classroom sessions. Because these validate user-facing behavior rather than LangGraph internals, they remain green across the entire refactor.
- Replace boilerplate frontend `should create` tests on Classroom, 1-on-1, `GeminiLiveService`, and auth interceptors with real behavioral unit tests, plus a small Playwright smoke suite for end-to-end confidence.
- Replace the generic template evaluator in `backend/evals/` with a **golden pedagogical eval suite** (*Systems of Linear Equations* and *Fish Tank*) measuring student-routing accuracy, persona/misconception fidelity, guardrail enforcement, and p50/p95 latency before and after every major change.

### Area B: Modularity via Inversion of Control, Dependency Injection & Protocols
- Introduce clean **interface contracts (Python `Protocol`s)** and wire all concrete implementations in one composition root (`main.py` lifespan + FastAPI `Depends` via `app.state`):
  - **`ClassroomOrchestrator`**: Lets us swap LangGraph ↔ Google ADK ↔ Multi-Session Gemini Live behind a single config switch with zero changes to API routes, admin routes, or Angular.
  - **Framework-free domain models & API DTOs**: Stop leaking `is_resumption` / `interrupt_value` to the browser and stop passing LangChain `BaseMessage` objects into feedback services.
  - **`Guardrail`, `LiveSessionFactory`, `FeedbackService`, `SpeechToText`, `TextToSpeech`, and `DataStore` protocols**: Eliminate direct imports of global singletons across routers and services, making unit testing and future storage/provider swaps straightforward.

### Area C: Multi-User Correctness, Security & Scaling Foundations
- Delete the global `current_scenario` variable; pass `scenario_id` explicitly per session/request and enforce authentication and ownership checks across all scenario endpoints.
- Keep **Cloud SQL (PostgreSQL)** as the primary relational store (avoiding a costly Firestore rewrite while preserving relational joins, constraints, and ADK's built-in `DatabaseSessionService`), but isolate it behind `DataStore` protocols and migrate queries + Speech-to-Text to non-blocking async I/O so live voice streams never stutter.
- Fix frontend reliability bugs: strip MP3 blobs from `localStorage`, chain `login()` → `createSession()`, stop queued audio immediately on Gemini Live interruptions, add Live session resumption, and move WebSocket tokens out of query strings.
- Move seeding out of module import time, initialize Alembic migrations, consolidate duplicate `admin.py`/`user_content.py` CRUD into shared domain routers, and unify Docker dependencies with `pyproject.toml`/`uv.lock`.

### Area D: Replace LangGraph with Google ADK + Deterministic Guardrails
- Implement `ADKClassroomOrchestrator` behind the `ClassroomOrchestrator` protocol using ADK's `DatabaseSessionService` on existing Cloud SQL.
- Enforce real guardrails via **ADK lifecycle callbacks/plugins** (`before_model_callback` for teacher input appropriateness; `after_model_callback` / `before_tool_callback` for student constraints and tool validation) instead of relying solely on prompt instructions.
- Cut latency by adding a **0 ms deterministic routing fast-path** for explicit student mentions/clicks, fixing double-history stuffing and unused tool bindings, keeping inline feedback + goal detection strictly asynchronous, and A/B-testing single-call vs. isolated-student routing against the golden eval suite.

### Area E: Classroom Voice via Gemini Live
- Because Gemini Live binds one voice per WebSocket session, support distinct student voices in Rehearsed's 2–3 student classrooms using a **coordinated pool of 1 Live session per student** (`MultiLiveClassroomOrchestrator`). All students receive silent transcript and whiteboard updates so they share context, while only the chosen student speaks natively in their own voice with sub-second latency and natural barge-in.
- Push async inline feedback and student audio over the same WebSocket connection, eliminating in-memory polling caches (`feedback_cache`, `tts_audio_cache`) and unlocking clean multi-instance Cloud Run scaling. *(If classrooms ever expand beyond ~4–5 students, the modular `ClassroomOrchestrator` + `TextToSpeech` protocols let us also retain a streaming Chat+TTS mode.)*

### Area F: Interactive Shared Whiteboard (Teacher Draws ↔ Student Sees & Draws Back)
- Embed a vector whiteboard canvas in Angular (**Konva.js + Rough.js** recommended for native Angular integration, crisp coordinate planes, and hand-drawn styling).
- **Teacher → Student:** On debounced stroke-end or turn-end, send **both** a compressed JPEG snapshot (via Gemini Live's native multimodal image input) **and** a compact JSON summary of board elements so the student understands freehand sketches *and* exact math coordinates.
- **Student → Teacher:** Use **structured vector tool calling** (`NON_BLOCKING` function calls in Gemini Live) instead of slow, uneditable image generation. Students draw accurately in their own `display_text_color` using both general primitives (`add_text`, `draw_line`, `draw_arrow`, `draw_polyline`, `highlight`) and math helpers (`plot_linear_equation`, `draw_grouped_items`) **while simultaneously explaining their thinking out loud**.
- Record board state diffs into the conversation transcript so inline and summary feedback evaluate how effectively the teacher uses visual representations.

---

## Section 3: Suggested PR Roadmap (In Order)

Each PR is independently reviewable and keeps `main` deployable at every step.

| PR # | Title | Area | Plain-English Goal | Dependencies / Risk | Exit Criteria |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **PR 1** | Fix test DB isolation & add Scenario/Admin/User-Content API tests | Test Hardening | Isolate test database state per test and cover CRUD + authorization across all untested API routes and repositories. | None (Low) | `test_scenario.py`, `test_admin.py`, `test_user_content.py`, and full `test_database/` pass; scenario privacy leak verified by failing/documented test. |
| **PR 2** | Add Gemini Live WebSocket & Frontend core screen/service tests | Test Hardening | Test `/ws` auth, setup, relay, and teardown on the backend; replace `should create` stubs with real behavioral tests for Classroom, 1-on-1, `GeminiLiveService`, and interceptors. | None (Low) | Backend `gemini_live.py` and frontend Classroom/Live coverage >80%; CI enforces `ty check` and coverage reporting. |
| **PR 3** | Add orchestration contract tests & golden pedagogical eval suite | Test Hardening | Write API-boundary multi-turn classroom tests (faking only the LLM) and a 12–15 turn math-scenario eval harness measuring routing, persona fidelity, guardrails, and latency. | PR 1 (Low) | Baseline LangGraph eval scores and p50/p95 latencies recorded; contract tests pass without mocking LangGraph internals. |
| **PR 4** | Fix critical bugs: global `current_scenario`, scenario auth leak, `localStorage` audio bomb, login race | Bug Fixes & Security | Eliminate multi-user scenario corruption, block unauthenticated private-scenario reads, strip MP3 blobs from `localStorage`, and chain `login()` → `createSession()`. | PR 1, PR 2 (Low–Med) | Two-user concurrent scenario test passes; zero `QuotaExceededError`; zero 401 race on login. |
| **PR 5** | Introduce IoC Protocols & FastAPI DI seams | Modularity | Define `ClassroomOrchestrator`, `Guardrail`, `LiveSessionFactory`, `FeedbackService`, `SpeechToText`, `TextToSpeech`, and `DataStore` protocols wired via `app.state` + `Depends`. Wrap LangGraph behind an adapter. | PR 3, PR 4 (Med) | Zero router-to-router imports of `LangGraphAgent` or direct `database_service` imports in routes/services; all contract tests pass. |
| **PR 6** | Decouple API/frontend from LangGraph & fix quick latency wins | Modularity & Latency | Clean chat DTOs (deprecate `is_resumption`/`interrupt_value`), remove LangChain `BaseMessage` from feedback services, fix double-history prompt and unused search tool bindings, migrate DB & STT to non-blocking async. | PR 5 (Med) | Event loop stays unblocked under concurrent load; measurable classroom latency drop on golden evals. |
| **PR 7** | Harden Gemini Live 1-on-1 UX & migrate to `LiveSession` protocol | Live Voice | Handle `server_content.interrupted` (instant browser audio cutoff), enable session resumption/auto-reconnect, move WS auth token into `setup` message, revoke AudioWorklet Blob URLs. | PR 2, PR 5 (Low–Med) | Barge-in stops queued audio immediately; >15-minute sessions resume without dropping the conversation. |
| **PR 8** | Operational cleanup: Alembic migrations, CLI seeding, deduplicated CRUD routers, unified Docker deps | Maintenance | Initialize Alembic migrations, move seeding out of `main.py` import time, merge duplicate `admin.py`/`user_content.py` CRUD into shared domain routers, align Docker with `pyproject.toml`/`uv.lock`. | PR 1, PR 5 (Med) | Faster cold starts; single dependency source of truth; ~1,200+ lines of duplicate CRUD removed. |
| **PR 9** | Swap LangGraph → Google ADK orchestrator + real guardrails | ADK Migration | Implement `ADKClassroomOrchestrator` behind `ClassroomOrchestrator` with callback guardrails and 0 ms explicit-mention routing fast-path; switch via feature flag and A/B-test against LangGraph. | PR 3, PR 5, PR 6 (Med–High) | Same contract tests pass on ADK; golden evals match/beat LangGraph on persona fidelity with lower latency and active guardrails. Remove LangGraph once verified. |
| **PR 10** | Prototype Interactive Whiteboard in 1-on-1 Gemini Live | Whiteboard | Add Angular vector whiteboard + coordinate grid, stream JPEG + scene JSON to Gemini Live, implement `NON_BLOCKING` drawing tool calls rendered in student color while speaking, log board snapshots to summary feedback. | PR 5, PR 7 (Med) | Teacher draws lines/fish-tanks → student interprets accurately → student draws back while talking and feedback grades visual representations. |
| **PR 11** | Multi-Student Classroom over Gemini Live Pool + Shared Whiteboard | Classroom Live + Whiteboard | Implement `MultiLiveClassroomOrchestrator` (1 Live session per student, shared transcript/whiteboard context, fast turn-router + click-to-call-on), push inline feedback over WebSocket, connect shared whiteboard. | PR 9, PR 10 (High) | 3 distinct student voices respond sub-second, draw in their own colors, and inline/summary feedback updates live without polling caches. |

---

## Section 4: Technical Details

### 4.1 Inversion of Control (IoC), Protocols & Dependency Injection

#### Current coupling hotspots to remove
- `backend/app/api/v1/admin.py:20`, `user_content.py:20`, and `llm_config.py:20` directly import `from app.api.v1.chatbot import agent as langgraph_agent`.
- `backend/app/api/v1/chatbot.py:40-41` instantiates module-level `agent = LangGraphAgent()` and `speech_to_text_service = SpeechToTextService()`.
- `backend/app/api/v1/gemini_live.py:171` directly instantiates `GeminiLiveSession(...)` inside the WebSocket loop.
- `backend/app/services/summary_feedback.py` and `feedback_cache.py` import `langchain_core.messages` (`BaseMessage`, `HumanMessage`, `AIMessage`, `SystemMessage`) and `database_service` directly.
- `backend/app/schemas/chat.py` and `frontend/src/app/core/models/chat-graph.model.ts` expose LangGraph internals (`is_resumption`, `resumption_text`, `interrupt_task`, `interrupt_value`).

#### Framework-agnostic domain models (`backend/app/core/domain.py`)

```python
from dataclasses import dataclass, field
from typing import Any, Literal
from app.schemas.graph import SummaryFeedbackResponse


@dataclass(frozen=True)
class ConversationTurn:
    role: Literal["teacher", "student", "system"]
    text: str
    speaker_id: str | None = None
    speaker_name: str | None = None
    whiteboard_snapshot_id: str | None = None


@dataclass(frozen=True)
class WhiteboardContext:
    image_jpeg: bytes | None = None
    scene_summary: dict[str, Any] | None = None


@dataclass(frozen=True)
class GuardrailDecision:
    allowed: bool
    reason: str = ""
    redirect_message: str = ""


@dataclass(frozen=True)
class TurnResult:
    responding_agent_id: str
    responding_agent_name: str
    text: str
    audio_id: str | None = None
    feedback_request_id: str | None = None
    whiteboard_ops: list[dict[str, Any]] = field(default_factory=list)
    guardrail_blocked: bool = False
    guardrail_message: str = ""
    goals_achieved: bool = False
    summary_feedback: SummaryFeedbackResponse | str | None = None
```

#### Core Protocols (`backend/app/core/protocols.py`)

```python
from typing import Any, AsyncIterator, Protocol
from app.core.domain import ConversationTurn, GuardrailDecision, TurnResult, WhiteboardContext
from app.models.agent import Agent
from app.schemas.graph import SummaryFeedbackResponse


class ClassroomOrchestrator(Protocol):
    async def run_turn(
        self,
        *,
        session_id: str,
        user_id: int,
        scenario_id: int,
        teacher_text: str,
        target_agent_id: str | None = None,
        whiteboard_context: WhiteboardContext | None = None,
    ) -> TurnResult: ...

    async def get_history(self, session_id: str, scenario_id: int) -> list[ConversationTurn]: ...
    async def clear_history(self, session_id: str) -> None: ...
    async def invalidate_scenario(self, scenario_id: int) -> None: ...
    async def invalidate_models(self) -> None: ...


class Guardrail(Protocol):
    async def check_input(
        self, scenario_id: int, text: str, history: list[ConversationTurn]
    ) -> GuardrailDecision: ...

    async def check_output(self, agent: Agent, text: str) -> GuardrailDecision: ...


class LiveSession(Protocol):
    async def connect(self) -> None: ...
    async def send_audio(self, pcm_16khz: bytes) -> None: ...
    async def send_text(self, text: str, *, turn_complete: bool = True) -> None: ...
    async def send_image(self, jpeg_bytes: bytes) -> None: ...
    async def send_tool_response(self, call_id: str, name: str, result: dict[str, Any]) -> None: ...
    def receive_events(self) -> AsyncIterator[dict[str, Any]]: ...
    async def close(self) -> None: ...


class LiveSessionFactory(Protocol):
    def create(
        self,
        *,
        session_id: str,
        system_instruction: str,
        voice_name: str,
        tools: list[dict[str, Any]] | None = None,
        resumption_handle: str | None = None,
    ) -> LiveSession: ...


class FeedbackService(Protocol):
    async def generate_inline(self, scenario_id: int, history: list[ConversationTurn]) -> list[str]: ...
    async def generate_summary(
        self, scenario_id: int, history: list[ConversationTurn]
    ) -> SummaryFeedbackResponse | str: ...


class SpeechToText(Protocol):
    async def transcribe(self, audio_bytes: bytes) -> str | None: ...


class TextToSpeech(Protocol):
    async def synthesize(self, *, prompt: str, text: str, voice_name: str) -> bytes: ...
```

A matching `DataStore` protocol wraps the async repository interfaces (`ScenarioRepo`, `AgentRepo`, `FeedbackRepo`, `UserRepo`, `SessionRepo`, `LlmConfigRepo`), so routes and orchestrators never depend on SQLAlchemy or psycopg directly.

#### Composition Root & FastAPI DI (`backend/app/main.py` & `backend/app/api/v1/deps.py`)
- Construct an `AppContainer` inside FastAPI's `lifespan` context manager and bind it to `app.state.container`.
- Select the active orchestrator via `settings.ORCHESTRATOR_BACKEND` (`"langgraph"` | `"adk"` | `"live_pool"`).
- Expose typed providers in `deps.py`: `get_orchestrator`, `get_live_factory`, `get_feedback_service`, `get_stt`, `get_tts`, `get_data_store`.
- Admin, user-content, and LLM-config routes inject `orchestrator: ClassroomOrchestrator = Depends(get_orchestrator)` to call `invalidate_scenario()` / `invalidate_models()`.
- Tests replace any dependency cleanly using `app.dependency_overrides[get_orchestrator] = lambda: fake_orchestrator` instead of monkeypatching module globals.

---

### 4.2 Multi-User Correctness, Async I/O & Frontend Fixes

1. **Per-request/per-session scenario scoping:**
   - Remove `ScenarioRepository.current_scenario`, `get_current_scenario()`, and `set_scenario()`.
   - Require `scenario_id: int` on `ChatRequest` (and persist `scenario_id` on `Session` via Alembic migration).
   - Enforce `scenario.owner_id is None or scenario.owner_id == user.id` on `GET /scenario/get-by-id/{id}`, `POST /chatbot/chat`, `GET /chatbot/messages`, and `/gemini-live/ws`.
   - Fix `GET /scenario/get-all` when unauthenticated to filter `Scenario.owner_id.is_(None)`.

2. **Non-blocking async I/O:**
   - Migrate `DatabaseService` from sync `psycopg2` to `sqlalchemy.ext.asyncio.create_async_engine` (`asyncpg` in production, `aiosqlite` in unit tests) + `AsyncSession`.
   - Migrate `SpeechToTextService` (`backend/app/services/speech_to_text.py`) from synchronous `SpeechClient` to `SpeechAsyncClient`.

3. **Frontend fixes:**
   - `frontend/src/app/core/services/chat-graph.service.ts`: Strip `audio_base64` before persisting `graphMessages` to `localStorage`; store audio blobs in an in-memory `Map<string, string>` keyed by `audio_id`; wrap `localStorage.setItem` in `try/catch`.
   - `frontend/src/app/core/services/auth.service.ts`: Replace `tap(() => this.createSession().subscribe())` with `switchMap(() => this.createSession())` so login callers only navigate after the session token is stored.
   - `frontend/src/app/core/services/gemini-live.service.ts`:
     - Maintain `activeSources: AudioBufferSourceNode[]`; on `{ type: "interrupted" }`, stop all scheduled nodes and reset `nextPlaybackTime = 0`.
     - Send JWT inside the first `{ type: "setup", token, scenario_id, agent_id }` message instead of `?token=...` query params.
     - Cache or `URL.revokeObjectURL(...)` the AudioWorklet Blob URL on stop/disconnect.
     - Persist `session_resumption_handle` emitted by the server and transparently reconnect on Live API timeouts.

---

### 4.3 ADK Classroom Orchestrator & Guardrails

```mermaid
flowchart LR
    T["Teacher Turn (Text / Audio + Board)"] --> G1["before_model_callback (Input Guardrail)"]
    G1 -- "Blocked" --> R0["Short-circuit LlmResponse (Redirect Teacher)"]
    G1 -- "Allowed" --> RT{"Fast-Path Router"}
    RT -- "Name / Click Match (0 ms)" --> S["Selected Student ADK Agent"]
    RT -- "Ambiguous" --> RC["Lightweight Choice Classifier"] --> S
    S --> G2["after_model_callback / before_tool_callback"]
    G2 --> OUT["Stream Response + Whiteboard Ops + Audio"]
    T -. "Async Sidecar (0 ms critical path)" .-> FB["Inline Feedback + Goal Progress"]
```

- **Persistence:** Wire ADK's built-in `DatabaseSessionService` to the existing Cloud SQL PostgreSQL instance (removing `AsyncPostgresSaver`, `psycopg_pool`, and the 3 LangGraph checkpoint tables).
- **Guardrails via ADK Runner Plugin:**
  - `before_model_callback`: Runs fast rule checks + lightweight appropriateness classifier (replacing the stubbed `_check_appropriate_response`). If blocked, short-circuits by returning an `LlmResponse` without calling the student model.
  - `after_model_callback`: Enforces non-empty response, grade-appropriate brevity constraints, and strips accidental `[StudentName]:` self-prefixes.
  - `before_tool_callback`: Validates whiteboard drawing tool coordinates, schema, and per-turn element limits.
- **Latency wins:**
  - Deterministic fast-path router checks `target_agent_id` (UI click) and explicit student name mentions in `teacher_text` (**0 ms**) before invoking the lightweight choice classifier.
  - Eliminate double-history prompt injection in `pick_answering_student.py` and remove unused `duckduckgo_search` tool bindings from student LLMs.
  - Benchmark single-call multi-persona prompting vs. isolated per-student ADK agents on the golden eval suite to verify whether persona knowledge leakage occurs on Gemini 4 models.

---

### 4.4 Multi-Student Classroom with Gemini Live

Because Gemini Live binds a single `PrebuiltVoiceConfig` per WebSocket session, `MultiLiveClassroomOrchestrator` manages a **Virtual Classroom Session Pool** (ideal for 2–4 students):

1. On WebSocket `setup(scenario_id)`:
   - Load scenario agents (e.g., Ash/`Fenrir`, Sage/`Aoede`, Puck/`Kore`).
   - Open one `LiveSession` per student via `LiveSessionFactory`, with `session_resumption` enabled and `language_code="en-US"` explicitly configured to prevent accent/voice drift.
2. On each teacher turn:
   - Resolve the answering student via UI click-to-call-on / explicit name mention (**0 ms**), falling back to a fast classifier on the teacher's input transcript.
   - Broadcast teacher and classmate utterances silently to non-speaking sessions (`send_text(f"[{speaker}]: {text}", turn_complete=False)`) so all students share classroom memory while keeping their private misconceptions isolated.
   - Trigger `turn_complete=True` only on the selected student's `LiveSession` and relay its 24 kHz PCM audio, `transcript_agent`, `interrupted`, and `whiteboard_ops` frames over the client WebSocket.
3. Run `FeedbackService.generate_inline(...)` asynchronously and push `{ "type": "inline_feedback", ... }` over the same WebSocket—removing `/api/v1/chatbot/feedback/{id}` polling and process-local `feedback_cache`.

---

### 4.5 Interactive Shared Whiteboard Design

#### Frontend Canvas
- **Recommended stack:** **Konva.js + Rough.js** inside a dedicated Angular `WhiteboardComponent`:
  - Native TypeScript/Angular integration (no React bridge needed).
  - Layered canvas: static math template layer (e.g., coordinate plane grid, tank containers) underneath an editable vector drawing layer with subtle Rough.js hand-drawn styling colored by each student's `display_text_color`.

#### Input: Teacher → Student (Hybrid Snapshot + Scene JSON)
- Triggered on `pointerup` debounced by **600 ms** (or explicit turn-end / "Show class").
- WebSocket payload:
  ```json
  {
    "type": "whiteboard_update",
    "image_jpeg_b64": "<768x768 compressed JPEG>",
    "scene_summary": {
      "template": "coordinate_plane",
      "bounds": { "x": [-10, 10], "y": [-10, 10] },
      "elements": [
        {
          "id": "el_1",
          "author": "teacher",
          "kind": "line",
          "equation": "y = 2/5 x + 1",
          "points": [[0, 1], [5, 3]]
        }
      ]
    }
  }
  ```
- Backend sends the JPEG via `LiveSession.send_image(...)` and injects the compact `scene_summary` silently (`turn_complete=False`), giving the model both visual understanding of messy sketches and exact math coordinates.

#### Output: Student → Teacher (`NON_BLOCKING` Vector Tool Calls)
Expose a `draw_on_whiteboard` `FunctionDeclaration` (`behavior="NON_BLOCKING"` in Gemini Live):
- **General primitives:** `add_text(x, y, text)`, `draw_line(x1, y1, x2, y2, label?)`, `draw_arrow(...)`, `draw_shape(kind, x, y, w, h, label?)`, `draw_polyline(points)`, `highlight(target_id | rect)`, `clear_my_drawings()`.
- **Math curriculum helpers:**
  - `plot_linear_equation(slope, y_intercept, label)` — plots accurately on the coordinate grid in the student's color.
  - `draw_grouped_items(group_count, items_per_group, container_label, item_label)` — guarantees exact visual fidelity to the student's division strategy/misconception (e.g., 4 tanks × 3 fish vs. groups of 3).
- **Flow:** Gemini Live emits `tool_call` while speaking → `before_tool_callback` validates bounds and element caps (e.g., ≤ 20 ops/turn) and tags `author` + `color` → backend pushes `{ "type": "whiteboard_ops", "agent_id": ..., "ops": [...] }` to Angular to animate strokes progressively → backend returns `{ "status": "ok", "drawn_ids": [...] }` via `send_tool_response(...)` → board diffs are recorded in the transcript for inline and summary feedback.

---

### 4.6 Pre-Refactor Test & Golden Eval Blueprint

1. **Test DB isolation (`backend/tests/conftest.py`):**
   - Replace shared committed test state with per-test rollback/clean isolation and add a PostgreSQL service container job in `.github/workflows/backend-ci.yml`.
2. **Backend test additions (PRs 1–3):**
   - `tests/integration/test_api/test_scenario.py`, `test_admin.py`, `test_user_content.py`: full CRUD + 401/403 cross-tenant ownership matrix + concurrent two-user scenario isolation.
   - `tests/integration/test_database/`: query coverage for `agents`, `scenarios`, `feedback`, `sessions`, and `llm_config` repositories prior to the async SQLAlchemy migration.
   - `tests/integration/test_api/test_gemini_live_api.py` + `tests/unit/test_services/test_gemini_live.py`: `TestClient.websocket_connect` tests with `FakeLiveSession` covering auth, `setup`, audio/text relay, `receive_messages()`, `tool_call`, `interrupted`, and teardown.
   - `tests/integration/test_api/test_classroom_contract.py`: multi-turn API tests faking only the LLM/TTS boundary (initial turn → named student → follow-up → async inline feedback → TTS prewarm → summary feedback).
3. **Frontend & E2E additions (PR 2):**
   - Mocked `WebSocket` tests in `gemini-live.service.spec.ts` (including `interrupted` audio stop, transcript merging, reconnect, and `generateSummaryFeedback`).
   - Behavioral tests in `classroom.spec.ts`, `one-on-one-conversation.spec.ts`, and `app.config.spec.ts` (HTTP interceptors).
   - 2 Playwright smoke E2E flows: (a) Login → Scenario Select → Classroom turn + feedback; (b) 1-on-1 connect → text turn → summary feedback.
4. **Golden Pedagogical Eval Suite (`backend/evals/golden/`):**
   - Two scripted multi-turn conversations (*Systems of Linear Equations* and *Fish Tank*, 12–15 turns total) invoked directly against `ClassroomOrchestrator`.
   - Automated scoring for: **routing accuracy** (exact match), **persona & misconception fidelity** (Gemini LLM-as-judge + brevity checks), **guardrail trigger accuracy** (inappropriate/off-topic teacher inputs), and **p50/p95 latency** (TTFT and total turn time).

---

### 4.7 Open Decisions

1. **Classroom voice target (PR 11):** Confirm whether classroom scenarios will generally remain at **2–4 students** (making the Multi-Session Gemini Live Pool the primary mode) or need to support **6+ students** (where Streaming Chat + Streaming TTS should remain primary).
2. **Whiteboard library (PR 10):** Confirm **Konva.js + Rough.js** vs. embedding Excalidraw/tldraw.
3. **Database direction:** Confirm staying on **Cloud SQL (PostgreSQL)** behind the `DataStore` protocol vs. prioritizing a Firestore migration for scale-to-zero cost.
