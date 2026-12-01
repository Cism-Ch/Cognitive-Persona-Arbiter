# Cognitive Persona Arbiter (v2.1)

Anti-drift cognitive regulation middleware for AI coding agents. It decouples logical reasoning from agent personas, blocks sycophancy, enforces epistemic confidence calibration, and logs append-only telemetry **without polluting the model's context window**.

Packaged as a self-contained **Agensi** skill (`SKILL.md`, `scripts/`, `references/`, `assets/`) that also works natively in local `.agent/skills/` workspaces.

## Package & Runtime Layout

```text
.agent/
├── skills/
│   └── cognitive-persona-arbiter/          # Self-contained Agensi skill package
│       ├── SKILL.md                        # Cognitive arbitration protocol v2.1
│       ├── README.md                       # Skill documentation
│       ├── scripts/
│       │   └── arbiter_audit.py            # Atomic recorder, validator & audit CLI
│       ├── references/
│       │   ├── telemetry_schema.md         # Full schema, calibration & CLI reference
│       │   └── examples.md                 # Before/after arbitration scenarios
│       └── assets/
│           └── arbiter_state.template.json # Initial snapshot template
└── telemetry/                              # Host-project runtime data (outside package)
    ├── arbiter_state.json                  # Instantaneous state (always 10 lines, LLM-readable)
    └── arbiter_history.jsonl               # Append-only log (NEVER read by the LLM)
```

## Key Principles

1. **Mode Routing & Deterministic Override**: Classifies every turn (`deterministic`, `analytical`, `conversational`) and disables all stylistic persona layers during technical, logical, or architectural work.
2. **Anti-Sycophancy Hierarchy**: Factual accuracy, security, and direct premise correction always outrank persona warmth or agreeableness.
3. **Anti-Context Rot & Atomic Recording**: Only `arbiter_state.json` (enforced `<= 15` lines) may enter context. `scripts/arbiter_audit.py --record` validates payloads, acquires a cross-platform OS file lock (`.arbiter_telemetry.lock`) for safe multi-agent concurrency, atomically replaces state, and appends to `arbiter_history.jsonl`.
4. **Controlled Visibility**: Silent on normal turns; emits a one-line notice on first telemetry init, a compact `> [Arbiter] ...` footer when an arbitration triggers, and a full diagnostic on `/arbiter-debug`.

> **Progressive Disclosure Scope:** Like all Agent Skills, this protocol applies to the active session once loaded. If you want it enforced unconditionally across every new conversation in a local repository, reference it in your project-level agent rules.

## CLI Usage

Run a cognitive audit (works from the project root or any subdirectory, walking up to `.git` or stopping before `$HOME`):

```bash
python .agent/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py
```

Strict validation mode (exits `1` on any history or `arbiter_state.json` schema error, ideal for CI):

```bash
python .agent/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --strict
```

Machine-readable JSON output:

```bash
python .agent/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --json
```

Atomically record an arbitration event:

```bash
python .agent/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --record \
  --mode deterministic --override true \
  --bottlenecks instruction_conflict,sycophancy_risk \
  --sycophancy-blocked true --confidence 0.95
```

### Git Hygiene for Telemetry

Files in `.agent/telemetry/` update across sessions. To keep telemetry local-only in a host repository, add the following line to `.gitignore`:

```gitignore
.agent/telemetry/
```

## Agensi Submission Metadata

- **Package folder**: `.agent/skills/cognitive-persona-arbiter/`
- **Package files**:
  - `SKILL.md`
  - `README.md`
  - `scripts/arbiter_audit.py`
  - `references/telemetry_schema.md`
  - `references/examples.md`
  - `assets/arbiter_state.template.json`
- **Requirements**: `["Python 3.9+"]` (standard library only, zero external dependencies)
- **Declared permissions**:
  - `tools`: `["file_read", "file_write", "terminal"]`
  - `file_scopes`: `[".agent/telemetry/*"]`
  - `hosts`: `[]` (100% offline)
