# Google ADK Classroom Orchestrator

This package implements the stateless, Postgres-backed Google ADK classroom orchestration engine (`ADKClassroomOrchestrator`).

## Module Map

| File | Responsibility |
| --- | --- |
| [`orchestrator.py`](orchestrator.py) | `ADKClassroomOrchestrator` entry point (`stream_turn`, `get_session_snapshot`, `clear_session`) |
| [`routing.py`](routing.py) | 0 ms fast-path vocative selection, Gemini Decision 2 router, and enum-constrained generative fallback |
| [`classroom_agent.py`](classroom_agent.py) | Stateless per-turn student `LlmAgent` builder and `after_model_callback` (metadata + empty-reply fallback) |
| [`prompts.py`](prompts.py) | Cache-friendly `static_instruction` builder, unfenced multi-student history callback, and transient whiteboard image handling |
| [`inline_feedback.py`](inline_feedback.py) | Disconnect-safe inline coaching feedback generation persisted to `public.inline_feedback` |
| [`snapshot.py`](snapshot.py) | Short Tx 1 loader hydrating frozen `SimulationSession.scenario_snapshot` + live `agent_llm_config` |
| [`session_service.py`](session_service.py) | Dedicated ADK `DatabaseSessionService` isolated in Postgres schema `adk` (or `InMemorySessionService` on SQLite/tests) |
| [`models.py`](models.py) | `ConfiguredGemini` wrapper, shared Vertex AI `genai.Client` factory, thinking config, and structured JSON parsing |
| [`telemetry.py`](telemetry.py) | OpenInference Google ADK → Langfuse instrumentation and IRB-safe `adk_trace_context` |
| [`types.py`](types.py) | Frozen dataclasses shared across the ADK package |

---

## End-to-End Lifecycle (Plain English)

### Before Any Turn: App Startup (Once per Server Instance)

When the FastAPI server boots (`app/main.py`):

1. **Tracing is wired up:** `setup_adk_telemetry()` registers OpenInference so ADK calls automatically emit OpenTelemetry spans to Langfuse.
2. **ADK storage is isolated:** `create_adk_session_service()` opens a dedicated async Postgres pool pinned to `search_path=adk` and creates/verifies ADK's `sessions` and `events` tables upfront (falling back to `InMemorySessionService` on SQLite/tests).
3. **One shared Vertex AI client is created:** A single `google.genai.Client` (with configured HTTP timeout and retries) is stored on `app.state` and reused across turns so requests do not pay fresh TLS/OAuth overhead.

---

### Phase 1: Starting a Scenario (Creating a Practice Run)

When a teacher starts a scenario (`app/services/simulation_session_service.py`):

1. The backend creates a `SimulationSession` record in Postgres (`public.simulation_session`) with a unique `run_id`.
2. It **freezes a `scenario_snapshot`** containing the scenario settings (including whiteboard and inline-feedback toggles and representation rules), every student's persona/voice/color, and the inline/summary feedback rubrics—plus an opaque, IRB-safe `research_subject_id` and app/prompt version tags.
   * Because this snapshot is frozen on the run, later admin edits to a scenario will not mutate an in-progress session.
3. No ADK session exists yet—ADK automatically creates the `adk.sessions` row on the first turn.

---

### Phase 2: Handling a Teacher Turn (`stream_turn`)

Every time the teacher sends a message, `ADKClassroomOrchestrator.stream_turn()` executes the following steps in order:

#### Step 1: Load the Turn Context (1 Short DB Read)

* `load_turn_snapshot()` opens a short Postgres read to fetch the `SimulationSession` and the current `agent_llm_config` rows (so admin model and `thinking_level` updates apply immediately).
* It hydrates the student roster, flags, and feedback rubric from the frozen `scenario_snapshot` (falling back to live tables only for synthetic runs like evals that have no `simulation_session` row).

#### Step 2: Open an IRB-Safe Trace Scope

* `adk_trace_context()` tags the turn in Langfuse/OpenTelemetry with `run_id`, the opaque `research_subject_id` (never real user PII), `scenario_name`, version info, and `turn_id` so the router, student, and inline-feedback calls are grouped together.

#### Step 3: Pick Which Student Should Answer

`ADKClassroomOrchestrator._select_student()` selects one student in two tiers:

1. **0 ms Fast Path (no DB read, no LLM call):** Immediately picks a student if:
   * A specific `target_agent_id` was explicitly requested, **or**
   * There is only 1 student in the scenario, **or**
   * The teacher directly addressed one student by name at the start or end (e.g., *"Sage, what do you think?"*), **unless** the utterance contains a handoff cue (*"someone else"*, *"who else"*, *"another student"*, *"what do you all think"*, etc.) or addresses a second student too.
2. **Router Call (when fast path defers):**
   * Loads up to the last **80 events** (`ADK_MAX_HISTORY_EVENTS`) from `adk.events` and formats them as compact single-line `Teacher:` and `[StudentName]:` entries.
   * Builds a distinguishing routing profile for each student (name, when-to-speak instructions, mathematical solution/role, and personality) alongside the 5 classroom routing rules (read speaker labels, honor direct address, pick someone who has not spoken yet when asked for "someone else", stay on follow-ups, otherwise pick best profile fit).
   * Calls **Gemini Decision 2** (`client.aio.decisions.create`) for a fast single-pass choice—or, if configured with a generative model like `gemini-helium`, calls `generate_content` with an enum-constrained schema and `thinking_level=minimal`.
   * Records `router_ms` separately from student generation latency.

#### Step 4: Build a Fresh, Stateless Student Agent

`build_student_agent()` constructs a single lightweight ADK `LlmAgent` (`classroom_student`) for the selected student:

* **Static system prompt (`static_instruction`):** Formats the student's persona template (`objective`, `instructions`, `constraints`, `context`, `personality`, and optional `<REPRESENTATION_RULES>`). Using `static_instruction` keeps the prefix byte-identical for Gemini implicit caching and prevents ADK from attempting to interpolate LaTeX `{braces}`.
* **Thinking & token budget:** Attaches `BuiltInPlanner` with the DB-configured `thinking_level` (`include_thoughts=False`) and role-specific `max_output_tokens`.
* **Custom history & response hooks:** Sets `include_contents="none"` and wires `before_model_callback` and `after_model_callback` so we control multi-student formatting, transient whiteboard images, metadata, and empty-reply safety.

#### Step 5: Execute the Turn Through ADK `Runner` and Stream Tokens

The orchestrator opens an ADK `Runner` (`auto_create_session=True`) and runs `runner.run_async(...)`:

1. **Persist the teacher's message:** ADK fetches up to the last **80 events** from `adk.events` (creating the session on Turn 1) and appends the new `user` event stamped with `custom_metadata={"parent_turn_id": turn_id}`. Only text is persisted (`teacher_text`, plus optional `[Whiteboard]` narration/snapshot key)—raw PNG whiteboard images are **never** stored in `adk.events`.
2. **Prepare the exact prompt (`before_model_callback`):** Right before Gemini is called:
   * Strips ADK's auto-appended framework boilerplate (`You are an agent. Your internal name is "classroom_student".`) so the student persona prompt stays clean.
   * Captures the prior turns into an in-memory list so inline feedback can reuse them without a second DB read.
   * Rebuilds `llm_request.contents` cleanly:
     * Teacher turns stay `role="user"`.
     * The selected student's own prior replies become `role="model"`.
     * Other classmates' replies become `role="user"` prefixed with `[ClassmateName]: ...` (no ADK quoting wrappers or raw agent IDs).
     * Any leading `role="model"` entries left over from window truncation are dropped so Gemini always receives a `user` turn first.
     * If this turn includes a whiteboard PNG, it is attached transiently to the latest message only, and any historical images are stripped.
3. **Stream from Gemini (`ConfiguredGemini`):**
   * Chunks stream back via SSE. Hidden thought parts are filtered out and token usage metadata is captured.
   * On the first visible text chunk, `student_ttft_ms` is recorded.
   * If whiteboard mode is **off**, each text chunk is immediately yielded to the caller as a `student_text_delta` SSE event. (If whiteboard mode is **on**, deltas are held back until the complete response is ready.)
4. **Finalize & persist the student's reply (`after_model_callback`):**
   * On the final non-partial response, attaches `selected_student_id`, `student_name`, and `turn_status: "completed"` to `custom_metadata`.
   * If the model returned empty or thought-only output, swaps in `EMPTY_STUDENT_REPLY_FALLBACK` *before* ADK persists the event so the saved history matches what the teacher saw.
   * ADK writes the finalized model event to `adk.events` (leaving `Runner` as the sole writer to the `adk` schema, avoiding stale-session conflicts) and closes the runner cleanly—even if the client disconnects mid-stream.
   * If Gemini stopped for a non-`STOP` reason (such as `MAX_TOKENS` or `SAFETY`), `_log_non_stop_event` logs a structured warning.

#### Step 6: Spawn Inline Coaching Feedback in the Background

If in-the-moment feedback is enabled on the scenario and the run is persisted in Postgres:

* The orchestrator spawns a disconnect-safe background task in `BackgroundTaskRegistry`.
* That task calls Gemini directly (outside ADK's session service) with the inline coaching rubric, up to **80 prior turns** (using human student display names), and the latest teacher + student exchange, requesting structured JSON `{"feedback_items": [...]}`.
* It upserts the result into `public.inline_feedback` keyed by `(session_id, turn_id)` with status `READY` (or marks it `FAILED` on recoverable errors without crashing the turn).

#### Step 7: Finish the SSE Stream

1. **`student_response` event:** Immediately yielded to the client with the chosen student's ID, name, color, voice, full reply text, and separated latency/token telemetry (`router_ms`, `used_fast_path`, `student_ttft_ms`, `student_total_ms`, and prompt/completion/thoughts/cached tokens).
2. **`inline_feedback` (or `warning`) event:** If inline feedback was spawned, the stream waits up to 12 seconds using `asyncio.shield` (so even on timeout or client disconnect, the background task finishes saving to Postgres):
   * Ready → yields `inline_feedback` with the coaching notes.
   * Timeout or error → yields a non-fatal `warning` event (`inline_feedback_timeout` or `inline_feedback_unavailable`).
3. **`done` event:** Signals the turn is complete.

---

### Phase 3: Follow-Up Turns, Reloading, and Resetting

* **Next turns:** Repeat Phase 2. Because `adk.events` stores `selected_student_id` and `student_name` on every student event, each newly selected student sees their own past replies as `model` turns and their classmates' replies as `[ClassmateName]: ...`.
* **Session reload (`get_session_snapshot`):** Reads all visible events from `adk.events` and pairs them with the persisted coaching rows from `public.inline_feedback`.
* **Clearing a session (`clear_session`):** Checks session existence without loading event payloads (`num_recent_events=0`), deletes the session and its events from the `adk` schema, and deletes the run's rows from `public.inline_feedback`.
