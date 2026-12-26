# Cognitive Persona Arbiter (v2.2)

Anti-drift cognitive regulation middleware for AI coding agents. It decouples logical reasoning from agent personas, blocks sycophancy, enforces epistemic confidence calibration, handles short/general and hybrid prompts cleanly, and logs append-only telemetry **without polluting the model's context window**.

Packaged as a self-contained **Agensi** skill (`SKILL.md`, `scripts/`, `references/`, `assets/`, `resources/`) that also works natively in local `.agents/skills/` workspaces.

## Package & Runtime Layout

```text
.agents/
├── skills/
│   └── cognitive-persona-arbiter/          # Self-contained Agensi skill package
│       ├── SKILL.md                        # Cognitive arbitration protocol v2.2
│       ├── README.md                       # Skill documentation
│       ├── scripts/
│       │   └── arbiter_audit.py            # Atomic recorder, validator & audit CLI
│       ├── references/
│       │   ├── telemetry_schema.md         # Full schema, calibration & CLI reference
│       │   └── examples.md                 # Before/after arbitration scenarios
│       ├── resources/
│       │   └── rsi-profile.json            # RSI interop profile (TASK-ARB/ARB, handoff/journal only)
│       └── assets/
│           └── arbiter_state.template.json # Initial snapshot template
└── telemetry/                              # Host-project runtime data (outside package)
    ├── arbiter_state.json                  # Instantaneous state (always 10 lines, LLM-readable)
    └── arbiter_history.jsonl               # Append-only log (NEVER read by the LLM)
```

## Key Principles

1. **Mode Routing & Highest-Rigor Hybrid Rule**: Classifies every turn (`deterministic > analytical > conversational`), disabling stylistic persona layers on code, architecture, and short operational repo requests, while routing general factual checks and critical evaluations to `analytical`.
2. **Anti-Sycophancy Hierarchy**: Factual accuracy, security, and direct premise correction always outrank persona warmth or agreeableness.
3. **Anti-Context Rot & Atomic Recording**: Only `arbiter_state.json` (enforced `<= 15` lines) may enter context. `scripts/arbiter_audit.py --record` validates payloads, acquires a cross-platform OS file lock (`.arbiter_telemetry.lock`) for safe multi-agent concurrency, atomically replaces state, and appends to `arbiter_history.jsonl`.
4. **Controlled Visibility**: Completely silent on normal turns (including clean `analytical` turns with no bottlenecks); emits a one-line notice on first telemetry init, a compact `> [Arbiter] ...` footer when an arbitration triggers, and a full diagnostic on `/arbiter-debug`.
5. **AHC-1 Handoff Integrity**: When the host project provides `evals/handoff_bus.py`, the arbiter checks `inbox --to cognitive-persona-arbiter`, refuses silent downgrades of `BLOCK`/`ESCALATE` gates, and emits immutable arbitration gate manifests under `docs/handoffs/`.

## How to Trigger (Agensi & Local Workspaces)

- **On-Demand via Agensi (no repo install needed):** Tell your agent at the start of a session:
  > *"Load and follow my AI Agent Anti-Drift & Anti-Sycophancy Guardrail skill for this session."*
  The protocol governs the active session and creates `.agents/telemetry/` at your project root only when an arbitration triggers.
- **Always-On in a Local Repository:** Place this folder in `.agents/skills/cognitive-persona-arbiter/` and add one line to your persistent project rules (`AGENTS.md`, `GEMINI.md`, or `.agents/rules/`):
  ```markdown
  Before answering technical, review, evaluation, or factual project questions, load and follow `.agents/skills/cognitive-persona-arbiter/SKILL.md`.
  ```
- **On-Demand Inspection:** Type `/arbiter-debug` in any active session to display the current state snapshot and run a strict telemetry audit.

## CLI Usage

Run a cognitive audit (works from the project root or any subdirectory, walking up to `.git` or stopping before `$HOME`):

```bash
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py
```

Strict validation mode (exits `1` on any history or `arbiter_state.json` schema error, ideal for CI):

```bash
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --strict
```

Machine-readable JSON output:

```bash
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --json
```

Atomically record an arbitration event:

```bash
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --record \
  --mode deterministic --override true \
  --bottlenecks instruction_conflict,sycophancy_risk \
  --sycophancy-blocked true --confidence 0.95
```

### RSI Interop (Optional)

The skill ships `resources/rsi-profile.json` (`schema_version: "1.0"`, `domain: cognitive_arbitration`, `task_prefix: TASK-ARB`, `record_prefix: ARB`, `handoff_target: lead`, `capabilities: {tasks_out: false, handoff_out: true, journal_out: true}`). `--handoff-out` and `--journal-out` are accepted only together with `--record`; `--tasks-out` is intentionally unsupported. Outputs are written at caller-selected paths and never touch `docs/TASKS.md`, `docs/handoffs/`, or `docs/memory/`.

```bash
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --record \
  --mode deterministic --override true --bottlenecks instruction_conflict \
  --sycophancy-blocked false --confidence 0.93 \
  --handoff-out rsi-handoff.json --journal-out journal-drafts.jsonl

# Host merge (run by the host repository, never by the skill)
python -c "import json; d=json.load(open('rsi-handoff.json', encoding='utf-8')); json.dump(d['handoff'], open('arbiter-handoff-draft.json', 'w', encoding='utf-8'), indent=2)"
python evals/handoff_bus.py emit --file arbiter-handoff-draft.json
python evals/memory_journal.py append --file journal-drafts.jsonl
python evals/memory_journal.py validate
python evals/memory_journal.py render
```

- **Gate mapping (`_classify_arbitration_gate`):**

| Gate | Outcome | Condition |
| :--- | :--- | :--- |
| `ALLOW` | `PERSONA_OVERRIDE` | Override active with no bottleneck. |
| `WARN` | `BOTTLENECK_DETECTED` | Bottleneck(s) detected, not blocked or escalated. |
| `BLOCK` | `SYCOPHANCY_BLOCKED` | `--sycophancy-blocked true`. |
| `ESCALATE` | `PREMISE_UNVERIFIED` | `sycophancy_risk` bottleneck without `--override true`. |

- **Handoff sidecar (`rsi-handoff.json`):** `schema_version`, `skill`, `mode`, `target`, `generated_at`, `outcome`, `gate`, `artifacts: []`, `task_ids: []`, `handoff` (emit-ready AHC-1 `type: "gate"` draft with one finding per bottleneck and assumptions as `limitations`), `learning_candidates`, and `journal_events`.
- **Journal drafts (`journal-drafts.jsonl`):** `FINDING` when bottlenecks/block occurred, otherwise `TELEMETRY`; `actor: {kind: "skill", id: "cognitive-persona-arbiter"}`, `status: "OPEN"`, no `id`/`created_at`/`evidence`.
- **Canonical contract:** `docs/RSI_INTEROP.md` in the Agentic-RSI-Protocol repository (host-side contract; the package itself stays 100% offline).

### Git Hygiene for Telemetry

Files in `.agents/telemetry/` update across sessions. To keep telemetry local-only in a host repository, add the following line to `.gitignore`:

```gitignore
.agents/telemetry/
```

## Agensi Submission Metadata

- **Package folder**: `.agents/skills/cognitive-persona-arbiter/`
- **Package files**:
  - `SKILL.md`
  - `README.md`
  - `scripts/arbiter_audit.py`
  - `references/telemetry_schema.md`
  - `references/examples.md`
  - `assets/arbiter_state.template.json`
  - `resources/rsi-profile.json`
- **Requirements**: `["Python 3.9+"]` (standard library only, zero external dependencies)
- **Declared permissions**:
  - `tools`: `["file_read", "file_write", "terminal"]`
  - `file_scopes`: `[".agents/telemetry/*"]`
  - `hosts`: `[]` (100% offline)
