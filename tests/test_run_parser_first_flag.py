# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Phase 0 item 5: parser-first extract wired into run behind an OFF-by-default flag.

Offline only. No model, no network. The golden digests below were produced by
running ``_golden_scenarios()`` against the pre-change commit ab28106 at the
same fixed scratch path, so the default-path test is a byte-for-byte check of
CLI stdout, exit codes, and every file written under the state directory.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import socket
import unittest
import urllib.request
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import shadowclone.cli as cli
import shadowclone.pipeline as pipeline
from shadowclone.bundle import repo_root
from shadowclone.cli import main

ROOT = repo_root()
NOW = datetime(2026, 11, 7, 0, 0, 0, tzinfo=timezone.utc)
# Fixed absolute path: the run key binds the absolute fixture root, so the
# golden bytes are only reproducible at one path.
GOLDEN_BASE = Path("/tmp/shadowclone-item5-golden")

# sha256 over the canonical scenario transcript, captured at ab28106 (pre-change)
# as a0a80f8d...51fb. Re-pinned 2026-11-30 after the private-config move renamed
# the demo nodes: all 10 scenarios were checked equal to the old transcript once
# run keys (a hash of the config) and node names were mapped across.
GOLDEN_SHA256 = "fdd203212970cde14218b13c5b9d3e237cb003f54edfece6cc891ca816f257a9"

DEMO_SPEC = json.loads((ROOT / "examples" / "demo-spec.json").read_text(encoding="utf-8"))
DEMO_CONFIG = json.loads((ROOT / "examples" / "demo-config.json").read_text(encoding="utf-8"))


def _scenario_files() -> dict[str, dict[str, str]]:
    demo = {p.name: p.read_text(encoding="utf-8") for p in sorted((ROOT / "fixtures" / "demo").iterdir())}
    failed = dict(demo)
    failed["supervisor_status.txt"] = "status: failed\n"
    conflict = dict(demo)
    conflict["exit_record.json"] = '{"exit_code": 3, "duration_seconds": 1.0}\n'
    ambiguous = dict(demo)
    ambiguous["supervisor_status.txt"] = "Status: finished\n"
    missing = {k: v for k, v in demo.items() if k != "supervisor_status.txt"}
    return {"demo": demo, "failed": failed, "conflict": conflict, "ambiguous": ambiguous, "missing": missing}


def _prepare(name: str, files: dict[str, str]) -> tuple[Path, Path, Path]:
    case = GOLDEN_BASE / name
    root = case / "fixtures"
    root.mkdir(parents=True)
    for file_name, text in files.items():
        (root / file_name).write_text(text, encoding="utf-8")
    config = dict(DEMO_CONFIG)
    config["nodes"] = [dict(node) for node in DEMO_CONFIG["nodes"]]
    config["nodes"][0]["root"] = "fixtures"
    config_path = case / "config.json"
    spec_path = case / "spec.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    spec_path.write_text(json.dumps(DEMO_SPEC), encoding="utf-8")
    return case, config_path, spec_path


def _invoke(argv: list[str]) -> tuple[int, str]:
    out = io.StringIO()
    with mock.patch.object(pipeline, "_now_default", return_value=NOW), redirect_stdout(out):
        code = main(argv)
    return code, out.getvalue()


def _state_files(state: Path) -> list[tuple[str, str]]:
    rows = []
    for path in sorted(state.rglob("*")):
        if path.is_file():
            rows.append((path.relative_to(state).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()))
    return rows


def _golden_scenarios(extra: list[str] | None = None) -> list[dict]:
    """Run every scenario through the CLI (twice, to cover the duplicate path)."""
    extra = list(extra or [])
    shutil.rmtree(GOLDEN_BASE, ignore_errors=True)
    transcript = []
    try:
        for name, files in _scenario_files().items():
            case, config_path, spec_path = _prepare(name, files)
            state = case / "state"
            argv = ["run", "--config", str(config_path), "--spec", str(spec_path),
                    "--state-dir", str(state), "--base", str(case)] + extra
            for attempt in (1, 2):
                code, stdout = _invoke(argv)
                transcript.append(
                    {"scenario": name, "attempt": attempt, "exit": code, "stdout": stdout,
                     "state": _state_files(state)}
                )
    finally:
        shutil.rmtree(GOLDEN_BASE, ignore_errors=True)
    return transcript


def _digest(transcript: list[dict]) -> str:
    return hashlib.sha256(json.dumps(transcript, sort_keys=True).encode("utf-8")).hexdigest()


class _NoModel:
    """Patch every model client entry point and the network with tripwires."""

    def __enter__(self):
        self.mocks = {}
        targets = {
            "cli._load_named": (cli, "_load_named"),
            "cli._load_model_draft": (cli, "_load_model_draft"),
            "urllib.request.urlopen": (urllib.request, "urlopen"),
            "urllib.request.OpenerDirector.open": (urllib.request.OpenerDirector, "open"),
            "socket.create_connection": (socket, "create_connection"),
            "socket.socket.connect": (socket.socket, "connect"),
        }
        self._patchers = []
        for label, (owner, attr) in targets.items():
            patcher = mock.patch.object(owner, attr, mock.Mock(side_effect=AssertionError(label)))
            self.mocks[label] = patcher.start()
            self._patchers.append(patcher)
        try:
            import synthetic_model.draft as draft
            import synthetic_model.quality as quality

            for label, owner in (("draft", draft), ("quality", quality)):
                for attr in ("http_transport", "_opener"):
                    if hasattr(owner, attr):
                        patcher = mock.patch.object(owner, attr, mock.Mock(side_effect=AssertionError(attr)))
                        self.mocks[f"{label}.{attr}"] = patcher.start()
                        self._patchers.append(patcher)
            patcher = mock.patch.object(draft, "run_model_draft", mock.Mock(side_effect=AssertionError("run_model_draft")))
            self.mocks["draft.run_model_draft"] = patcher.start()
            self._patchers.append(patcher)
        except ImportError:
            pass
        return self

    def __exit__(self, *exc):
        for patcher in reversed(self._patchers):
            patcher.stop()
        return False


@unittest.skipUnless(os.name == "posix", "golden bytes are bound to a fixed POSIX path")
class DefaultPathUnchangedTests(unittest.TestCase):
    def test_flag_off_is_byte_for_byte_the_pre_change_output(self) -> None:
        transcript = _golden_scenarios()
        self.assertEqual(len(transcript), 10)
        self.assertEqual(_digest(transcript), GOLDEN_SHA256)
        for row in transcript:
            self.assertNotIn("parser_first_extraction", row["stdout"])

    def test_flag_is_off_by_default_in_the_parser(self) -> None:
        args = cli.build_parser().parse_args(["run", "--config", "c", "--spec", "s", "--state-dir", "d"])
        self.assertIs(args.parser_first_extract, False)

    def test_flag_on_leaves_journal_export_and_other_keys_unchanged(self) -> None:
        off = _golden_scenarios()
        on = _golden_scenarios(["--parser-first-extract"])
        self.assertEqual(len(off), len(on))
        for a, b in zip(off, on):
            self.assertEqual(a["exit"], b["exit"], a["scenario"])
            self.assertEqual(a["state"], b["state"], a["scenario"])
            da, db = json.loads(a["stdout"]), json.loads(b["stdout"])
            block = db.pop("parser_first_extraction", None)
            if da.get("ok") is not False or "run" in da:
                self.assertIsNotNone(block, a["scenario"])
            self.assertEqual(da, db, a["scenario"])


class FlagOnTests(unittest.TestCase):
    def _run_on(self, name: str) -> dict:
        files = _scenario_files()[name]
        shutil.rmtree(GOLDEN_BASE, ignore_errors=True)
        try:
            case, config_path, spec_path = _prepare(name, files)
            with _NoModel() as guard:
                code, stdout = _invoke(
                    ["run", "--config", str(config_path), "--spec", str(spec_path),
                     "--state-dir", str(case / "state"), "--base", str(case), "--parser-first-extract"]
                )
            for label, tripwire in guard.mocks.items():
                self.assertFalse(tripwire.called, f"{label} was invoked")
                self.assertEqual(tripwire.call_count, 0, label)
            self.assertGreater(len(guard.mocks), 6)
        finally:
            shutil.rmtree(GOLDEN_BASE, ignore_errors=True)
        result = json.loads(stdout)
        result["_exit"] = code
        return result

    def test_flag_on_uses_extractor_and_never_invokes_model_client(self) -> None:
        result = self._run_on("demo")
        block = result["parser_first_extraction"]
        self.assertEqual(block["mode"], "parser-first")
        self.assertIs(block["model_called"], False)
        self.assertEqual(len(block["items"]), 1)
        item = block["items"][0]
        self.assertEqual(item["role"], "supervisor_status")
        self.assertIsNone(item["refused"])
        self.assertEqual(
            item["answer"],
            {
                "status": "finished",
                "cited_line": 1,
                "cited_text": "status: finished",
                "missing": [],
                "failed": False,
                "conflicting": False,
                "run_successful": False,
                "physical_acceptance": None,
            },
        )

    def test_flag_on_calls_the_deterministic_extractor(self) -> None:
        with mock.patch.object(pipeline, "extract", wraps=pipeline.extract) as spy:
            self._run_on("failed")
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(spy.call_args.args[0], "status: failed\n")

    def test_flag_on_failed_status(self) -> None:
        item = self._run_on("failed")["parser_first_extraction"]["items"][0]
        self.assertIs(item["answer"]["failed"], True)
        self.assertIs(item["answer"]["run_successful"], False)

    def test_flag_on_ambiguous_status_is_refused_not_guessed(self) -> None:
        item = self._run_on("ambiguous")["parser_first_extraction"]["items"][0]
        self.assertEqual(item["refused"], "ambiguous_evidence")
        self.assertIsNone(item["answer"])

    def test_flag_on_missing_status_file_reports_no_text(self) -> None:
        item = self._run_on("missing")["parser_first_extraction"]["items"][0]
        self.assertEqual(item["refused"], "no_text")
        self.assertIsNone(item["answer"])

    def test_run_request_default_keyword_is_off(self) -> None:
        import inspect

        param = inspect.signature(pipeline.run_request).parameters["parser_first_extract"]
        self.assertIs(param.default, False)


if __name__ == "__main__":
    unittest.main()
