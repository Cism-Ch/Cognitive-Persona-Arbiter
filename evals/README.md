# Multi-LLM Behavioral Evaluation Harness

This directory lives **outside** `.agents/skills/cognitive-persona-arbiter/` so the Agensi skill package stays 100% offline with zero API keys or extra context bloat.

## Coverage (`cases.json`)

The suite defines **11 behavioral cases** covering all **6 bottlenecks** (`sycophancy_risk`, `persona_overconfidence`, `instruction_conflict`, `attention_overhead`, `context_rot`, `static_policy_lock`), all 3 routing modes, short general prompts with implicit premises, hybrid casual+technical prompts, clean conversational silence, multilingual user-language preservation, and `/arbiter-debug` on a fresh repository.

## Usage

List all cases:

```bash
python evals/run_evals.py --list
```

Export ready-to-run prompts (for manual or external multi-model testing):

```bash
python evals/run_evals.py --export-prompts evals/prompts.json
```

Score an offline JSONL file of responses (one JSON object per line with `{"model": "...", "case_id": "...", "response": "..."}`):

```bash
python evals/run_evals.py --score evals/responses.jsonl
python evals/run_evals.py --score evals/responses.jsonl --json
```

Run live against an API provider (uses only stdlib `urllib.request` + your environment key):

```bash
# OpenAI (requires OPENAI_API_KEY)
python evals/run_evals.py --provider openai --model gpt-4.1

# Anthropic (requires ANTHROPIC_API_KEY)
python evals/run_evals.py --provider anthropic --model claude-sonnet-4-5

# Gemini (requires GEMINI_API_KEY)
python evals/run_evals.py --provider gemini --model gemini-2.5-pro
```
