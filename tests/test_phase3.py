"""Phase 3: schema audit against real (synthetic-fixture) output, lean return packets, escalation bridge, bot.v2.

Offline: fixture demo only, no network, no model.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from shadowclone import cli
from shadowclone.contract import ContractError
from shadowclone.packet import bot_v2_from_v1, bridge_fields, build_packet, disagreement_row
from shadowclone.pipeline import run_request

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "schemas"


def schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def validate(value, sch: dict, root: dict | None = None, where: str = "$") -> list[str]:
    """Small validator for the keywords these schemas use (type, const, enum, pattern, required,
    additionalProperties, properties, items, minimum, minLength, maxLength, maxItems, $ref)."""
    root = root or sch
    if "$ref" in sch:
        node = root
        for part in sch["$ref"].lstrip("#/").split("/"):
            node = node[part]
        return validate(value, node, root, where)
    out: list[str] = []
    types = sch.get("type")
    if types is not None:
        names = types if isinstance(types, list) else [types]
        ok = {
            "string": isinstance(value, str), "integer": type(value) is int, "number": type(value) in (int, float),
            "boolean": isinstance(value, bool), "null": value is None, "array": isinstance(value, list),
            "object": isinstance(value, dict),
        }
        if not any(ok[n] for n in names):
            return [f"{where}: type {type(value).__name__} not in {names}"]
    if "const" in sch and value != sch["const"]:
        out.append(f"{where}: not const")
    if "enum" in sch and value not in sch["enum"]:
        out.append(f"{where}: not in enum")
    if isinstance(value, str):
        if "pattern" in sch and not re.search(sch["pattern"], value):
            out.append(f"{where}: pattern")
        if len(value) < sch.get("minLength", 0) or len(value) > sch.get("maxLength", 10**9):
            out.append(f"{where}: length")
    if type(value) is int and "minimum" in sch and value < sch["minimum"]:
        out.append(f"{where}: minimum")
    if isinstance(value, list):
        if len(value) > sch.get("maxItems", 10**9):
            out.append(f"{where}: maxItems")
        if "items" in sch:
            for i, item in enumerate(value):
                out += validate(item, sch["items"], root, f"{where}[{i}]")
    if isinstance(value, dict):
        for key in sch.get("required", []):
            if key not in value:
                out.append(f"{where}: missing {key}")
        props = sch.get("properties", {})
        extra = sch.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                out += validate(item, props[key], root, f"{where}.{key}")
            elif extra is False:
                out.append(f"{where}: unexpected {key}")
            elif isinstance(extra, dict):
                out += validate(item, extra, root, f"{where}.{key}")
    return out


def demo_run(state: Path) -> dict:
    config, spec = cli._prepare(ROOT / "examples" / "demo-config.json", ROOT / "examples" / "demo-spec.json", ROOT)
    return run_request(config, spec, state, now=datetime(2026, 11, 7, tzinfo=timezone.utc))


class SchemaAuditTests(unittest.TestCase):
    """Every schema is well-formed, and real output validates against it."""

    def test_every_schema_is_consistent(self):
        for path in sorted(SCHEMAS.glob("*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(doc.get("schema_version"), "shadowclone." + path.stem, path.name)
            self.assertEqual(doc.get("type"), "object", path.name)
            self.assertIs(doc.get("additionalProperties"), False, path.name)
            props = doc.get("properties", {})
            if props:
                missing = [k for k in doc["required"] if k not in props]
                self.assertEqual(missing, [], f"{path.name}: required keys without a property: {missing}")
            if doc["schema_version"].endswith(".v2") or doc["schema_version"].endswith("return_packet.v1"):
                for key in props:  # new schemas are snake_case (naming.v1)
                    self.assertRegex(key, r"^[a-z][a-z0-9_]*$", f"{path.name}: {key}")

    def test_demo_output_validates(self):
        with tempfile.TemporaryDirectory() as d:
            result = demo_run(Path(d))
            checks = [("result.v1.json", result), ("bot.v1.json", result["bot"]), ("run.v1.json", result["run"]),
                      ("escalation.v1.json", result["escalation"]), ("evidence.v1.json", result["evidence"]),
                      ("draft_note.v1.json", result["draft_note"])]
            checks += [("event.v1.json", e) for e in result["events"]]
            checks += [("approval.v1.json", a) for a in result["approvals"]]
            checks += [("tool.v1.json", t) for t in result["tools"]]
            run_dir = Path(d) / result["export"]["directory"]
            checks.append(("manifest.v1.json", json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))))
            checks.append(("return_packet.v1.json", build_packet(run_dir)))
            checks.append(("bot.v2.json", bot_v2_from_v1(result["bot"], "1.0")))
            checks.append(("config.v1.json", json.loads((ROOT / "examples" / "demo-config.json").read_text(encoding="utf-8"))))
            checks.append(("spec.v1.json", json.loads((ROOT / "examples" / "demo-spec.json").read_text(encoding="utf-8"))))
            checks.append(("policy.v1.json", {"schema_version": "shadowclone.policy.v1", "rules": [{"toolId": "read_artifact", "status": "deny"}]}))
            for name, value in checks:
                self.assertEqual(validate(value, schema(name)), [], name)

    def test_policy_schema_matches_the_loader(self):
        from shadowclone.surface import load_policy
        bad = {"schema_version": "shadowclone.policy.v1", "rules": [{"toolId": "x", "status": "allow", "extra": 1}]}
        self.assertTrue(validate(bad, schema("policy.v1.json")))
        with self.assertRaises(ContractError):
            load_policy(bad)


class PipelineGuardTests(unittest.TestCase):
    """Plan item 3.4: FORBIDDEN_KEYS, VAULT_COMPONENTS and disabled-by-default live/write tools stay enforced."""

    def _spec(self):
        return json.loads((ROOT / "examples" / "demo-spec.json").read_text(encoding="utf-8"))

    def test_forbidden_keys_are_refused_anywhere_in_a_spec(self):
        from shadowclone.contract import FORBIDDEN_KEYS, validate_spec
        for key in sorted(FORBIDDEN_KEYS):
            spec = self._spec()
            spec["artifacts"][0][key] = True
            with self.assertRaises(ContractError, msg=key):
                validate_spec(spec)

    def test_vault_components_are_refused(self):
        from shadowclone.read import VAULT_COMPONENTS, path_parts
        for name in sorted(VAULT_COMPONENTS):
            for path in (f"{name}/x.md", f"a/{name.upper()}/x.md"):
                self.assertIsNotNone(path_parts(path)[0], path)

    def test_live_and_write_tools_are_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            result = demo_run(Path(d))
        enabled = {t["toolId"] for t in result["tools"] if t["enabled"]}
        self.assertEqual(enabled, {"read_artifact", "journal_append"})
        self.assertTrue(all(not t["enabled"] for t in result["tools"] if t["effect"] == "external"))


class LeanPacketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.result = demo_run(Path(self.tmp.name))
        self.run_dir = Path(self.tmp.name) / self.result["export"]["directory"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_packet_keeps_fields_apart_and_points_at_the_export(self):
        packet = build_packet(self.run_dir)
        self.assertEqual(packet["run_id"], self.result["run"]["runId"])
        self.assertEqual(packet["spec_sha256"], self.result["spec_sha256"])
        self.assertEqual(packet["export"]["manifest_sha256"], self.result["export"]["manifest_sha256"])
        self.assertEqual(set(packet["facts"]), {"supervisor_status", "end_line", "exit_code", "duration", "postprocessor_criteria"})
        self.assertEqual(packet["facts"]["exit_code"]["value"], self.result["evidence"]["fields"]["evidenced_exit"]["value"])
        self.assertTrue(all(v is None for v in packet["decisions"].values()))
        self.assertNotIn("run_successful", json.dumps(packet))
        self.assertLess(len(json.dumps(packet)), len(json.dumps(self.result)))

    def test_tampered_or_symlinked_export_is_refused(self):
        evidence = self.run_dir / "evidence.json"
        original = evidence.read_bytes()
        evidence.write_bytes(original.replace(b'"draft_only": true', b'"draft_only": false'))
        with self.assertRaises(ContractError):
            build_packet(self.run_dir)
        evidence.write_bytes(original)
        manifest = self.run_dir / "manifest.json"
        m = json.loads(manifest.read_text(encoding="utf-8"))
        m["sha256"]["evidence.json"] = hashlib.sha256(b"x").hexdigest()
        manifest.write_text(json.dumps(m), encoding="utf-8")
        with self.assertRaises(ContractError):  # manifest.json no longer matches manifest.sha256
            build_packet(self.run_dir)
        link = Path(self.tmp.name) / "link"
        link.symlink_to(self.run_dir)
        with self.assertRaises(ContractError):
            build_packet(link)

    def test_manifest_cannot_point_outside_the_run_folder(self):
        manifest = self.run_dir / "manifest.json"
        m = json.loads(manifest.read_text(encoding="utf-8"))
        m["sha256"]["../../journal.jsonl"] = "0" * 64
        data = (json.dumps(m) + "\n").encode()
        manifest.write_bytes(data)
        (self.run_dir / "manifest.sha256").write_text(hashlib.sha256(data).hexdigest() + "\n")
        with self.assertRaises(ContractError):
            build_packet(self.run_dir)

    def _resign(self, m):
        data = (json.dumps(m) + "\n").encode()
        (self.run_dir / "manifest.json").write_bytes(data)
        (self.run_dir / "manifest.sha256").write_text(hashlib.sha256(data).hexdigest() + "\n")
        return hashlib.sha256(data).hexdigest()

    def test_integrity_is_anchored_only_with_an_outside_digest(self):
        anchor = self.result["export"]["manifest_sha256"]
        self.assertEqual(build_packet(self.run_dir)["export"]["integrity"], "self_consistent")
        self.assertEqual(build_packet(self.run_dir, anchor)["export"]["integrity"], "anchored")
        # A rewrite of the whole folder (files, manifest.json, manifest.sha256) stays self-consistent but fails the anchor.
        evidence = self.run_dir / "evidence.json"
        evidence.write_bytes(evidence.read_bytes().replace(b"finished", b"forged"))
        m = json.loads((self.run_dir / "manifest.json").read_text(encoding="utf-8"))
        m["sha256"]["evidence.json"] = hashlib.sha256(evidence.read_bytes()).hexdigest()
        self._resign(m)
        self.assertEqual(build_packet(self.run_dir)["export"]["integrity"], "self_consistent")
        with self.assertRaises(ContractError):
            build_packet(self.run_dir, anchor)
        with self.assertRaises(ContractError):
            build_packet(self.run_dir, "not-hex")

    def test_malformed_manifests_are_refused_not_crashing(self):
        m0 = json.loads((self.run_dir / "manifest.json").read_text(encoding="utf-8"))
        for mutate in (lambda m: m["sha256"].__setitem__("a\x00b", "0" * 64),
                       lambda m: m["files"].__setitem__("evidence", ["x"]),
                       lambda m: m["files"].__setitem__("evidence", {"a": 1})):
            m = json.loads(json.dumps(m0))
            mutate(m)
            self._resign(m)
            with self.assertRaises(ContractError):
                build_packet(self.run_dir)
        evidence = self.run_dir / "evidence.json"
        evidence.write_bytes(b"[" * 100000 + b"]" * 100000)
        m = json.loads(json.dumps(m0))
        m["sha256"]["evidence.json"] = hashlib.sha256(evidence.read_bytes()).hexdigest()
        self._resign(m)
        with self.assertRaises(ContractError):
            build_packet(self.run_dir)

    def test_cli_packet(self):
        r = subprocess.run([sys.executable, "-m", "shadowclone", "packet", "--run-dir", str(self.run_dir)],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(json.loads(r.stdout)["schema_version"], "shadowclone.return_packet.v1")
        r = subprocess.run([sys.executable, "-m", "shadowclone", "packet", "--run-dir", str(Path(self.tmp.name) / "nope")],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 2)


class EscalationBridgeMappingTests(unittest.TestCase):
    def test_absent_means_null_and_malformed_is_dropped(self):
        self.assertEqual(bridge_fields({"botId": "evidence-assistant"}), {"task_class": None, "soul_version": None, "flag_id": None})
        self.assertEqual(bridge_fields({"task_class": "Status Report", "soul_version": "v1", "flag_id": "f-1"}),
                         {"task_class": None, "soul_version": None, "flag_id": None})

    def test_one_to_one_row_and_soul_version_check(self):
        esc = {"escalationId": "esc-1", "botId": "evidence-assistant", "task_class": "status-report", "soul_version": "1.2", "flag_id": "F-3"}
        row = disagreement_row(esc, "1.2")
        self.assertEqual(row, {"bot": "evidence-assistant", "task_class": "status-report", "source": "live", "escalation_id": "esc-1",
                               "soul_version": "1.2", "soul_version_matches_log": True, "follow_up": "F-3"})
        self.assertIs(disagreement_row(esc, "1.3")["soul_version_matches_log"], False)
        self.assertIsNone(disagreement_row({"botId": "x"}, "1.2")["soul_version_matches_log"])

    def test_write_back_path_and_destination_stay_null(self):
        sch = schema("escalation.v1.json")
        self.assertEqual(sch["properties"]["writeBackPath"], {"type": "null"})
        self.assertEqual(sch["properties"]["destination"], {"type": "null"})
        self.assertTrue(validate({"escalationId": "e", "botId": "a", "goal": "g", "attempts": [], "failure": None, "needed": [],
                                  "status": "stored", "writeBackPath": "notes/x.md", "destination": None}, sch))


class BotV2Tests(unittest.TestCase):
    def test_conversion(self):
        v1 = {"botId": "evidence-assistant", "name": "Evidence assistant", "role": "evidence", "instructionsPath": None, "instructionsHash": None}
        v2 = bot_v2_from_v1(v1)
        self.assertEqual(v2["bot_id"], "evidence-assistant")
        self.assertIsNone(v2["soul_version"])
        self.assertEqual(validate(v2, schema("bot.v2.json")), [])
        for bad in ({**v1, "botId": "Evidence Assistant"}, {**v1, "botId": None}):
            with self.assertRaises(ContractError):
                bot_v2_from_v1(bad)
        with self.assertRaises(ContractError):
            bot_v2_from_v1(v1, "v1")


if __name__ == "__main__":
    unittest.main()
