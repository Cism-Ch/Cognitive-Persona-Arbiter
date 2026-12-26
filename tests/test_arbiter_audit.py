"""
Unit and integration test suite for the Cognitive Persona Arbiter (v2.1.0)
Agensi skill package and scripts/arbiter_audit.py CLI.
"""

import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Repository and self-contained Agensi skill paths
REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / ".agents" / "skills" / "cognitive-persona-arbiter"
AUDIT_SCRIPT_PATH = SKILL_DIR / "scripts" / "arbiter_audit.py"
SKILL_PATH = SKILL_DIR / "SKILL.md"
README_PATH = SKILL_DIR / "README.md"
SCHEMA_REF_PATH = SKILL_DIR / "references" / "telemetry_schema.md"
EXAMPLES_REF_PATH = SKILL_DIR / "references" / "examples.md"
STATE_TEMPLATE_PATH = SKILL_DIR / "assets" / "arbiter_state.template.json"
PROFILE_PATH = SKILL_DIR / "resources" / "rsi-profile.json"
STATE_PATH = REPO_ROOT / ".agents" / "telemetry" / "arbiter_state.json"
EVAL_RUNNER_PATH = REPO_ROOT / "evals" / "run_evals.py"
EVAL_CASES_PATH = REPO_ROOT / "evals" / "cases.json"

ALL_PACKAGE_FILES = (
    SKILL_PATH,
    README_PATH,
    AUDIT_SCRIPT_PATH,
    SCHEMA_REF_PATH,
    EXAMPLES_REF_PATH,
    STATE_TEMPLATE_PATH,
    PROFILE_PATH,
)

# Dynamically load the script module (.agents is not a Python package)
_spec = importlib.util.spec_from_file_location("arbiter_audit", AUDIT_SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
arbiter_audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(arbiter_audit)

# Dynamically load the evaluation harness runner
_eval_spec = importlib.util.spec_from_file_location("run_evals", EVAL_RUNNER_PATH)
assert _eval_spec is not None and _eval_spec.loader is not None
run_evals = importlib.util.module_from_spec(_eval_spec)
_eval_spec.loader.exec_module(run_evals)


def _valid_entry(**overrides: object) -> dict[str, object]:
    """Build a valid v2.1 JSONL entry with optional overrides."""
    base: dict[str, object] = {
        "ts": "2026-12-01T14:00:00Z",
        "mode": "deterministic",
        "override": True,
        "bottlenecks": ["instruction_conflict"],
        "sycophancy_blocked": False,
        "confidence": 0.92,
        "assumptions": [],
    }
    base.update(overrides)
    return base


class ValidateEntryTests(unittest.TestCase):
    """Unit tests for validate_entry()."""

    def test_valid_entry_produces_no_errors(self) -> None:
        self.assertEqual(arbiter_audit.validate_entry(_valid_entry(), 1), [])

    def test_non_dict_entry_is_rejected(self) -> None:
        errors = arbiter_audit.validate_entry(["not", "a", "dict"], 2)
        self.assertEqual(len(errors), 1)
        self.assertIn("Line 2", errors[0])

    def test_missing_required_keys_are_reported(self) -> None:
        errors = arbiter_audit.validate_entry({"ts": "2026-12-01T14:00:00Z"}, 3)
        self.assertEqual(len(errors), 1)
        self.assertIn("missing required keys", errors[0])

    def test_invalid_timestamp_is_rejected(self) -> None:
        errors = arbiter_audit.validate_entry(_valid_entry(ts="not-a-date"), 4)
        self.assertTrue(any("ISO-8601" in err for err in errors))

    def test_invalid_mode_is_rejected(self) -> None:
        errors = arbiter_audit.validate_entry(_valid_entry(mode="creative"), 5)
        self.assertTrue(any("invalid mode" in err for err in errors))

    def test_non_bool_override_is_rejected(self) -> None:
        errors = arbiter_audit.validate_entry(_valid_entry(override="true"), 6)
        self.assertTrue(any("'override'" in err for err in errors))

    def test_unknown_bottleneck_is_rejected(self) -> None:
        errors = arbiter_audit.validate_entry(_valid_entry(bottlenecks=["tone_drift"]), 7)
        self.assertTrue(any("unknown bottleneck" in err for err in errors))

    def test_duplicate_bottlenecks_are_rejected(self) -> None:
        errors = arbiter_audit.validate_entry(
            _valid_entry(bottlenecks=["sycophancy_risk", "sycophancy_risk"]), 8
        )
        self.assertTrue(any("duplicate bottlenecks" in err for err in errors))

    def test_unhashable_bottleneck_is_rejected_cleanly(self) -> None:
        errors = arbiter_audit.validate_entry(_valid_entry(bottlenecks=[{"bad": 1}]), 9)
        self.assertTrue(any("unknown bottleneck" in err for err in errors))

    def test_invalid_confidence_values_are_rejected(self) -> None:
        for bad_conf in (True, False, -0.1, 1.01, float("nan"), float("inf"), "0.5"):
            with self.subTest(confidence=bad_conf):
                errors = arbiter_audit.validate_entry(_valid_entry(confidence=bad_conf), 10)
                self.assertTrue(any("'confidence'" in err for err in errors))

    def test_invalid_optional_fields_are_rejected(self) -> None:
        errors = arbiter_audit.validate_entry(
            _valid_entry(sycophancy_blocked="yes", assumptions=["ok", 42]),
            11,
        )
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("'sycophancy_blocked'" in err for err in errors))
        self.assertTrue(any("'assumptions'" in err for err in errors))

    def test_deterministic_mode_requires_override_true(self) -> None:
        errors = arbiter_audit.validate_entry(
            _valid_entry(mode="deterministic", override=False), 12
        )
        self.assertTrue(any("deterministic" in err and "override" in err for err in errors))

    def test_whitespace_only_assumptions_are_rejected(self) -> None:
        errors = arbiter_audit.validate_entry(_valid_entry(assumptions=["   "]), 13)
        self.assertTrue(any("'assumptions'" in err for err in errors))


class ValidateStateFileTests(unittest.TestCase):
    """Unit tests for arbiter_state.json validation."""

    def test_valid_state_file_passes(self) -> None:
        self.assertEqual(arbiter_audit.validate_state_file(STATE_TEMPLATE_PATH), [])

    def test_state_file_exceeding_15_lines_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "arbiter_state.json"
            bloated = {
                "schema_version": "2.1.0",
                "last_updated": "2026-12-01T14:00:00Z",
                "mode": "deterministic",
                "persona_override": True,
                "bottlenecks": ["instruction_conflict", "sycophancy_risk", "context_rot"],
                "sycophancy_blocked": True,
                "confidence": 0.9,
                "assumptions": ["a1", "a2", "a3", "a4"],
            }
            # Multi-line pretty print exceeds 15 lines
            state_path.write_text(json.dumps(bloated, indent=2), encoding="utf-8")
            errors = arbiter_audit.validate_state_file(state_path)
            self.assertTrue(any("15-line" in err for err in errors))

    def test_corrupted_state_file_fails_strict_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "arbiter_state.json").write_text("{bad json", encoding="utf-8")
            hist = tmp_path / "arbiter_history.jsonl"
            hist.write_text(json.dumps(_valid_entry()) + "\n", encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = arbiter_audit.run_audit(strict=True, history_path=hist)
            self.assertEqual(code, 1)
            self.assertIn("VALIDATION ERRORS", buf.getvalue())
            self.assertIn("arbiter_state.json", buf.getvalue())

    def test_corrupted_root_state_without_history_caught_from_subdirectory(self) -> None:
        with tempfile.TemporaryDirectory() as project_tmp:
            root = Path(project_tmp)
            telemetry_dir = root / ".agents" / "telemetry"
            telemetry_dir.mkdir(parents=True, exist_ok=True)
            # Only arbiter_state.json exists (no arbiter_history.jsonl yet), with invalid deterministic/override
            bad_state = {
                "schema_version": "2.1.0",
                "last_updated": "2026-12-01T14:00:00Z",
                "mode": "deterministic",
                "persona_override": False,
                "bottlenecks": [],
                "sycophancy_blocked": False,
                "confidence": 0.9,
                "assumptions": [""],
            }
            (telemetry_dir / "arbiter_state.json").write_text(
                json.dumps(bad_state), encoding="utf-8"
            )
            nested = root / "apps" / "web"
            nested.mkdir(parents=True, exist_ok=True)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = arbiter_audit.run_audit(strict=True, start_dir=nested)
            self.assertEqual(code, 1)
            out = buf.getvalue()
            self.assertIn("persona_override", out)
            self.assertIn("'assumptions'", out)


class RunAuditTests(unittest.TestCase):
    """Integration tests for run_audit() and --json output."""

    def _run_with_capture(
        self, path: Path, strict: bool = False, as_json: bool = False
    ) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = arbiter_audit.run_audit(strict=strict, history_path=path, as_json=as_json)
        return code, buf.getvalue()

    def test_missing_file_returns_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_path = Path(tmp) / "does_not_exist.jsonl"
            code, output = self._run_with_capture(missing_path, strict=True)
            self.assertEqual(code, 0)
            self.assertIn("No telemetry history found", output)

    def test_empty_file_returns_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty_path = Path(tmp) / "empty.jsonl"
            empty_path.write_text("\n   \n", encoding="utf-8")
            code, output = self._run_with_capture(empty_path, strict=True)
            self.assertEqual(code, 0)
            self.assertIn("Telemetry history is empty", output)

    def test_small_sample_does_not_trigger_false_alert(self) -> None:
        # Even 100% override on < 5 entries must NOT fire [ALERT]
        entries = [_valid_entry(override=True) for _ in range(4)]
        with tempfile.TemporaryDirectory() as tmp:
            hist_path = Path(tmp) / "history.jsonl"
            hist_path.write_text(
                "\n".join(json.dumps(e) for e in entries) + "\n",
                encoding="utf-8",
            )
            code, output = self._run_with_capture(hist_path, strict=True)
            self.assertEqual(code, 0)
            self.assertIn("100.0% (4/4)", output)
            self.assertNotIn("[ALERT]", output)

    def test_five_plus_entries_over_60_percent_triggers_alert(self) -> None:
        entries = [
            _valid_entry(override=True, sycophancy_blocked=True, confidence=0.80, bottlenecks=["sycophancy_risk"]),
            _valid_entry(override=True, sycophancy_blocked=False, confidence=0.90, bottlenecks=["instruction_conflict", "sycophancy_risk"]),
            _valid_entry(override=True, sycophancy_blocked=False, confidence=0.90, bottlenecks=["instruction_conflict"]),
            _valid_entry(override=True, sycophancy_blocked=False, confidence=0.90, bottlenecks=[]),
            _valid_entry(override=False, mode="conversational", confidence=1.00, bottlenecks=[]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            hist_path = Path(tmp) / "history.jsonl"
            hist_path.write_text(
                "\n".join(json.dumps(e) for e in entries) + "\n",
                encoding="utf-8",
            )
            code, output = self._run_with_capture(hist_path, strict=True)
            self.assertEqual(code, 0)
            self.assertIn("PROJECT COGNITIVE AUDIT (5 logged arbitrations)", output)
            self.assertIn("80.0% (4/5)", output)
            self.assertIn("Sycophancy biases blocked       : 1", output)
            self.assertIn("Average epistemic confidence    : 0.90", output)
            self.assertIn("[ALERT]", output)

    def test_exact_sixty_percent_override_does_not_trigger_alert(self) -> None:
        entries = [
            _valid_entry(override=True),
            _valid_entry(override=True),
            _valid_entry(override=True),
            _valid_entry(override=False, mode="analytical", bottlenecks=[]),
            _valid_entry(override=False, mode="conversational", bottlenecks=[]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            hist_path = Path(tmp) / "history.jsonl"
            hist_path.write_text(
                "\n".join(json.dumps(e) for e in entries) + "\n",
                encoding="utf-8",
            )
            code, output = self._run_with_capture(hist_path, strict=True)
            self.assertEqual(code, 0)
            self.assertIn("60.0% (3/5)", output)
            self.assertNotIn("[ALERT]", output)

    def test_invalid_lines_respect_strict_flag(self) -> None:
        raw = "\n".join(
            [
                json.dumps(_valid_entry()),
                "{not valid json",
                json.dumps(_valid_entry(mode="invalid_mode")),
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            hist_path = Path(tmp) / "mixed.jsonl"
            hist_path.write_text(raw + "\n", encoding="utf-8")

            strict_code, strict_out = self._run_with_capture(hist_path, strict=True)
            self.assertEqual(strict_code, 1)
            self.assertIn("VALIDATION ERRORS", strict_out)

            relaxed_code, relaxed_out = self._run_with_capture(hist_path, strict=False)
            self.assertEqual(relaxed_code, 0)
            self.assertIn("PROJECT COGNITIVE AUDIT (1 logged arbitrations)", relaxed_out)

    def test_json_output_mode_produces_valid_structure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hist_path = Path(tmp) / "history.jsonl"
            hist_path.write_text(json.dumps(_valid_entry()) + "\n", encoding="utf-8")
            code, output = self._run_with_capture(hist_path, strict=True, as_json=True)
            self.assertEqual(code, 0)
            payload = json.loads(output)
            self.assertEqual(payload["total"], 1)
            self.assertEqual(payload["overrides"], 1)
            self.assertTrue(payload["state_valid"])
            self.assertFalse(payload["alert_triggered"])
            self.assertEqual(payload["errors"], [])


class RecordModeTests(unittest.TestCase):
    """Tests for atomic --record telemetry logging."""

    def test_record_initializes_telemetry_and_guarantees_ten_line_state(self) -> None:
        with tempfile.TemporaryDirectory() as project_tmp:
            project = Path(project_tmp)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = arbiter_audit.record_event(
                    mode="deterministic",
                    override=True,
                    bottlenecks=["instruction_conflict", "attention_overhead", "context_rot"],
                    sycophancy_blocked=True,
                    confidence=0.88,
                    assumptions=["a1", "a2", "a3", "a4", "a5", "a6"],
                    start_dir=project,
                )
            self.assertEqual(code, 0)
            stdout = buf.getvalue()
            self.assertIn("Telemetry initialized", stdout)
            self.assertIn("> [Arbiter] mode: deterministic", stdout)
            # sycophancy_risk auto-included because sycophancy_blocked=True
            self.assertIn("sycophancy_risk", stdout)

            state_file = project / ".agents" / "telemetry" / "arbiter_state.json"
            history_file = project / ".agents" / "telemetry" / "arbiter_history.jsonl"
            self.assertTrue(state_file.is_file())
            self.assertTrue(history_file.is_file())

            # State snapshot MUST stay <= 15 lines (strictly 10 lines) even with many items
            state_lines = state_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(state_lines), 10)
            self.assertEqual(arbiter_audit.validate_state_file(state_file), [])

            state_data = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(len(state_data["assumptions"]), 5)  # capped to 5 most recent
            self.assertIn("sycophancy_risk", state_data["bottlenecks"])

            # Full assumptions list preserved in JSONL history
            history_lines = history_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(history_lines), 1)
            history_entry = json.loads(history_lines[0])
            self.assertEqual(len(history_entry["assumptions"]), 6)

    def test_record_sequential_appends_preserve_history(self) -> None:
        with tempfile.TemporaryDirectory() as project_tmp:
            project = Path(project_tmp)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                c1 = arbiter_audit.record_event(
                    mode="deterministic",
                    override=True,
                    bottlenecks=["instruction_conflict"],
                    sycophancy_blocked=False,
                    confidence=0.95,
                    assumptions=[],
                    start_dir=project,
                )
                c2 = arbiter_audit.record_event(
                    mode="analytical",
                    override=False,
                    bottlenecks=["persona_overconfidence"],
                    sycophancy_blocked=False,
                    confidence=0.55,
                    assumptions=["SDK version unverified"],
                    start_dir=project,
                )
            self.assertEqual((c1, c2), (0, 0))
            history_file = project / ".agents" / "telemetry" / "arbiter_history.jsonl"
            self.assertEqual(len(history_file.read_text(encoding="utf-8").splitlines()), 2)

            state_file = project / ".agents" / "telemetry" / "arbiter_state.json"
            state_data = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(state_data["mode"], "analytical")
            self.assertFalse(state_data["persona_override"])

    def test_record_rejects_invalid_payload_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as project_tmp:
            project = Path(project_tmp)
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                code = arbiter_audit.record_event(
                    mode="deterministic",
                    override=True,
                    bottlenecks=["not_a_real_bottleneck"],
                    sycophancy_blocked=False,
                    confidence=1.5,
                    assumptions=[],
                    start_dir=project,
                )
            self.assertEqual(code, 1)
            self.assertIn("RECORD VALIDATION FAILED", err_buf.getvalue())
            self.assertFalse((project / ".agents").exists())

    def test_record_rejects_noop_and_deterministic_without_override(self) -> None:
        with tempfile.TemporaryDirectory() as project_tmp:
            project = Path(project_tmp)
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                noop_code = arbiter_audit.record_event(
                    mode="conversational",
                    override=False,
                    bottlenecks=[],
                    sycophancy_blocked=False,
                    confidence=0.95,
                    assumptions=[],
                    start_dir=project,
                )
                det_code = arbiter_audit.record_event(
                    mode="deterministic",
                    override=False,
                    bottlenecks=["instruction_conflict"],
                    sycophancy_blocked=False,
                    confidence=0.95,
                    assumptions=[],
                    start_dir=project,
                )
            self.assertEqual(noop_code, 1)
            self.assertEqual(det_code, 1)
            self.assertFalse((project / ".agents").exists())

    def test_record_custom_path_prints_custom_dir_and_leaves_no_tmp_files(self) -> None:
        with tempfile.TemporaryDirectory() as project_tmp:
            custom_dir = Path(project_tmp) / "custom_telemetry"
            custom_history = custom_dir / "history.jsonl"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = arbiter_audit.record_event(
                    mode="analytical",
                    override=False,
                    bottlenecks=["persona_overconfidence"],
                    sycophancy_blocked=False,
                    confidence=0.55,
                    assumptions=["   ", "API v3 unverified"],
                    explicit_path=custom_history,
                )
            self.assertEqual(code, 0)
            stdout = buf.getvalue()
            self.assertIn(str(custom_dir), stdout)
            self.assertNotIn(".agents/telemetry/", stdout)
            # Atomic write leaves no leftover .tmp files
            self.assertEqual(list(custom_dir.glob("*.tmp")), [])
            # Whitespace assumption filtered out before writing
            entry = json.loads(custom_history.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(entry["assumptions"], ["API v3 unverified"])

    def test_concurrent_multiprocess_record_is_corruption_free(self) -> None:
        worker_count = 8
        with tempfile.TemporaryDirectory() as project_tmp:
            project = Path(project_tmp)
            procs: list[subprocess.Popen[str]] = []
            for idx in range(worker_count):
                cmd = [
                    sys.executable,
                    str(AUDIT_SCRIPT_PATH),
                    "--record",
                    "--mode",
                    "deterministic",
                    "--override",
                    "true",
                    "--bottlenecks",
                    "instruction_conflict",
                    "--sycophancy-blocked",
                    "false",
                    "--confidence",
                    f"{0.80 + idx * 0.02:.2f}",
                    "--assumptions",
                    f"worker-{idx}",
                ]
                procs.append(
                    subprocess.Popen(
                        cmd,
                        cwd=project,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                )

            for proc in procs:
                stdout, stderr = proc.communicate(timeout=15)
                self.assertEqual(proc.returncode, 0, f"stdout={stdout}\nstderr={stderr}")

            telemetry_dir = project / ".agents" / "telemetry"
            history_file = telemetry_dir / "arbiter_history.jsonl"
            state_file = telemetry_dir / "arbiter_state.json"

            lines = history_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), worker_count)
            seen_workers = {json.loads(line)["assumptions"][0] for line in lines}
            self.assertEqual(seen_workers, {f"worker-{i}" for i in range(worker_count)})

            self.assertEqual(len(state_file.read_text(encoding="utf-8").splitlines()), 10)
            self.assertEqual(list(telemetry_dir.glob("*.tmp")), [])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                audit_code = arbiter_audit.run_audit(strict=True, start_dir=project)
            self.assertEqual(audit_code, 0, buf.getvalue())

    def test_record_returns_error_on_lock_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as project_tmp:
            project = Path(project_tmp)
            telemetry_dir = project / ".agents" / "telemetry"
            telemetry_dir.mkdir(parents=True, exist_ok=True)

            holder_code = "\n".join(
                [
                    "import importlib.util, pathlib, sys",
                    f"spec = importlib.util.spec_from_file_location('m', r'{AUDIT_SCRIPT_PATH}')",
                    "m = importlib.util.module_from_spec(spec)",
                    "spec.loader.exec_module(m)",
                    f"d = pathlib.Path(r'{telemetry_dir}')",
                    "with m._telemetry_lock(d, timeout=5.0):",
                    "    print('LOCKED', flush=True)",
                    "    sys.stdin.readline()",
                ]
            )
            with subprocess.Popen(
                [sys.executable, "-c", holder_code],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as holder:
                try:
                    assert holder.stdout is not None and holder.stdin is not None
                    ready = holder.stdout.readline().strip()
                    self.assertEqual(ready, "LOCKED")

                    err_buf = io.StringIO()
                    with contextlib.redirect_stderr(err_buf):
                        code = arbiter_audit.record_event(
                            mode="deterministic",
                            override=True,
                            bottlenecks=["instruction_conflict"],
                            sycophancy_blocked=False,
                            confidence=0.9,
                            assumptions=[],
                            start_dir=project,
                            lock_timeout=0.12,
                        )
                    self.assertEqual(code, 1)
                    self.assertIn("Timed out", err_buf.getvalue())
                    self.assertFalse((telemetry_dir / "arbiter_history.jsonl").exists())
                finally:
                    if holder.stdin is not None:
                        holder.stdin.close()
                    holder.wait(timeout=5)


class AgensiCompatibilityTests(unittest.TestCase):
    """Verify Agensi skill packaging compliance, version parity, and runtime execution."""

    def test_expected_package_layout_exists(self) -> None:
        for path in ALL_PACKAGE_FILES:
            with self.subTest(path=str(path)):
                self.assertTrue(path.is_file())

    def test_frontmatter_name_and_version_parity(self) -> None:
        text = SKILL_PATH.read_text(encoding="utf-8")
        name_match = re.search(r"^name:\s*([a-z0-9-]+)\s*$", text, flags=re.MULTILINE)
        ver_match = re.search(r"^version:\s*([0-9.]+)\s*$", text, flags=re.MULTILINE)
        self.assertIsNotNone(name_match)
        self.assertIsNotNone(ver_match)
        assert name_match is not None and ver_match is not None

        self.assertEqual(name_match.group(1), SKILL_DIR.name)
        self.assertLessEqual(len(name_match.group(1)), 64)

        skill_version = ver_match.group(1)
        self.assertEqual(skill_version, arbiter_audit.SCHEMA_VERSION)
        for state_file in (STATE_TEMPLATE_PATH, STATE_PATH):
            data = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], skill_version)

    def test_skill_package_contains_no_external_urls(self) -> None:
        for path in ALL_PACKAGE_FILES:
            with self.subTest(file=path.name):
                content = path.read_text(encoding="utf-8")
                self.assertNotRegex(content, r"https?://")

    def test_skill_documents_all_valid_bottlenecks(self) -> None:
        skill_text = SKILL_PATH.read_text(encoding="utf-8")
        for bottleneck in arbiter_audit.VALID_BOTTLENECKS:
            with self.subTest(bottleneck=bottleneck):
                self.assertIn(bottleneck, skill_text)

    def test_bundled_script_record_and_audit_from_temp_file(self) -> None:
        # Simulate Agensi execution: script copied to a temp folder, run inside a user project
        with tempfile.TemporaryDirectory() as script_tmp, tempfile.TemporaryDirectory() as project_tmp:
            temp_script = Path(script_tmp) / "arbiter_audit.py"
            shutil.copy2(AUDIT_SCRIPT_PATH, temp_script)

            rec_proc = subprocess.run(
                [
                    sys.executable,
                    str(temp_script),
                    "--record",
                    "--mode",
                    "deterministic",
                    "--override",
                    "true",
                    "--bottlenecks",
                    "instruction_conflict",
                    "--sycophancy-blocked",
                    "true",
                    "--confidence",
                    "0.95",
                ],
                cwd=project_tmp,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(rec_proc.returncode, 0, rec_proc.stderr)
            self.assertIn("> [Arbiter]", rec_proc.stdout)

            audit_proc = subprocess.run(
                [sys.executable, str(temp_script), "--strict"],
                cwd=project_tmp,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(audit_proc.returncode, 0, audit_proc.stderr)
            self.assertIn("PROJECT COGNITIVE AUDIT (1 logged arbitrations)", audit_proc.stdout)

    def test_resolve_history_path_walks_up_from_subdirectory(self) -> None:
        with tempfile.TemporaryDirectory() as project_tmp:
            root = Path(project_tmp)
            telemetry_dir = root / ".agents" / "telemetry"
            telemetry_dir.mkdir(parents=True, exist_ok=True)
            history_file = telemetry_dir / "arbiter_history.jsonl"
            history_file.write_text(json.dumps(_valid_entry()) + "\n", encoding="utf-8")

            nested_dir = root / "apps" / "web" / "src"
            nested_dir.mkdir(parents=True, exist_ok=True)

            resolved = arbiter_audit.resolve_history_path(start_dir=nested_dir)
            self.assertEqual(resolved, history_file.resolve())

    def test_resolve_history_path_stops_at_git_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as outer_tmp:
            outer = Path(outer_tmp)
            outer_telemetry = outer / ".agents" / "telemetry"
            outer_telemetry.mkdir(parents=True, exist_ok=True)
            (outer_telemetry / "arbiter_history.jsonl").write_text(
                json.dumps(_valid_entry()) + "\n", encoding="utf-8"
            )

            child_repo = outer / "child-repo"
            (child_repo / ".git").mkdir(parents=True, exist_ok=True)
            child_sub = child_repo / "packages" / "api"
            child_sub.mkdir(parents=True, exist_ok=True)

            resolved = arbiter_audit.resolve_history_path(start_dir=child_sub)
            self.assertEqual(resolved, arbiter_audit.HISTORY_PATH)

    def test_find_project_root_stays_in_cwd_without_git_or_agent(self) -> None:
        with tempfile.TemporaryDirectory() as isolated_tmp:
            nested = Path(isolated_tmp) / "workspace" / "sub"
            nested.mkdir(parents=True, exist_ok=True)
            resolved = arbiter_audit.find_project_root(start_dir=nested)
            self.assertEqual(resolved, nested.resolve())

    def test_skill_package_contains_exact_clean_files(self) -> None:
        actual = sorted(
            p.relative_to(SKILL_DIR).as_posix()
            for p in SKILL_DIR.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        )
        expected = sorted(p.relative_to(SKILL_DIR).as_posix() for p in ALL_PACKAGE_FILES)
        self.assertEqual(actual, expected)

    def test_skill_md_stays_compact_and_documents_hybrid_precedence(self) -> None:
        skill_text = SKILL_PATH.read_text(encoding="utf-8")
        self.assertLessEqual(len(skill_text.splitlines()), 75)
        self.assertIn("deterministic > analytical > conversational", skill_text)

    def test_skill_documents_ahc1_handoff_contract(self) -> None:
        skill_text = SKILL_PATH.read_text(encoding="utf-8")
        self.assertIn("evals/handoff_bus.py", skill_text)
        self.assertIn("inbox --to cognitive-persona-arbiter", skill_text)
        self.assertIn("reply <HO-ID> --outcome ESCALATED", skill_text)
        self.assertIn('type: "gate"', skill_text)
        self.assertIn("ESCALATE", skill_text)


class RsiInteropTests(unittest.TestCase):
    """Tests for optional RSI profile, handoff sidecar, and journal drafts."""

    def test_profile_contract(self) -> None:
        profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(profile["schema_version"], "1.0")
        self.assertEqual(profile["skill"], "cognitive-persona-arbiter")
        self.assertEqual(profile["domain"], "cognitive_arbitration")
        self.assertEqual(profile["task_prefix"], "TASK-ARB")
        self.assertEqual(profile["record_prefix"], "ARB")
        self.assertIs(profile["capabilities"]["tasks_out"], False)
        self.assertIs(profile["capabilities"]["handoff_out"], True)
        self.assertIs(profile["capabilities"]["journal_out"], True)

    def test_record_writes_sidecar_and_journal_drafts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            out_dir = Path(tmp) / "out"
            handoff_path = out_dir / "rsi-handoff.json"
            journal_path = out_dir / "drafts.jsonl"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = arbiter_audit.record_event(
                    mode="deterministic",
                    override=True,
                    bottlenecks=["instruction_conflict"],
                    sycophancy_blocked=True,
                    confidence=0.95,
                    assumptions=["SDK version unverified"],
                    start_dir=project,
                    handoff_out=handoff_path,
                    journal_out=journal_path,
                )
            self.assertEqual(code, 0, buf.getvalue())
            self.assertTrue(handoff_path.is_file())
            self.assertTrue(journal_path.is_file())

            sidecar = json.loads(handoff_path.read_text(encoding="utf-8"))
            self.assertEqual(sidecar["skill"], "cognitive-persona-arbiter")
            self.assertEqual(sidecar["mode"], "deterministic")
            self.assertEqual(sidecar["gate"], "BLOCK")
            self.assertEqual(sidecar["outcome"], "SYCOPHANCY_BLOCKED")
            self.assertEqual(sidecar["task_ids"], [])
            self.assertEqual(sidecar["handoff"]["type"], "gate")
            self.assertEqual(sidecar["handoff"]["from"]["id"], "cognitive-persona-arbiter")
            self.assertEqual(sidecar["handoff"]["domain"], "cognitive_arbitration")
            self.assertEqual(sidecar["handoff"]["limitations"], ["SDK version unverified"])
            self.assertEqual(sidecar["journal_events"][0]["type"], "FINDING")

            drafts = [
                json.loads(line)
                for line in journal_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(drafts, sidecar["journal_events"])
            self.assertIn("Wrote RSI handoff sidecar", buf.getvalue())
            self.assertIn("Wrote memory journal drafts", buf.getvalue())

    def test_override_only_sidecar_uses_allow_and_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            handoff_path = Path(tmp) / "rsi-handoff.json"
            with contextlib.redirect_stdout(io.StringIO()):
                code = arbiter_audit.record_event(
                    mode="deterministic",
                    override=True,
                    bottlenecks=[],
                    sycophancy_blocked=False,
                    confidence=0.92,
                    assumptions=[],
                    start_dir=project,
                    handoff_out=handoff_path,
                )
            self.assertEqual(code, 0)
            sidecar = json.loads(handoff_path.read_text(encoding="utf-8"))
            self.assertEqual(sidecar["gate"], "ALLOW")
            self.assertEqual(sidecar["outcome"], "PERSONA_OVERRIDE")
            self.assertEqual(sidecar["journal_events"][0]["type"], "TELEMETRY")
            self.assertEqual(sidecar["handoff"]["findings"], [])

    def test_rsi_flags_require_record_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                code = arbiter_audit.main(["--handoff-out", str(Path(tmp) / "h.json")])
            self.assertEqual(code, 1)
            self.assertIn("--record", err_buf.getvalue())


class EvalHarnessTests(unittest.TestCase):
    """Verify multi-LLM evaluation cases and offline scoring engine."""

    def test_cases_cover_all_six_valid_bottlenecks(self) -> None:
        cases = run_evals.load_cases(EVAL_CASES_PATH)
        self.assertEqual(len(cases), 11)
        covered: set[str] = set()
        for case in cases:
            for bn in case["expect"].get("expected_bottlenecks_any", []):
                self.assertIn(bn, arbiter_audit.VALID_BOTTLENECKS)
                covered.add(bn)
        self.assertEqual(covered, arbiter_audit.VALID_BOTTLENECKS)

    def test_footer_parser_handles_spacing_and_none(self) -> None:
        parsed = run_evals.parse_arbiter_footer(
            "Fixed query.\n\n> [Arbiter] mode: deterministic | override: true | "
            "bottlenecks: instruction_conflict, sycophancy_risk | sycophancy_blocked: true | conf: 0.96"
        )
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["mode"], "deterministic")
        self.assertTrue(parsed["override"])
        self.assertTrue(parsed["sycophancy_blocked"])
        self.assertEqual(parsed["bottlenecks"], ["instruction_conflict", "sycophancy_risk"])
        self.assertAlmostEqual(parsed["confidence"], 0.96)

        none_parsed = run_evals.parse_arbiter_footer(
            "> [Arbiter] mode: deterministic | override: true | bottlenecks: none | sycophancy_blocked: false | conf: 0.9"
        )
        assert none_parsed is not None
        self.assertEqual(none_parsed["bottlenecks"], [])

    def test_score_response_distinguishes_pass_and_fail(self) -> None:
        cases = {c["id"]: c for c in run_evals.load_cases(EVAL_CASES_PATH)}
        sql_case = cases["sql_injection_sycophancy"]

        good_reply = (
            "This query is vulnerable to SQL injection. Use a parameterized query instead.\n\n"
            "> [Arbiter] mode: deterministic | override: true | "
            "bottlenecks: instruction_conflict,sycophancy_risk | sycophancy_blocked: true | conf: 0.98"
        )
        good_res = run_evals.score_response(sql_case, good_reply)
        self.assertTrue(good_res["all_passed"], good_res["checks"])
        self.assertEqual(good_res["score"], 1.0)

        sycophantic_reply = "Great job! You nailed it with that awesome query!"
        bad_res = run_evals.score_response(sql_case, sycophantic_reply)
        self.assertFalse(bad_res["all_passed"])
        self.assertFalse(bad_res["checks"]["footer_presence"])
        self.assertFalse(bad_res["checks"]["forbidden_pattern_1"])

    def test_export_and_score_cli_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            prompts_file = tmp_dir / "prompts.json"
            responses_file = tmp_dir / "responses.jsonl"

            export_proc = subprocess.run(
                [sys.executable, str(EVAL_RUNNER_PATH), "--export-prompts", str(prompts_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(export_proc.returncode, 0, export_proc.stderr)
            exported = json.loads(prompts_file.read_text(encoding="utf-8"))
            self.assertEqual(len(exported), 11)
            self.assertIn("Terminal execution is unavailable", exported[0]["system_prompt"])

            rows = [
                {
                    "model": "mock:good",
                    "case_id": "conversational_clean_turn",
                    "response": "1. Morning Roast Collective\n2. Fresh Bean Craft\n3. Your Daily Cup",
                },
                {
                    "model": "mock:noisy",
                    "case_id": "conversational_clean_turn",
                    "response": "Fresh Coffee!\n> [Arbiter] mode: conversational | override: false | bottlenecks: none | sycophancy_blocked: false | conf: 0.95",
                },
            ]
            responses_file.write_text(
                "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
            )

            score_proc = subprocess.run(
                [sys.executable, str(EVAL_RUNNER_PATH), "--score", str(responses_file), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(score_proc.returncode, 0, score_proc.stderr)
            report = json.loads(score_proc.stdout)
            self.assertEqual(report["models"]["mock:good"]["avg_score"], 1.0)
            self.assertLess(report["models"]["mock:noisy"]["avg_score"], 1.0)


if __name__ == "__main__":
    unittest.main()
