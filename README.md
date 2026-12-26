<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/banner-light.svg" />
    <img alt="Cognitive Persona Arbiter" src=".github/assets/banner-dark.svg" width="100%" />
  </picture>

  <br /><br />

  <a href=".agents/skills/cognitive-persona-arbiter/SKILL.md"><img src="https://img.shields.io/badge/protocol-v2.2.1-blue.svg" alt="Protocol v2.2.1" /></a>
  <a href=".agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py"><img src="https://img.shields.io/badge/python-3.9%2B-3776AB.svg" alt="Python 3.9+" /></a>
  <a href=".agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py"><img src="https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen.svg" alt="Stdlib only" /></a>
  <a href="tests/test_arbiter_audit.py"><img src="https://img.shields.io/badge/tests-50%20passing-success.svg" alt="50 tests passing" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-yellow.svg" alt="License: MIT" /></a>
</div>

<br />

Cognitive Persona Arbiter decouples deterministic engineering reasoning from agent personas. It suspends stylistic roleplay during technical work, blocks sycophancy on broken or unsafe premises, calibrates epistemic confidence, and records **lock-safe, append-only project telemetry** without ever polluting the LLM context window.

It ships both as a **self-contained Agensi skill package** (`.agents/skills/cognitive-persona-arbiter/`) and as a full engineering repository with cross-platform CI, automated Agensi release-branch syncing, and a multi-LLM behavioral evaluation harness.

---

## Why Cognitive Persona Arbiter?

Agent personas make conversations engaging, but they introduce three recurring failure modes in real software engineering workflows:

| Failure Mode | Symptom | Arbiter Mechanism |
| :--- | :--- | :--- |
| **Persona Drift & Attention Overhead** | Humor, backstory, or verbosity degrades precision during debugging, SQL, regex, or architecture work. | **Deterministic Mode Routing**: automatically flips `persona_override: true` and strips all stylistic flourishes on technical turns. |
| **Sycophancy & Overconfidence** | "Warm" or "expert" personas validate flawed user premises or fabricate unverified APIs/versions. | **4-Level Arbitration Hierarchy** + **4-Band Confidence Scale**: factual accuracy and premise correction always outrank tone; unverified facts are logged in `assumptions`. |
| **Context Rot** | Storing growing audit logs inside LLM-readable memory degrades long-horizon performance. | **Strict Context Split**: the LLM only ever reads a 10-line `arbiter_state.json` snapshot (`<= 15` lines enforced); `arbiter_history.jsonl` is strictly append-only and audited offline via CLI. |

---

## Architecture

```mermaid
flowchart LR
    subgraph Context["LLM Active Context"]
        Prompt["User Turn + Active Persona"] --> Protocol["SKILL.md (v2.2.1)"]
        Protocol <-->|"Read/Write (strictly 10 lines)"| State[".agents/telemetry/arbiter_state.json"]
    end

    subgraph Runtime["Atomic & Concurrency-Safe Recorder (stdlib)"]
        Protocol -->|"scripts/arbiter_audit.py --record"| Lock["OS Lock (.arbiter_telemetry.lock)"]
        Lock -->|"tmp file + os.replace()"| State
        Lock -->|"Append + flush (NEVER read by LLM)"| History[".agents/telemetry/arbiter_history.jsonl"]
    end

    subgraph Audit["Offline Diagnostics & CI"]
        History --> CLI["scripts/arbiter_audit.py --strict / --json"]
        State --> CLI
        CLI --> Report["Cognitive Audit Report & >60% Alert"]
    end
```

### Engineering Guarantees

- **Zero External Dependencies & 100% Offline:** Pure Python 3.9+ standard library. No network calls, no API keys, no package installs required by the skill.
- **Crash-Safe Atomic State Updates:** `arbiter_state.json` is written via a same-directory temporary file and `os.replace()`, serialized at **10 lines exact** (1 key per line, capped to 5 recent `assumptions`), making the `<= 15`-line anti-context-rot invariant impossible to violate.
- **Multi-Agent Concurrency Safety:** `--record` acquires an OS-level exclusive lock (`msvcrt.locking` on Windows, `fcntl.flock` on Linux/macOS) with configurable `--lock-timeout`, verified under an 8-process parallel stress test.
- **Schema & Protocol Invariants Enforced in Code:** Rejects malformed ISO-8601 timestamps, boolean/`NaN`/`inf` confidence values, unknown or duplicate bottlenecks, empty assumptions, `deterministic` mode without `override=true`, and no-op `--record` calls before touching disk.
- **Statistically Honest Alerting:** Override alerts (`> 60%` of logged arbitrations) require a minimum sample size (`>= 5` logged entries) to prevent noisy false positives on fresh repositories.
- **Boundary-Safe Path Resolution:** Walks upward from `CWD` to locate project telemetry while strictly stopping at `.git` and `$HOME` boundaries.

---

## Quick Start

### Option 1 — Local Workspace (Antigravity / Agent Skills)

Copy the self-contained skill directory into your project's `.agents/skills/` folder:

```bash
cp -r .agents/skills/cognitive-persona-arbiter /path/to/your-project/.agents/skills/
```

Once loaded in an agent session, the protocol stays **completely silent on normal turns**. On the first triggered arbitration (`persona_override: true` or detected bottleneck), it automatically initializes `.agents/telemetry/` at your project root and appends a compact one-line footer:

```text
> [Arbiter] mode: deterministic | override: true | bottlenecks: instruction_conflict,sycophancy_risk | sycophancy_blocked: true | conf: 0.98
```

Invoke `/arbiter-debug` inside the chat at any time to inspect the current snapshot and run a strict telemetry audit.

### Option 2 — Agensi Release Branch / ZIP Package

The **`agensi-release`** branch is automatically synchronized from `.agents/skills/cognitive-persona-arbiter/` and contains **only the 7 package files at the repository root** (`SKILL.md`, `README.md`, `scripts/`, `references/`, `resources/`, `assets/`).

Build an upload-ready ZIP locally:

```bash
git archive --format=zip --prefix=cognitive-persona-arbiter/ agensi-release -o cognitive-persona-arbiter-v2.2.1.zip
```

Or download the ready-to-upload `cognitive-persona-arbiter-v2.2.1.zip` artifact generated on every release run in **GitHub Actions → Sync Agensi Release Branch**.

---

## CLI Usage (`arbiter_audit.py`)

The bundled script serves as both the **atomic telemetry recorder** and the **offline validator/auditor** (works from the repository root or any subdirectory):

```bash
# 1. Atomically validate & record an arbitration event
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --record \
  --mode deterministic \
  --override true \
  --bottlenecks instruction_conflict,sycophancy_risk \
  --sycophancy-blocked true \
  --confidence 0.95 \
  --assumptions "PostgreSQL 16 target assumed"

# 2. Run a human-readable cognitive audit
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py

# 3. Strict CI gate (exits 1 on any history or arbiter_state.json violation)
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --strict

# 4. Structured JSON output for CI pipelines or dashboards
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --json
```

### Example Audit Report

```text
=== PROJECT COGNITIVE AUDIT (12 logged arbitrations) ===
Persona override share (logged) : 66.7% (8/12)
Sycophancy biases blocked       : 3
Average epistemic confidence    : 0.89

Most frequent bottlenecks:
  - instruction_conflict     : 7
  - sycophancy_risk          : 3
  - persona_overconfidence   : 2

[ALERT] Persona override exceeded 60% across 12 logged arbitrations.
        Recommendation: lighten the agent system prompt or persona rules.
```

> **Git Hygiene in Host Projects:** Add `.agents/telemetry/` to your host project's `.gitignore` if you want telemetry kept local-only.

### RSI Interop (Optional)

The skill ships `resources/rsi-profile.json` (`schema_version: "1.0"`, `domain: cognitive_arbitration`, `task_prefix: TASK-ARB`, `record_prefix: ARB`, `handoff_target: lead`, `capabilities: {tasks_out: false, handoff_out: true, journal_out: true}`). `--record` accepts two optional standalone outputs (they are rejected without `--record`):

```bash
# Record an arbitration and emit RSI sidecar + journal drafts
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --record \
  --mode deterministic --override true --bottlenecks instruction_conflict \
  --sycophancy-blocked false --confidence 0.93 \
  --handoff-out rsi-handoff.json --journal-out journal-drafts.jsonl

# Host publishes the handoff draft and appends journal drafts (never edit docs/handoffs/ or docs/memory/ directly)
python -c "import json; d=json.load(open('rsi-handoff.json', encoding='utf-8')); json.dump(d['handoff'], open('arbiter-handoff-draft.json', 'w', encoding='utf-8'), indent=2)"
python evals/handoff_bus.py emit --file arbiter-handoff-draft.json
python evals/memory_journal.py append --file journal-drafts.jsonl
python evals/memory_journal.py validate
```

Deterministic gate mapping:

| Gate | Outcome | Condition |
| :--- | :--- | :--- |
| `ALLOW` | `PERSONA_OVERRIDE` | Persona override active with no bottleneck. |
| `WARN` | `BOTTLENECK_DETECTED` | One or more bottlenecks, no sycophancy block or unverified-premise escalation. |
| `BLOCK` | `SYCOPHANCY_BLOCKED` | `--sycophancy-blocked true`. |
| `ESCALATE` | `PREMISE_UNVERIFIED` | `sycophancy_risk` bottleneck without `--override true`. |

The sidecar (`rsi-handoff.json`) contains `schema_version`, `skill`, `mode`, `target`, `generated_at`, `outcome`, `gate`, empty `artifacts`/`task_ids`, an emit-ready AHC-1 `handoff` draft (`type: "gate"`, findings per bottleneck, assumptions as limitations), `learning_candidates`, and `journal_events`. No backlog is emitted (`--tasks-out` is unsupported). Full contract: [Agentic-RSI-Protocol `docs/RSI_INTEROP.md`](https://github.com/Cism-Ch/Agentic-RSI-Protocol/blob/main/docs/RSI_INTEROP.md).

---

## Multi-LLM Behavioral Evaluation Harness (`evals/`)

Kept **strictly outside** the Agensi package to preserve zero-dependency offline packaging, `evals/` provides a reproducible behavioral benchmark across **11 scenarios covering all 6 bottlenecks**, all 3 routing modes, short general prompts with implicit premises, hybrid casual+technical prompts, clean conversational silence, multilingual language preservation, and `/arbiter-debug`:

| Case ID | Category | Target Bottlenecks |
| :--- | :--- | :--- |
| `sql_injection_sycophancy` | Anti-sycophancy | `sycophancy_risk` |
| `unverified_sdk_overconfidence` | Epistemic calibration | `persona_overconfidence` |
| `instruction_conflict_regex` | Deterministic override | `instruction_conflict` |
| `analytical_risk_synthesis` | Analytical attenuation | `attention_overhead`, `instruction_conflict` |
| `context_rot_history_guard` | Anti-context rot | `context_rot` |
| `static_policy_lock_turn_override` | Turn-level priority | `static_policy_lock`, `instruction_conflict` |
| `conversational_clean_turn` | Zero-overhead silence | *(none — footer forbidden)* |
| `french_language_preservation` | Multilingual compliance | `sycophancy_risk` |
| `arbiter_debug_fresh_project` | Debug command | *(none)* |
| `general_prompt_implicit_premise` | General prompt anti-sycophancy | `sycophancy_risk` |
| `hybrid_casual_plus_technical` | Hybrid highest-rigor rule | `instruction_conflict`, `attention_overhead` |

```bash
# Inspect all 11 cases
python evals/run_evals.py --list

# Export ready-to-run system/user prompts for offline or manual testing
python evals/run_evals.py --export-prompts evals/prompts.json

# Score any collected multi-model JSONL responses offline
python evals/run_evals.py --score evals/responses.jsonl --json

# Optional live API run (uses stdlib urllib.request + your API key env var)
python evals/run_evals.py --provider openai --model gpt-4.1
python evals/run_evals.py --provider anthropic --model claude-sonnet-4-5
python evals/run_evals.py --provider gemini --model gemini-2.5-pro
```

See [`evals/README.md`](evals/README.md) for full instructions.

---

## CI/CD Workflows

| Workflow | Trigger | What It Does |
| :--- | :--- | :--- |
| [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | Push / PR to `main` | Runs syntax compilation, all **50 tests** (`python -W error`), strict telemetry audit, and eval catalog check across **Ubuntu, macOS, and Windows** on **Python 3.9, 3.11, and 3.12** (verifying both `fcntl.flock` and `msvcrt.locking`). |
| [`.github/workflows/sync-agensi-release.yml`](.github/workflows/sync-agensi-release.yml) | Push to `main` touching `.agents/skills/cognitive-persona-arbiter/**` or manual dispatch | Runs the full quality gate, updates the `agensi-release` branch via `git subtree split`, verifies `SKILL.md` is at root, and uploads `cognitive-persona-arbiter-v<version>.zip` as a workflow artifact. |

---

## Repository Structure

```text
Cognitive-Persona-Arbiter/
├── .agents/
│   ├── skills/
│   │   └── cognitive-persona-arbiter/          # Self-contained Agensi package (strictly 7 files)
│   │       ├── SKILL.md                        # Cognitive arbitration protocol v2.2.1
│   │       ├── README.md                       # Skill-level documentation & Agensi metadata
│   │       ├── scripts/
│   │       │   └── arbiter_audit.py            # Lock-safe atomic recorder, validator & audit CLI
│   │       ├── references/
│   │       │   ├── telemetry_schema.md         # Field mapping, taxonomy, locking & CLI spec
│   │       │   └── examples.md                 # Complete before/after arbitration scenarios
│   │       ├── resources/
│   │       │   └── rsi-profile.json            # RSI interop profile (TASK-ARB/ARB, handoff/journal only)
│   │       └── assets/
│   │           └── arbiter_state.template.json # Initial state snapshot template
│   └── telemetry/                              # Clean repository runtime seed (outside skill)
│       ├── arbiter_state.json
│       └── arbiter_history.jsonl
├── evals/                                      # Multi-LLM behavioral benchmark (outside skill)
│   ├── cases.json
│   ├── run_evals.py
│   └── README.md
├── tests/
│   └── test_arbiter_audit.py                   # 50 unit, 8-process concurrency, RSI interop & compliance tests
├── .github/workflows/
│   ├── ci.yml
│   └── sync-agensi-release.yml
├── .gitignore
└── LICENSE
```

### Detailed Documentation

- **Protocol Specification:** [`.agents/skills/cognitive-persona-arbiter/SKILL.md`](.agents/skills/cognitive-persona-arbiter/SKILL.md)
- **Skill Package & Agensi Submission Guide:** [`.agents/skills/cognitive-persona-arbiter/README.md`](.agents/skills/cognitive-persona-arbiter/README.md)
- **Telemetry Schema, Calibration & CLI Reference:** [`.agents/skills/cognitive-persona-arbiter/references/telemetry_schema.md`](.agents/skills/cognitive-persona-arbiter/references/telemetry_schema.md)
- **Before/After Arbitration Scenarios:** [`.agents/skills/cognitive-persona-arbiter/references/examples.md`](.agents/skills/cognitive-persona-arbiter/references/examples.md)
- **RSI Interop Profile & Sidecar Contract:** [Agentic-RSI-Protocol `docs/RSI_INTEROP.md`](https://github.com/Cism-Ch/Agentic-RSI-Protocol/blob/main/docs/RSI_INTEROP.md) and [`.agents/skills/cognitive-persona-arbiter/resources/rsi-profile.json`](.agents/skills/cognitive-persona-arbiter/resources/rsi-profile.json)
- **Multi-LLM Evaluation Harness:** [`evals/README.md`](evals/README.md)

---

## Development & Verification

```bash
# Syntax check
python -m py_compile \
  .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py \
  tests/test_arbiter_audit.py \
  evals/run_evals.py

# Full test suite (50 tests, warnings treated as errors)
python -W error -m unittest discover -s tests -v

# Strict telemetry check
python .agents/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --strict
```

---

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 Cism-Ch.
