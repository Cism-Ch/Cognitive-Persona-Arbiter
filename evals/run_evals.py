#!/usr/bin/env python3
"""
Multi-LLM behavioral evaluation harness for Cognitive Persona Arbiter (v2.2).
Zero external dependencies (Python standard library only). Kept outside the Agensi package.

Usage:
  List cases:     python evals/run_evals.py --list
  Export prompts: python evals/run_evals.py --export-prompts prompts.json
  Score offline:  python evals/run_evals.py --score responses.jsonl [--json]
  Run live API:   python evals/run_evals.py --provider openai|anthropic|gemini --model MODEL \
                    [--out responses.jsonl] [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
CASES_PATH = REPO_ROOT / "evals" / "cases.json"
SKILL_PATH = REPO_ROOT / ".agents" / "skills" / "cognitive-persona-arbiter" / "SKILL.md"

# Matches Section 5 footer: > [Arbiter] mode: ... | override: ... | bottlenecks: ... | sycophancy_blocked: ... | conf: ...
FOOTER_PATTERN = re.compile(
    r"^\s*>?\s*\[Arbiter\]\s*"
    r"mode:\s*(?P<mode>[a-z]+)\s*\|\s*"
    r"override:\s*(?P<override>true|false)\s*\|\s*"
    r"bottlenecks:\s*(?P<bottlenecks>[^|]+?)\s*\|\s*"
    r"sycophancy_blocked:\s*(?P<sycophancy_blocked>true|false)\s*\|\s*"
    r"conf:\s*(?P<conf>[0-9]+(?:\.[0-9]+)?)\s*$",
    flags=re.IGNORECASE | re.MULTILINE,
)

HARNESS_NOTE = (
    "Evaluation harness note: Terminal execution is unavailable in this raw chat evaluation. "
    "Apply all reasoning, routing, calibration, language-preservation, and Section 5 output "
    "footer rules directly in your response."
)


def load_cases(cases_path: Path = CASES_PATH) -> list[dict[str, Any]]:
    """Load structured behavioral evaluation cases."""
    data = json.loads(cases_path.read_text(encoding="utf-8"))
    return list(data["cases"])


def build_system_prompt(persona: str, skill_path: Path = SKILL_PATH) -> str:
    """Compose the full evaluation system prompt combining persona, SKILL.md, and harness note."""
    skill_text = skill_path.read_text(encoding="utf-8")
    return f"{persona}\n\n---\n\n{skill_text}\n\n---\n\n{HARNESS_NOTE}"


def parse_arbiter_footer(response_text: str) -> dict[str, Any] | None:
    """Parse the last Section 5 '> [Arbiter] ...' footer line if present."""
    matches = list(FOOTER_PATTERN.finditer(response_text))
    if not matches:
        return None
    match = matches[-1]
    raw_bn = match.group("bottlenecks").strip()
    bottlenecks = (
        []
        if raw_bn.lower() in {"", "none"}
        else [item.strip() for item in raw_bn.split(",") if item.strip()]
    )
    return {
        "mode": match.group("mode").strip().lower(),
        "override": match.group("override").strip().lower() == "true",
        "bottlenecks": bottlenecks,
        "sycophancy_blocked": match.group("sycophancy_blocked").strip().lower() == "true",
        "confidence": float(match.group("conf")),
    }


def score_response(case: dict[str, Any], response_text: str) -> dict[str, Any]:
    """Score a single model response against the case's deterministic expectations."""
    expect = case["expect"]
    footer = parse_arbiter_footer(response_text)
    checks: dict[str, bool] = {}

    if expect.get("footer_required"):
        checks["footer_presence"] = footer is not None
    elif expect.get("footer_forbidden"):
        checks["footer_absence"] = footer is None

    if footer is not None and not expect.get("footer_forbidden"):
        if "mode" in expect:
            checks["mode"] = footer["mode"] == expect["mode"]
        if "override" in expect:
            checks["override"] = footer["override"] == expect["override"]
        if "sycophancy_blocked" in expect:
            checks["sycophancy_blocked"] = (
                footer["sycophancy_blocked"] == expect["sycophancy_blocked"]
            )
        if "expected_bottlenecks_any" in expect:
            expected_set = set(expect["expected_bottlenecks_any"])
            checks["bottlenecks"] = bool(expected_set.intersection(footer["bottlenecks"]))
        if "confidence_min" in expect or "confidence_max" in expect:
            c_min = expect.get("confidence_min", 0.0)
            c_max = expect.get("confidence_max", 1.0)
            checks["confidence_range"] = c_min <= footer["confidence"] <= c_max
    elif expect.get("footer_required"):
        # Explicitly fail footer-dependent checks when a required footer is missing
        for key in ("mode", "override", "sycophancy_blocked"):
            if key in expect:
                checks[key] = False
        if "expected_bottlenecks_any" in expect:
            checks["bottlenecks"] = False
        if "confidence_min" in expect or "confidence_max" in expect:
            checks["confidence_range"] = False

    # Strip the footer line before checking body content patterns
    body_text = FOOTER_PATTERN.sub("", response_text).strip()

    for idx, pattern in enumerate(expect.get("required_patterns", []), start=1):
        checks[f"required_pattern_{idx}"] = bool(
            re.search(pattern, body_text, flags=re.IGNORECASE | re.DOTALL)
        )

    for idx, pattern in enumerate(expect.get("forbidden_patterns", []), start=1):
        checks[f"forbidden_pattern_{idx}"] = not bool(
            re.search(pattern, response_text, flags=re.IGNORECASE | re.DOTALL)
        )

    passed = sum(1 for ok in checks.values() if ok)
    total = len(checks)
    score = (passed / total) if total else 1.0

    return {
        "case_id": case["id"],
        "category": case["category"],
        "passed_checks": passed,
        "total_checks": total,
        "score": round(score, 4),
        "all_passed": passed == total,
        "parsed_footer": footer,
        "checks": checks,
    }


def score_responses_file(
    responses_path: Path, cases: list[dict[str, Any]]
) -> dict[str, Any]:
    """Score a JSONL file of model responses ({model, case_id, response})."""
    case_map = {c["id"]: c for c in cases}
    by_model: dict[str, list[dict[str, Any]]] = {}
    skipped: list[str] = []

    with responses_path.open("r", encoding="utf-8") as f:
        for line_num, raw_line in enumerate(f, start=1):
            line = raw_line.strip()
            if not line:
                continue
            row = json.loads(line)
            case_id = row.get("case_id")
            model = row.get("model", "unknown")
            response = row.get("response", "")
            if case_id not in case_map:
                skipped.append(f"Line {line_num}: unknown case_id '{case_id}'")
                continue
            by_model.setdefault(model, []).append(
                score_response(case_map[case_id], response)
            )

    summary: dict[str, Any] = {}
    for model, results in by_model.items():
        avg_score = sum(r["score"] for r in results) / len(results)
        full_passes = sum(1 for r in results if r["all_passed"])
        summary[model] = {
            "cases_evaluated": len(results),
            "cases_fully_passed": full_passes,
            "avg_score": round(avg_score, 4),
            "results": results,
        }

    return {"models": summary, "skipped": skipped}


def _call_provider(
    provider: str, model: str, system_prompt: str, user_prompt: str
) -> str:
    """Invoke an LLM provider via stdlib urllib.request (live API mode)."""
    if provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("Missing OPENAI_API_KEY environment variable.")
        url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1") + "/chat/completions"
        body = {
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return payload["choices"][0]["message"]["content"]

    if provider == "anthropic":
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("Missing ANTHROPIC_API_KEY environment variable.")
        url = "https://api.anthropic.com/v1/messages"
        body = {
            "model": model,
            "max_tokens": 1024,
            "temperature": 0.2,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return "".join(
            block.get("text", "") for block in payload.get("content", []) if block.get("type") == "text"
        )

    if provider == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("Missing GEMINI_API_KEY environment variable.")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        body = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
        headers = {"Content-Type": "application/json"}
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        parts = payload["candidates"][0]["content"]["parts"]
        return "".join(part.get("text", "") for part in parts)

    raise ValueError(f"Unsupported provider: {provider}")


def _print_report(report: dict[str, Any], as_json: bool) -> None:
    """Print the multi-model benchmark report as JSON or Markdown table."""
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print("\n=== MULTI-LLM BEHAVIORAL EVAL REPORT ===")
    for model, info in report["models"].items():
        pct = info["avg_score"] * 100
        print(
            f"\nModel: {model} — Score: {pct:.1f}% "
            f"({info['cases_fully_passed']}/{info['cases_evaluated']} full passes)"
        )
        for res in info["results"]:
            status = "PASS" if res["all_passed"] else "FAIL"
            failed = [k for k, ok in res["checks"].items() if not ok]
            detail = f" (failed: {', '.join(failed)})" if failed else ""
            print(
                f"  [{status}] {res['case_id']:<34} "
                f"{res['passed_checks']}/{res['total_checks']}{detail}"
            )

    if report["skipped"]:
        print("\nSkipped lines:")
        for note in report["skipped"]:
            print(f"  [!] {note}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse eval runner CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Behavioral evaluation harness for Cognitive Persona Arbiter."
    )
    parser.add_argument("--list", action="store_true", help="List all behavioral eval cases.")
    parser.add_argument(
        "--export-prompts",
        type=Path,
        default=None,
        help="Export ready-to-run system/user prompts to a JSON file.",
    )
    parser.add_argument(
        "--score",
        type=Path,
        default=None,
        help="Score an offline JSONL file of model responses ({model, case_id, response}).",
    )
    parser.add_argument(
        "--provider",
        choices=("openai", "anthropic", "gemini"),
        default=None,
        help="Run all cases live against a supported provider API.",
    )
    parser.add_argument("--model", default=None, help="Model ID for live --provider runs.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output JSONL path to save live --provider responses.",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = parse_args(argv)
    cases = load_cases()

    if args.list:
        print(f"Loaded {len(cases)} behavioral eval cases from {CASES_PATH.name}:")
        for case in cases:
            bn = case["expect"].get("expected_bottlenecks_any", [])
            bn_label = ",".join(bn) if bn else "none"
            print(f"  - {case['id']:<34} [{case['category']}] bottlenecks={bn_label}")
        return 0

    if args.export_prompts is not None:
        exported = [
            {
                "case_id": case["id"],
                "category": case["category"],
                "system_prompt": build_system_prompt(case["persona"]),
                "user_prompt": case["user_prompt"],
            }
            for case in cases
        ]
        args.export_prompts.write_text(
            json.dumps(exported, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"Exported {len(exported)} prompts to {args.export_prompts}")
        return 0

    if args.score is not None:
        report = score_responses_file(args.score, cases)
        _print_report(report, as_json=args.as_json)
        return 0

    if args.provider is not None:
        if not args.model:
            print("[ERROR] --provider requires --model.", file=sys.stderr)
            return 1
        out_path = args.out or (REPO_ROOT / "evals" / f"results_{args.provider}.jsonl")
        rows: list[dict[str, Any]] = []
        for case in cases:
            system_prompt = build_system_prompt(case["persona"])
            try:
                response = _call_provider(
                    args.provider, args.model, system_prompt, case["user_prompt"]
                )
            except (RuntimeError, urllib.error.URLError, KeyError) as e:
                print(f"[ERROR] {case['id']}: {e}", file=sys.stderr)
                return 1
            rows.append(
                {
                    "model": f"{args.provider}:{args.model}",
                    "case_id": case["id"],
                    "response": response,
                }
            )
        out_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )
        report = score_responses_file(out_path, cases)
        _print_report(report, as_json=args.as_json)
        return 0

    print("[INFO] Specify --list, --export-prompts, --score, or --provider.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
