# Cognitive Persona Arbiter

Anti-drift cognitive regulation middleware for AI coding agents — decoupling deterministic reasoning from agent personas, blocking sycophancy, calibrating epistemic confidence, and recording lock-safe append-only telemetry without polluting the model context window.

## Repository Structure

```text
Cognitive-Persona-Arbiter/
├── .agent/
│   ├── skills/
│   │   └── cognitive-persona-arbiter/    # Self-contained Agensi skill package (6 files)
│   │       ├── SKILL.md                  # Cognitive arbitration protocol v2.1.0
│   │       ├── README.md                 # Skill documentation & Agensi metadata
│   │       ├── scripts/
│   │       │   └── arbiter_audit.py      # Lock-safe --record writer, validator & audit CLI
│   │       ├── references/
│   │       │   ├── telemetry_schema.md   # Schema, locking, calibration & CLI spec
│   │       │   └── examples.md           # Before/after arbitration scenarios
│   │       └── assets/
│   │           └── arbiter_state.template.json
│   └── telemetry/                        # Host-project runtime seed (outside skill package)
│       ├── arbiter_state.json
│       └── arbiter_history.jsonl
├── evals/                                # Multi-LLM behavioral evaluation harness (outside package)
│   ├── cases.json                        # 9 scenarios covering all 6 bottlenecks
│   ├── run_evals.py                      # Offline --score & live --provider runner (stdlib only)
│   └── README.md
├── tests/
│   └── test_arbiter_audit.py             # 44 unit, 8-process concurrency & Agensi compliance tests
├── .github/workflows/
│   ├── ci.yml                            # Cross-platform CI (Linux, macOS, Windows × Python 3.9–3.12)
│   └── sync-agensi-release.yml           # Auto-syncs agensi-release branch & builds Agensi ZIP artifact
└── LICENSE                               # MIT
```

## Documentation

- **Skill package documentation & Agensi metadata:** [`.agent/skills/cognitive-persona-arbiter/README.md`](.agent/skills/cognitive-persona-arbiter/README.md)
- **Protocol specification:** [`.agent/skills/cognitive-persona-arbiter/SKILL.md`](.agent/skills/cognitive-persona-arbiter/SKILL.md)
- **Telemetry schema & CLI reference:** [`.agent/skills/cognitive-persona-arbiter/references/telemetry_schema.md`](.agent/skills/cognitive-persona-arbiter/references/telemetry_schema.md)
- **Multi-LLM evaluation harness:** [`evals/README.md`](evals/README.md)

## Quick Verification

Requires **Python 3.9+** (standard library only, zero third-party dependencies):

```bash
# Run all 44 unit, concurrency & Agensi compliance tests
python -W error -m unittest discover -s tests -v

# Run the telemetry validator in strict mode (or --json for CI)
python .agent/skills/cognitive-persona-arbiter/scripts/arbiter_audit.py --strict

# List the 9 multi-LLM behavioral evaluation cases
python evals/run_evals.py --list
```

## License

MIT — see [`LICENSE`](LICENSE).
