#!/usr/bin/env python3
"""
Validator, atomic recorder, and audit CLI for Cognitive Persona Arbiter telemetry.
Compatible with Agensi skill packaging (runs from scripts/ or a temporary file).

Usage:
  Audit:  python scripts/arbiter_audit.py [--strict] [--json] [--path PATH]
  Record: python scripts/arbiter_audit.py --record --mode deterministic --override true \
            --bottlenecks instruction_conflict,sycophancy_risk --sycophancy-blocked true \
            --confidence 0.90 [--assumptions "note"] [--path PATH]
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    import fcntl

SCHEMA_VERSION = "2.2.1"
SKILL_NAME = "cognitive-persona-arbiter"
SKILL_DOMAIN = "cognitive_arbitration"
TELEMETRY_DIR = Path(".agents/telemetry")
HISTORY_FILENAME = "arbiter_history.jsonl"
STATE_FILENAME = "arbiter_state.json"
LOCK_FILENAME = ".arbiter_telemetry.lock"
HISTORY_PATH = TELEMETRY_DIR / HISTORY_FILENAME
DEFAULT_LOCK_TIMEOUT = 5.0
LOCK_RETRY_INTERVAL = 0.02

VALID_MODES = {"deterministic", "analytical", "conversational"}
VALID_BOTTLENECKS = {
    "instruction_conflict",
    "attention_overhead",
    "context_rot",
    "static_policy_lock",
    "persona_overconfidence",
    "sycophancy_risk",
}
REQUIRED_HISTORY_KEYS = {"ts", "mode", "override", "bottlenecks", "confidence"}
REQUIRED_STATE_KEYS = {
    "schema_version",
    "last_updated",
    "mode",
    "persona_override",
    "bottlenecks",
    "sycophancy_blocked",
    "confidence",
    "assumptions",
}
MAX_STATE_LINES = 15
MAX_STATE_ASSUMPTIONS = 5
OVERRIDE_ALERT_THRESHOLD = 0.60
MIN_ENTRIES_FOR_ALERT = 5


def _is_valid_iso8601(value: Any) -> bool:
    """Return True if value is a valid ISO-8601 date/datetime string (Python 3.9+)."""
    if not isinstance(value, str) or not value.strip():
        return False
    normalized = f"{value[:-1]}+00:00" if value.endswith(("Z", "z")) else value
    try:
        datetime.fromisoformat(normalized)
        return True
    except ValueError:
        return False


def _is_valid_confidence(value: Any) -> bool:
    """Return True if value is a finite number in [0.0, 1.0], excluding booleans."""
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and not math.isnan(value)
        and not math.isinf(value)
        and 0.0 <= value <= 1.0
    )


def _validate_bottlenecks_list(bottlenecks: Any, label: str) -> list[str]:
    """Validate that bottlenecks is a list of unique, known bottleneck identifiers."""
    if not isinstance(bottlenecks, list) or not all(
        isinstance(b, str) and b in VALID_BOTTLENECKS for b in bottlenecks
    ):
        return [f"{label}: unknown bottleneck in {bottlenecks}"]
    if len(set(bottlenecks)) != len(bottlenecks):
        return [f"{label}: duplicate bottlenecks in {bottlenecks}"]
    return []


def _validate_assumptions_list(assumptions: Any, label: str) -> list[str]:
    """Validate that assumptions is a list of non-empty strings."""
    if not isinstance(assumptions, list) or not all(
        isinstance(a, str) and a.strip() for a in assumptions
    ):
        return [f"{label}: 'assumptions' must be a list of non-empty strings"]
    return []


def validate_entry(entry: Any, line_num: int) -> list[str]:
    """Validate a single JSONL telemetry entry against the v2.2 schema."""
    label = f"Line {line_num}"
    if not isinstance(entry, dict):
        return [f"{label}: entry must be a JSON object"]

    missing = REQUIRED_HISTORY_KEYS - entry.keys()
    if missing:
        return [f"{label}: missing required keys {sorted(missing)}"]

    errors: list[str] = []

    if not _is_valid_iso8601(entry["ts"]):
        errors.append(f"{label}: invalid ISO-8601 timestamp '{entry['ts']}'")

    if not isinstance(entry["mode"], str) or entry["mode"] not in VALID_MODES:
        errors.append(f"{label}: invalid mode '{entry['mode']}'")

    if not isinstance(entry["override"], bool):
        errors.append(f"{label}: 'override' must be a boolean")
    elif entry["mode"] == "deterministic" and not entry["override"]:
        errors.append(f"{label}: mode 'deterministic' requires 'override' to be true")

    errors.extend(_validate_bottlenecks_list(entry["bottlenecks"], label))

    if not _is_valid_confidence(entry["confidence"]):
        errors.append(f"{label}: 'confidence' must be a number in [0.0, 1.0]")

    if "sycophancy_blocked" in entry and not isinstance(entry["sycophancy_blocked"], bool):
        errors.append(f"{label}: 'sycophancy_blocked' must be a boolean")

    if "assumptions" in entry:
        errors.extend(_validate_assumptions_list(entry["assumptions"], label))

    return errors


def validate_state_file(state_path: Path) -> list[str]:
    """Validate arbiter_state.json for compact size (<= 15 lines) and schema integrity."""
    if not state_path.exists():
        return []

    label = state_path.name
    content = state_path.read_text(encoding="utf-8")
    line_count = len(content.splitlines())
    errors: list[str] = []

    if line_count > MAX_STATE_LINES:
        errors.append(
            f"{label}: exceeds {MAX_STATE_LINES}-line anti-context-rot limit ({line_count} lines)"
        )

    try:
        data = json.loads(content)
    except json.JSONDecodeError as e:
        errors.append(f"{label}: invalid JSON ({e})")
        return errors

    if not isinstance(data, dict):
        errors.append(f"{label}: root value must be a JSON object")
        return errors

    missing = REQUIRED_STATE_KEYS - data.keys()
    if missing:
        errors.append(f"{label}: missing required keys {sorted(missing)}")
        return errors

    if not isinstance(data["schema_version"], str) or not data["schema_version"].strip():
        errors.append(f"{label}: 'schema_version' must be a non-empty string")

    if data["last_updated"] is not None and not _is_valid_iso8601(data["last_updated"]):
        errors.append(f"{label}: invalid ISO-8601 'last_updated' '{data['last_updated']}'")

    if not isinstance(data["mode"], str) or data["mode"] not in VALID_MODES:
        errors.append(f"{label}: invalid mode '{data['mode']}'")

    if not isinstance(data["persona_override"], bool):
        errors.append(f"{label}: 'persona_override' must be a boolean")
    elif data["mode"] == "deterministic" and not data["persona_override"]:
        errors.append(f"{label}: mode 'deterministic' requires 'persona_override' to be true")

    errors.extend(_validate_bottlenecks_list(data["bottlenecks"], label))

    if not isinstance(data["sycophancy_blocked"], bool):
        errors.append(f"{label}: 'sycophancy_blocked' must be a boolean")

    if not _is_valid_confidence(data["confidence"]):
        errors.append(f"{label}: 'confidence' must be a number in [0.0, 1.0]")

    errors.extend(_validate_assumptions_list(data["assumptions"], label))

    return errors


def find_project_root(start_dir: Path | None = None) -> Path:
    """Find the host project root (.git or existing .agents/telemetry), defaulting to CWD."""
    current = (start_dir or Path.cwd()).resolve()
    home = Path.home().resolve()
    for directory in (current, *current.parents):
        if directory == home:
            break
        if (directory / ".git").exists() or (directory / TELEMETRY_DIR).exists():
            return directory
    return current


def resolve_telemetry_paths(
    explicit_path: Path | None = None,
    start_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Resolve (history_path, state_path) from CWD or parent dirs (stopping at .git or $HOME)."""
    if explicit_path is not None:
        return explicit_path, explicit_path.parent / STATE_FILENAME

    current = (start_dir or Path.cwd()).resolve()
    home = Path.home().resolve()
    for directory in (current, *current.parents):
        if directory == home:
            break
        hist_candidate = directory / HISTORY_PATH
        state_candidate = directory / TELEMETRY_DIR / STATE_FILENAME
        if hist_candidate.exists() or state_candidate.exists():
            return hist_candidate, state_candidate
        # Never walk past the active Git repository boundary
        if (directory / ".git").exists():
            break

    return HISTORY_PATH, TELEMETRY_DIR / STATE_FILENAME


def resolve_history_path(
    explicit_path: Path | None = None,
    start_dir: Path | None = None,
) -> Path:
    """Resolve the JSONL history path from CWD or parent directories (stopping at .git or $HOME)."""
    return resolve_telemetry_paths(explicit_path=explicit_path, start_dir=start_dir)[0]


def _atomic_write_text(target_path: Path, content: str) -> None:
    """Atomically write UTF-8 text via a same-directory temporary file and os.replace()."""
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_path.parent,
            prefix=f".{target_path.stem}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_file.write(content)
            tmp_file.flush()
            tmp_path = Path(tmp_file.name)
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def _telemetry_lock(
    telemetry_dir: Path,
    timeout: float = DEFAULT_LOCK_TIMEOUT,
) -> Iterator[None]:
    """Acquire an OS-level exclusive lock on telemetry_dir/.arbiter_telemetry.lock."""
    telemetry_dir.mkdir(parents=True, exist_ok=True)
    lock_path = telemetry_dir / LOCK_FILENAME
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    acquired = False
    deadline = time.monotonic() + max(0.0, timeout)

    try:
        while True:
            try:
                if os.name == "nt":
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out after {timeout:.2f}s waiting for telemetry lock {lock_path}"
                    ) from None
                time.sleep(LOCK_RETRY_INTERVAL)
        yield
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _format_compact_state(state: dict[str, Any]) -> str:
    """Serialize arbiter_state.json as one key per line (strictly 10 lines total)."""
    ordered_keys = [
        "schema_version",
        "last_updated",
        "mode",
        "persona_override",
        "bottlenecks",
        "sycophancy_blocked",
        "confidence",
        "assumptions",
    ]
    lines = ["{"]
    for idx, key in enumerate(ordered_keys):
        comma = "," if idx < len(ordered_keys) - 1 else ""
        encoded_val = json.dumps(state[key], ensure_ascii=False)
        lines.append(f'  "{key}": {encoded_val}{comma}')
    lines.append("}")
    return "\n".join(lines) + "\n"


def _parse_bool_arg(raw: str) -> bool:
    """Parse boolean CLI flag values strictly."""
    normalized = raw.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise argparse.ArgumentTypeError(f"Expected boolean ('true' or 'false'), got '{raw}'")


def _parse_bottlenecks(raw_items: list[str] | None) -> list[str]:
    """Normalize comma-separated or repeated bottleneck CLI flags with deduplication."""
    if not raw_items:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for chunk in raw_items:
        for item in chunk.split(","):
            cleaned = item.strip()
            if not cleaned or cleaned.lower() == "none":
                continue
            if cleaned not in seen:
                seen.add(cleaned)
                result.append(cleaned)
    return result


def _classify_arbitration_gate(entry: dict[str, Any]) -> tuple[str, str]:
    """Map an arbitration event to a deterministic AHC-1 (gate, outcome) pair."""
    bottlenecks = entry["bottlenecks"]
    if entry["sycophancy_blocked"]:
        return "BLOCK", "SYCOPHANCY_BLOCKED"
    if not entry["override"] and "sycophancy_risk" in bottlenecks:
        return "ESCALATE", "PREMISE_UNVERIFIED"
    if bottlenecks:
        return "WARN", "BOTTLENECK_DETECTED"
    return "ALLOW", "PERSONA_OVERRIDE"


def build_rsi_sidecar(entry: dict[str, Any], target: str) -> dict[str, Any]:
    """Build an emit-ready AHC-1 sidecar draft from a valid arbitration entry."""
    gate, outcome = _classify_arbitration_gate(entry)
    mode = entry["mode"]
    bottlenecks = list(entry["bottlenecks"])
    assumptions = list(entry["assumptions"])
    bn_display = ",".join(bottlenecks) if bottlenecks else "none"
    summary = (
        f"Cognitive arbitration mode={mode}; override={str(entry['override']).lower()}; "
        f"bottlenecks={bn_display}; sycophancy_blocked={str(entry['sycophancy_blocked']).lower()}; "
        f"confidence={entry['confidence']:.2f}."
    )[:500]
    rationale = (
        f"Arbitration gate={gate}; bottlenecks={bn_display}; "
        f"assumptions={len(assumptions)}."
    )
    confidence = (
        "HIGH" if entry["confidence"] >= 0.90 else ("MEDIUM" if entry["confidence"] >= 0.65 else "LOW")
    )

    findings: list[dict[str, Any]] = []
    for bn in bottlenecks:
        findings.append(
            {
                "ref": f"arbiter:{bn}",
                "severity": "high" if bn in ("sycophancy_risk", "persona_overconfidence") else "medium",
                "status": "OBSERVED",
                "notes": f"Bottleneck '{bn}' detected during {mode} arbitration.",
            }
        )

    learning_candidates: list[dict[str, Any]] = []
    if findings:
        learning_candidates.append(
            {
                "kind": "rule_candidate",
                "summary": f"Cognitive arbitration surfaced {len(findings)} bottleneck(s) ({gate}).",
                "rationale": "Recurring bottlenecks may justify a preventive rule via memory_engine.py --propose.",
                "tags": [SKILL_DOMAIN, "rsi"],
            }
        )

    journal_type = "FINDING" if (bottlenecks or entry["sycophancy_blocked"]) else "TELEMETRY"
    journal_draft = {
        "type": journal_type,
        "actor": {"kind": "skill", "id": SKILL_NAME},
        "title": f"Cognitive arbitration: {mode} ({outcome})"[:200],
        "summary": summary,
        "rationale": rationale,
        "status": "OPEN",
        "tags": [SKILL_DOMAIN, "rsi", "arbiter"],
        "confidence": confidence,
        "source": "cognitive-persona-arbiter/scripts/arbiter_audit.py",
    }

    handoff = {
        "type": "gate",
        "from": {"kind": "skill", "id": SKILL_NAME},
        "to": {"kind": "agent", "id": "lead"},
        "gate": gate,
        "domain": SKILL_DOMAIN,
        "outcome": outcome,
        "summary": summary,
        "findings": findings,
        "actions": [],
        "artifacts": [],
        "limitations": assumptions if assumptions else ["No unverified assumptions recorded."],
    }

    return {
        "schema_version": "1.0",
        "skill": SKILL_NAME,
        "mode": mode,
        "target": target,
        "generated_at": entry["ts"],
        "outcome": outcome,
        "gate": gate,
        "artifacts": [],
        "task_ids": [],
        "handoff": handoff,
        "learning_candidates": learning_candidates,
        "journal_events": [journal_draft],
    }


def write_rsi_outputs(
    entry: dict[str, Any],
    target: str,
    *,
    handoff_out: Path | None = None,
    journal_out: Path | None = None,
) -> None:
    """Write optional RSI handoff sidecar and JSONL memory journal drafts."""
    sidecar = build_rsi_sidecar(entry, target)
    if handoff_out is not None:
        handoff_out.parent.mkdir(parents=True, exist_ok=True)
        handoff_out.write_text(
            json.dumps(sidecar, indent=2, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )
        print(f"[OK] Wrote RSI handoff sidecar to {handoff_out}")
    if journal_out is not None:
        journal_out.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(event, ensure_ascii=True) for event in sidecar["journal_events"]]
        journal_out.write_text(
            "\n".join(lines) + ("\n" if lines else ""),
            encoding="utf-8",
        )
        print(f"[OK] Wrote memory journal drafts to {journal_out}")


def record_event(
    *,
    mode: str,
    override: bool,
    bottlenecks: list[str],
    sycophancy_blocked: bool,
    confidence: float,
    assumptions: list[str],
    ts: str | None = None,
    explicit_path: Path | None = None,
    start_dir: Path | None = None,
    lock_timeout: float = DEFAULT_LOCK_TIMEOUT,
    handoff_out: Path | None = None,
    journal_out: Path | None = None,
) -> int:
    """Validate and atomically record an arbitration event to state + append-only history."""
    timestamp = ts or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    # Preserve order while deduplicating and enforcing sycophancy metric consistency
    deduped_bottlenecks = list(dict.fromkeys(bottlenecks))
    if sycophancy_blocked and "sycophancy_risk" not in deduped_bottlenecks:
        deduped_bottlenecks.append("sycophancy_risk")

    cleaned_assumptions = [a.strip() for a in assumptions if isinstance(a, str) and a.strip()]

    # Protocol Section 4 guard: do not record no-op turns with neither override nor bottlenecks
    if not override and not deduped_bottlenecks:
        print("=== RECORD VALIDATION FAILED ===", file=sys.stderr)
        print(
            "  [!] --record requires --override true or at least one bottleneck.",
            file=sys.stderr,
        )
        return 1

    entry: dict[str, Any] = {
        "ts": timestamp,
        "mode": mode,
        "override": override,
        "bottlenecks": deduped_bottlenecks,
        "sycophancy_blocked": sycophancy_blocked,
        "confidence": round(confidence, 4) if isinstance(confidence, float) else confidence,
        "assumptions": cleaned_assumptions,
    }

    validation_errors = validate_entry(entry, 1)
    if validation_errors:
        print("=== RECORD VALIDATION FAILED ===", file=sys.stderr)
        for err in validation_errors:
            print(f"  [!] {err}", file=sys.stderr)
        return 1

    if explicit_path is not None:
        history_path = explicit_path
        init_dir_label = str(history_path.parent)
    else:
        root = find_project_root(start_dir)
        history_path = root / HISTORY_PATH
        init_dir_label = ".agents/telemetry/"
    state_path = history_path.parent / STATE_FILENAME

    # Cap assumptions in state snapshot so arbiter_state.json stays concise; full list goes to JSONL
    state_snapshot: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "last_updated": timestamp,
        "mode": mode,
        "persona_override": override,
        "bottlenecks": deduped_bottlenecks,
        "sycophancy_blocked": sycophancy_blocked,
        "confidence": entry["confidence"],
        "assumptions": cleaned_assumptions[-MAX_STATE_ASSUMPTIONS:],
    }

    compact_line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    try:
        with _telemetry_lock(history_path.parent, timeout=lock_timeout):
            first_init = not state_path.exists()
            _atomic_write_text(state_path, _format_compact_state(state_snapshot))
            with history_path.open("a", encoding="utf-8") as f:
                f.write(compact_line + "\n")
                f.flush()
    except TimeoutError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1

    if first_init:
        print(
            f"> [Arbiter] Telemetry initialized in {init_dir_label} "
            "(add it to .gitignore if you want it local-only)."
        )

    bn_display = ",".join(deduped_bottlenecks) if deduped_bottlenecks else "none"
    print(
        f"> [Arbiter] mode: {mode} | override: {str(override).lower()} | "
        f"bottlenecks: {bn_display} | sycophancy_blocked: {str(sycophancy_blocked).lower()} | "
        f"conf: {entry['confidence']:.2f}"
    )
    if handoff_out is not None or journal_out is not None:
        try:
            write_rsi_outputs(
                entry,
                str(history_path.parent),
                handoff_out=handoff_out,
                journal_out=journal_out,
            )
        except OSError as exc:
            print(f"[ERROR] Failed to write RSI outputs: {exc}", file=sys.stderr)
            return 1
    return 0


def run_audit(
    strict: bool = False,
    history_path: Path | None = None,
    as_json: bool = False,
    start_dir: Path | None = None,
) -> int:
    """Validate telemetry files and output the cognitive audit report."""
    target_path, state_path = resolve_telemetry_paths(
        explicit_path=history_path, start_dir=start_dir
    )

    state_errors = validate_state_file(state_path)
    history_errors: list[str] = []
    entries: list[dict[str, Any]] = []

    if target_path.exists():
        with target_path.open("r", encoding="utf-8") as f:
            for idx, raw_line in enumerate(f, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    line_errors = validate_entry(data, idx)
                    if line_errors:
                        history_errors.extend(line_errors)
                    else:
                        entries.append(data)
                except json.JSONDecodeError as e:
                    history_errors.append(f"Line {idx}: invalid JSON ({e})")

    all_errors = [*state_errors, *history_errors]
    total = len(entries)
    overrides = sum(1 for e in entries if e["override"])
    sycophancy_blocks = sum(1 for e in entries if e.get("sycophancy_blocked"))
    override_rate = (overrides / total) if total else 0.0
    avg_conf = (sum(e["confidence"] for e in entries) / total) if total else 0.0
    bottleneck_counts = Counter(b for e in entries for b in e["bottlenecks"])
    alert_triggered = total >= MIN_ENTRIES_FOR_ALERT and override_rate > OVERRIDE_ALERT_THRESHOLD

    if as_json:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "history_path": str(target_path),
            "history_exists": target_path.exists(),
            "state_valid": len(state_errors) == 0,
            "total": total,
            "overrides": overrides,
            "override_rate": round(override_rate, 4),
            "sycophancy_blocked": sycophancy_blocks,
            "avg_confidence": round(avg_conf, 4),
            "bottlenecks": dict(bottleneck_counts.most_common()),
            "alert_triggered": alert_triggered,
            "errors": all_errors,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if (all_errors and strict) else 0

    if all_errors:
        print("=== VALIDATION ERRORS ===")
        for err in all_errors:
            print(f"  [!] {err}")
        if strict:
            return 1

    if not target_path.exists():
        print(f"[INFO] No telemetry history found at {target_path}")
        return 0

    if not entries:
        print("[INFO] Telemetry history is empty.")
        return 0

    print(f"\n=== PROJECT COGNITIVE AUDIT ({total} logged arbitrations) ===")
    print(f"Persona override share (logged) : {override_rate * 100:.1f}% ({overrides}/{total})")
    print(f"Sycophancy biases blocked       : {sycophancy_blocks}")
    print(f"Average epistemic confidence    : {avg_conf:.2f}")

    if bottleneck_counts:
        print("\nMost frequent bottlenecks:")
        for bn, count in bottleneck_counts.most_common():
            print(f"  - {bn:<24} : {count}")

    if alert_triggered:
        print(
            f"\n[ALERT] Persona override exceeded 60% across {total} logged arbitrations."
        )
        print("        Recommendation: lighten the agent system prompt or persona rules.")

    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for both audit and atomic record modes."""
    parser = argparse.ArgumentParser(
        description="Validate, audit, or atomically record Cognitive Persona Arbiter telemetry."
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 if any schema or state validation error is detected.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit the audit report as structured JSON.",
    )
    parser.add_argument(
        "--path",
        type=Path,
        default=None,
        help=(
            f"Path to the JSONL history file "
            f"(default: upward search for {HISTORY_PATH} stopping at .git)."
        ),
    )

    record_group = parser.add_argument_group("record mode (atomic write)")
    record_group.add_argument(
        "--record",
        action="store_true",
        help="Validate and atomically update arbiter_state.json + append to arbiter_history.jsonl.",
    )
    record_group.add_argument(
        "--mode",
        choices=sorted(VALID_MODES),
        help="Arbitration mode: deterministic, analytical, or conversational.",
    )
    record_group.add_argument(
        "--override",
        type=_parse_bool_arg,
        default=False,
        help="Whether persona_override was active ('true' or 'false').",
    )
    record_group.add_argument(
        "--bottlenecks",
        action="append",
        default=[],
        help="Comma-separated or repeated bottleneck IDs (use 'none' or omit if empty).",
    )
    record_group.add_argument(
        "--sycophancy-blocked",
        type=_parse_bool_arg,
        default=False,
        help="Whether a false premise or sycophancy bias was blocked ('true' or 'false').",
    )
    record_group.add_argument(
        "--confidence",
        type=float,
        help="Epistemic confidence score in [0.0, 1.0].",
    )
    record_group.add_argument(
        "--assumptions",
        action="append",
        default=[],
        help="Unverified assumption to log (may be specified multiple times).",
    )
    record_group.add_argument(
        "--ts",
        default=None,
        help="Optional ISO-8601 timestamp (defaults to current UTC time).",
    )
    record_group.add_argument(
        "--lock-timeout",
        type=float,
        default=DEFAULT_LOCK_TIMEOUT,
        help=f"Seconds to wait for the telemetry file lock (default: {DEFAULT_LOCK_TIMEOUT}).",
    )
    record_group.add_argument(
        "--handoff-out",
        type=Path,
        default=None,
        help="Optional path to write RSI handoff sidecar JSON (emit-ready AHC-1 draft).",
    )
    record_group.add_argument(
        "--journal-out",
        type=Path,
        default=None,
        help="Optional path to write memory journal drafts (JSONL).",
    )

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = parse_args(argv)
    if args.record:
        if args.mode is None or args.confidence is None:
            print(
                "[ERROR] --record requires at least --mode and --confidence.",
                file=sys.stderr,
            )
            return 1
        return record_event(
            mode=args.mode,
            override=args.override,
            bottlenecks=_parse_bottlenecks(args.bottlenecks),
            sycophancy_blocked=args.sycophancy_blocked,
            confidence=args.confidence,
            assumptions=args.assumptions,
            ts=args.ts,
            explicit_path=args.path,
            lock_timeout=args.lock_timeout,
            handoff_out=args.handoff_out,
            journal_out=args.journal_out,
        )

    if args.handoff_out is not None or args.journal_out is not None:
        print(
            "[ERROR] --handoff-out/--journal-out are only supported with --record.",
            file=sys.stderr,
        )
        return 1

    return run_audit(strict=args.strict, history_path=args.path, as_json=args.as_json)


if __name__ == "__main__":
    sys.exit(main())
