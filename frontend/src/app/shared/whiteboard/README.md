# Shared Whiteboard Guide

The interactive whiteboard appears alongside the conversation in both **Classroom** and **1-on-1 Live** sessions whenever a scenario has `whiteboard_enabled` turned on.

It displays two kinds of content:

- **Structured math elements** (equal-group boxes, empty boxes, text/equation notes, row×column arrays, number lines, and linear equations on a coordinate plane), which students and teachers can both inspect and reference.
- **Freehand ink strokes**, which are teacher-drawn sketches sent to the model as part of the board snapshot.

> **Important:** **Pen**, **Pin**, **Label**, and **Erase** are **tool modes**. Clicking one of those buttons only switches the active mode (highlighted in teal); nothing changes on the board until you draw on or click the canvas (or click an element chip below it).

---

## Toolbar Controls

### Tool Modes

| Control | How to use | What it is supposed to do |
| --- | --- | --- |
| **Pen** (default) | Select **Pen**, then click and drag on the canvas. | Draws a freehand ink stroke (simplified on pointer release, max 50 strokes / 200 points per stroke). Single clicks without dragging are ignored. |
| **Pin** | Select **Pin**, then click a structured element (equal group or line) on the canvas or its chip below. | Highlights/pins that element with a dashed amber outline and sends it as `focused_element_id` on the next turn so the student knows what you are pointing at. Clicking the pinned element again unpins it. Only works on structured elements, not freehand strokes. |
| **Label** | Type text into the **Label** input field, select **Label**, then click a structured element (or its chip). | Sets/renames the element's label, clears any `missing_labels` imperfection so the label renders on the canvas, and queues a `label_element` op for the next turn. Clicking an element with a blank input shows an inline warning and focuses the **Label** input. |
| **Erase** | Select **Erase**, then click a structured element/chip, or click/drag across freehand strokes. | Deletes the clicked element (`erase` op) or removes touched freehand strokes (`freehand_changed: true`). Hit targets scale automatically so lines and strokes remain at least ~24 CSS px wide on narrower screens. |

### Pen Color Swatches

| Swatch | Hex | Behavior |
| --- | --- | --- |
| **Slate** (default) | `#1e293b` | Sets the active pen color and automatically switches back to **Pen** mode. |
| **Teal** | `#0d9488` | Same as above. |
| **Coral** | `#e11d48` | Same as above. |

### Stamp Inputs & Buttons

| Control | Default / Bounds | What it is supposed to do |
| --- | --- | --- |
| **Label** input | Empty | Shared text field used by stamp buttons and the **Label** tool. Trimmed before use. |
| **Item count** input | `3` (clamped `0–50`) | Number of dots placed inside the next equal-group stamp (`0` creates an empty group box). |
| **+ Group** | — | Adds a new teacher `equal_groups` element with the chosen item count and label (defaults to `Group N` if the label input is blank). |
| **Slope (`m`)** input | `1` (step `0.5`) | Slope of the next linear equation (`y = mx + b`). |
| **y-intercept (`b`)** input | `0` (step `1`) | y-intercept of the next linear equation (`y = mx + b`). |
| **+ Line** | — | Plots a new teacher `coordinate_plane` line using `y = mx + b` and the label input (defaults to `y = mx + b` if blank). The coordinate axes render automatically whenever any line element exists. |
| **+ Box** | — | Adds an empty labeled rectangle (`box` element, defaults to `Box N`). |
| **Note text** input & **+ Note** | Empty | Adds a `text_note` card displaying short text or an equation (up to 240 chars). |
| **Rows / Cols** inputs & **+ Array** | `3` × `4` (clamped `1–12`) | Adds an `array` grid / area model with the chosen dimensions. |
| **Min / Max / Marks** inputs & **+ Number Line** | `0` to `10` (`-1000..1000`, up to 12 comma-separated marks) | Adds a `number_line` with evenly spaced ticks and optional marked points. |

### History, Clear, and Version

| Control | What it is supposed to do |
| --- | --- |
| **Undo** | Steps back through local board edits (up to 30 snapshots), restoring elements, strokes, and pinned focus. Disabled when there is no local history (for example, right after a server sync). |
| **Redo** | Re-applies an undone local edit. |
| **Clear board** (trash icon) | Removes all structured elements, freehand strokes, and pinned focus, and queues a `clear_board` op. |
| **`vN` badge** | Displays the current server-authoritative `board_version`. |

---

## Controls Below the Canvas

- **Element chips** (shown when at least one structured element exists): Keyboard-accessible pill buttons for each element. Clicking a chip applies the current tool mode (**Label**, **Erase**, or **Pin**); when **Pen** is active, clicking a chip pins/unpins that element.
- **Narrator status bar** (`aria-live="polite"`): Shows a deterministic text summary of what is currently on the board (used for both accessibility and model context).

---

## How Changes Sync

- **Classroom (SSE):** Local edits (stamps, labels, erases, freehand strokes, pin) are sent when you submit your next turn along with a downscaled canvas snapshot (when primitives or freehand ink changed). The server returns a `whiteboard_update` event with the new `board_version` and clears local undo history.
- **1-on-1 Live (WebSocket):** Board changes are debounced (`1200ms`) and sent automatically as `whiteboard_update` messages, or flushed immediately when you send a text message.
- **Version conflicts:** If the server board version moved ahead, an amber banner explains that the board was updated from the server and unsent local freehand strokes were kept so you can submit again.

---

## Notes / Limitations

- **Pin scope:** **Pin** applies only to structured elements (`equal_groups`, `box`, `text_note`, `array`, `number_line`, and `coordinate_plane`), not freehand strokes.
- **Disabled state:** All controls lock while a classroom turn is in flight or while a 1-on-1 Live session is not `connected`.
- **Tool cursors & hints:** Selecting **Pin**, **Label**, or **Erase** updates the canvas cursor (`pointer`, `text`, or `cell`) and shows an inline hint bar below the toolbar. Freehand strokes ignore clicks outside **Erase** mode so they do not block elements underneath.
