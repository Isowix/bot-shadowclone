# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""Phase 1 shared contracts: pins, bot_id slug, manifest.sha256 vector, redaction,
single-writer ownership, Tier 1 skill frontmatter, escalation bridge fields, and
the private terms file staying out of git, bundles and exports.

Never prints a private term: assertions report counts only.
"""

import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from shadowclone import bundle, manifest_sha256, read
from shadowclone.contract import BOT_ID

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("contracts_check", ROOT / "tools" / "contracts_check.py")
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)

VECTORS = ROOT / "contracts" / "test-vectors"
# The evidence profile must keep exactly the pre-Phase-1 read.py patterns, in order.
EVIDENCE_IDS = ["sk-test", "github-pat", "slack-token", "aws-access-key", "jwt", "password-assign",
                "passwd-assign", "secret-assign", "token-assign", "json-password", "json-client-secret",
                "api-key-assign", "auth-bearer", "auth-basic"]


def _git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=False)


class PinsTests(unittest.TestCase):
    def test_shared_files_match_pins(self):
        self.assertEqual(cc.check_pins(ROOT), [])

    def test_validator_alias_is_the_shared_copy(self):
        pins = (ROOT / "contracts" / "SHARED.sha256").read_text(encoding="utf-8")
        entries, problems = manifest_sha256.parse(pins, "SHARED.sha256")
        self.assertEqual(problems, [])
        digest = dict((r, d) for d, r in entries)["tools/manifest_sha256.py"]
        self.assertEqual(manifest_sha256.file_sha256(ROOT / "shadowclone" / "manifest_sha256.py"), digest)
        self.assertFalse((ROOT / "tools" / "manifest_sha256.py").exists())

    def test_contracts_check_cli_clean(self):
        self.assertEqual(cc.main([]), 0)


class BotIdTests(unittest.TestCase):
    def test_vector(self):
        vec = json.loads((VECTORS / "bot_id.v1.json").read_text(encoding="utf-8"))
        for v in vec["valid"]:
            self.assertTrue(cc.is_bot_id(v), v)
        for v in vec["invalid"]:
            self.assertFalse(cc.is_bot_id(v), v)
        for display, expected in vec["slugify"]:
            self.assertEqual(cc.slugify(display), expected, display)

    def test_bot_id_and_schemas_use_the_one_slug(self):
        self.assertTrue(cc.is_bot_id(BOT_ID))
        pattern = json.loads((ROOT / "contracts" / "naming.v1.json").read_text())["bot_id"]["pattern"]
        for name in ("bot", "event", "run", "approval", "escalation"):
            schema = json.loads((ROOT / "schemas" / f"{name}.v1.json").read_text(encoding="utf-8"))
            self.assertEqual(schema["properties"]["botId"]["pattern"], pattern, name)
        self.assertEqual(json.loads((ROOT / "schemas" / "bot.v1.json").read_text())["properties"]["botId"]["const"], BOT_ID)


class ManifestVectorTests(unittest.TestCase):
    def setUp(self):
        self.cases = json.loads((VECTORS / "manifest_sha256.v1.json").read_text(encoding="utf-8"))["cases"]

    def _files(self, base, files):
        for rel, text in files.items():
            p = base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")

    def test_validator_matches_vector(self):
        for case in self.cases:
            entries, problems = manifest_sha256.parse(case["text"], case["manifest_name"])
            self.assertEqual([list(e) for e in entries], case["entries"], case["name"])
            self.assertEqual([list(p) for p in problems], case["problems"], case["name"])
            with tempfile.TemporaryDirectory() as d:
                self._files(Path(d), case["files"])
                got = manifest_sha256.verify(entries, Path(d))
            self.assertEqual([list(p) for p in got], case["verify"], case["name"])

    def test_bundle_check_reports_the_same_problems(self):
        """bundle-check runs the same validator on bundle/*.sha256: same codes, same lines."""
        for case in self.cases:
            with tempfile.TemporaryDirectory() as d:
                base = Path(d)
                (base / "bundle").mkdir()
                (base / "bundle" / "manifest.sha256").write_bytes(case["text"].encode("utf-8"))
                got = bundle.check_sidecars(base)
            want = [f"bundle/manifest.sha256 line {n}: {code}" for n, code in case["problems"]]
            self.assertEqual(got, want, case["name"])

    def test_real_sidecars_are_canonical_and_members_match(self):
        self.assertEqual(bundle.check_sidecars(ROOT), [])
        for sidecar in sorted((ROOT / "bundle").glob("*.sha256")):
            entries, _ = manifest_sha256.parse(sidecar.read_text(encoding="utf-8"), sidecar.name)
            tars = [r for _, r in entries if r.endswith(".tar")]
            self.assertEqual(len(tars), 1, sidecar.name)
            with tarfile.open(ROOT / tars[0]) as tf:
                for digest, rel in entries:
                    if rel == tars[0]:
                        continue
                    data = tf.extractfile(rel).read()
                    self.assertEqual(manifest_sha256.file_sha256.__name__, "file_sha256")
                    import hashlib
                    self.assertEqual(hashlib.sha256(data).hexdigest(), digest, f"{sidecar.name} {rel}")

    def test_bundle_check_cli_flags_a_bad_sidecar(self):
        from shadowclone import cli
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "bundle").mkdir()
            (base / "bundle" / "FILES.txt").write_text("a.txt\n", encoding="utf-8")
            (base / "a.txt").write_text("x\n", encoding="utf-8")
            (base / "bundle" / "x.sha256").write_text("A" * 64 + "  a.txt\n", encoding="utf-8")
            from unittest import mock
            with mock.patch.object(cli, "repo_root", return_value=base), \
                    mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()) as err:
                code = cli.main(["bundle-check"])
            self.assertEqual(code, 1)
            self.assertIn("uppercase-hex", err.getvalue())


class RedactionTests(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads((ROOT / "contracts" / "redaction.v1.json").read_text(encoding="utf-8"))

    def test_evidence_profile_is_unchanged(self):
        ids = [i["id"] for i in self.doc["secret_patterns"] if "evidence" in i["profiles"]]
        self.assertEqual(ids, EVIDENCE_IDS)
        self.assertEqual([p.pattern for p in read._SECRET_PATTERNS],
                         [i["pattern"] for i in self.doc["secret_patterns"] if "evidence" in i["profiles"]])
        self.assertFalse(read.POINTER_EXEMPTION)

    def test_vector(self):
        vec = json.loads((VECTORS / "redaction.v1.json").read_text(encoding="utf-8"))
        notes = cc.secret_patterns("notes")
        pointer, defaults = cc.pointer_exemption()
        self.assertEqual(defaults, {"evidence": False, "notes": True})
        for line in vec["lines"]:
            self.assertEqual(bool(read.redact_text(line["text"])[1]), line["evidence"], line["text"])
            flagged = any(p.search(line["text"]) for p in notes) and not pointer.search(line["text"])
            self.assertEqual(flagged, line["notes"], line["text"])
        spec = importlib.util.spec_from_file_location("leak_check", ROOT / "tools" / "leak_check.py")
        lc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lc)
        lc.ALLOW = lc.allow_lines()
        pat = lc.compile_patterns([])
        for item in vec["leak"]:
            hits = []
            lc.scan_text("x", "".join(item["parts"]).encode(), pat, hits)
            self.assertEqual(bool(hits), item["hit"], item["parts"][0])

    def test_no_duplicate_regex_left_in_code(self):
        src = (ROOT / "shadowclone" / "read.py").read_text(encoding="utf-8")
        for item in self.doc["secret_patterns"]:
            self.assertNotIn(item["pattern"], src, item["id"])
        leak = (ROOT / "tools" / "leak_check.py").read_text(encoding="utf-8")
        for p in self.doc["leak_patterns"]:
            self.assertNotIn(p, leak)

    def test_read_fails_closed_without_contract(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                read._load_secret_patterns(Path(d) / "missing.json")
            bad = Path(d) / "bad.json"
            bad.write_text(json.dumps({"contract": "redaction.v1", "secret_patterns": []}), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                read._load_secret_patterns(bad)


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.doc = cc.load_contract("write-ownership.v1.json")

    def test_contract_has_one_writer_per_path(self):
        self.assertEqual(cc.check_ownership(self.doc), [])
        tier1 = [r for r in self.doc["paths"] if r["tier"] == 1]
        self.assertTrue(tier1 and all(r["path"].startswith("skills/") for r in tier1))

    def test_conflicts_are_caught(self):
        bad = json.loads(json.dumps(self.doc))
        bad["paths"].append({"path": "skills/<bot_id>/notes/extra/", "tier": 1, "writer": "bot", "mode": "append-only"})
        bad["paths"].append({"path": "bots/<bot_id>/soul.md", "tier": 2, "writer": "owner", "mode": "x"})
        bad["paths"].append({"path": "bots/<bot_id>/rules.md", "tier": 2, "writer": "librarian", "mode": "x"})
        bad["paths"].append({"path": "vault/<x>/", "tier": 1, "writer": "librarian", "mode": "append-only"})
        out = "\n".join(cc.check_ownership(bad))
        self.assertIn("nested paths with different writers", out)
        self.assertIn("listed twice", out)
        self.assertIn("Tier 2 is owner-locked", out)
        self.assertIn("only <bot_id> may be a placeholder", out)
        self.assertIn("Tier 1 is skill notes only", out)


GOOD_NOTE = """---
schema: shadowclone.skill.v1
bot_id: demo-bot
tier: 1
writer: librarian
source: escalation
escalation_id: esc-0001
task_class: net-status
verified_by: synthetic check re-run passed
review_by: 2027-01-31
updated: 2026-11-30
---
Synthetic skill note.
"""


class SkillNoteTests(unittest.TestCase):
    def setUp(self):
        self.doc = cc.load_contract("write-ownership.v1.json")

    def _tree(self, notes):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        for rel, text in notes.items():
            p = Path(d) / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return Path(d)

    def test_good_note_passes(self):
        base = self._tree({"skills/demo-bot/notes/a.md": GOOD_NOTE})
        self.assertEqual(cc.check_skills_dir(base, self.doc), [])
        self.assertEqual(cc.main(["--skills-dir", str(base)]), 0)

    def test_bad_notes_fail(self):
        cases = {
            "writer": GOOD_NOTE.replace("writer: librarian", "writer: bot"),
            "tier": GOOD_NOTE.replace("tier: 1", "tier: 2"),
            "bot": GOOD_NOTE.replace("bot_id: demo-bot", "bot_id: other-bot"),
            "slug": GOOD_NOTE.replace("bot_id: demo-bot", "bot_id: Demo-Bot"),
            "verified": GOOD_NOTE.replace("verified_by: synthetic check re-run passed", "verified_by:"),
            "esc": GOOD_NOTE.replace("escalation_id: esc-0001", "escalation_id: null"),
            "camel": GOOD_NOTE.replace("review_by:", "reviewBy:"),
            "schema": GOOD_NOTE.replace("shadowclone.skill.v1", "shadowclone.skill.v2"),
            "date": GOOD_NOTE.replace("2027-01-31", "soon"),
            "nofm": "no frontmatter\n",
            "dupkey": GOOD_NOTE.replace("tier: 1\n", "tier: 1\nwriter: librarian\n"),
        }
        for name, text in cases.items():
            base = self._tree({"skills/demo-bot/notes/a.md": text})
            self.assertNotEqual(cc.check_skills_dir(base, self.doc), [], name)
        base = self._tree({"skills/demo-bot/a.md": GOOD_NOTE})
        self.assertIn("not under a Tier 1", "\n".join(cc.check_skills_dir(base, self.doc)))

    def test_two_writers_in_one_folder_is_refused(self):
        base = self._tree({"skills/demo-bot/notes/a.md": GOOD_NOTE,
                           "skills/demo-bot/notes/b.md": GOOD_NOTE.replace("writer: librarian", "writer: bot")})
        self.assertIn("concurrent writers", "\n".join(cc.check_skills_dir(base, self.doc)))


class EscalationBridgeTests(unittest.TestCase):
    def test_bridge_fields_optional_nullable_snake_case(self):
        schema = json.loads((ROOT / "schemas" / "escalation.v1.json").read_text(encoding="utf-8"))
        for field in ("task_class", "soul_version", "flag_id"):
            self.assertIn(field, schema["properties"])
            self.assertNotIn(field, schema["required"])
            self.assertIn("null", schema["properties"][field]["type"])
            self.assertRegex(field, r"^[a-z]+(_[a-z]+)*$")
        self.assertRegex("D-1", schema["properties"]["flag_id"]["pattern"])
        self.assertRegex("0.3", schema["properties"]["soul_version"]["pattern"])
        self.assertTrue(cc.is_bot_id("net-status"))

    def test_emitted_escalation_still_fits(self):
        from shadowclone import cli
        from shadowclone.pipeline import run_request
        schema = json.loads((ROOT / "schemas" / "escalation.v1.json").read_text(encoding="utf-8"))
        config, spec = cli._prepare(ROOT / "examples" / "demo-config.json", ROOT / "examples" / "demo-spec.json", ROOT)
        with tempfile.TemporaryDirectory() as d:
            result = run_request(config, spec, Path(d), now=datetime(2026, 11, 7, tzinfo=timezone.utc))
        esc = result["escalation"]
        self.assertTrue(set(schema["required"]) <= set(esc) <= set(schema["properties"]))
        self.assertTrue(cc.is_bot_id(esc["botId"]))


class PrivateTermsFileTests(unittest.TestCase):
    """private/redaction-terms.json is git-ignored and excluded from every bundle and export."""

    REL = "private/redaction-terms.json"

    def setUp(self):
        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")

    def test_git_ignored_and_never_tracked(self):
        for rel in (self.REL, "private/anything.json", "sub/redaction-terms.json",
                    "redaction-terms.json.bak", "private/shadowclone.private.json"):
            self.assertEqual(_git("check-ignore", "-q", "--no-index", rel).returncode, 0, rel)
        self.assertEqual(_git("check-ignore", "-q", "--no-index", "examples/redaction-terms.example.json").returncode, 1)
        tracked = _git("ls-files", "-z").stdout.decode().split("\0")
        self.assertEqual([t for t in tracked if bundle.is_private_path(t)], [])
        attr = _git("check-attr", "export-ignore", "--", self.REL).stdout.decode()
        self.assertIn("export-ignore: set", attr)

    def test_git_archive_excludes_it(self):
        data = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD"],
                              capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            names = tf.getnames()
        self.assertTrue(names)
        self.assertEqual([n for n in names if bundle.is_private_path(n)], [])

    def test_bundles_exclude_it(self):
        listed = (ROOT / "bundle" / "FILES.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual([n for n in listed if bundle.is_private_path(n.strip())], [])
        terms = [t.lower() for t in (cc.private_terms(ROOT) or [])]
        leaked = 0
        for tar in sorted((ROOT / "bundle").glob("*.tar")):
            with tarfile.open(tar) as tf:
                for m in tf.getmembers():
                    self.assertFalse(bundle.is_private_path(m.name), f"{tar.name}: private member")
                    f = tf.extractfile(m)
                    if f is not None and terms:
                        body = f.read().decode("utf-8", "replace").lower()
                        leaked += sum(1 for t in terms if re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", body))
        self.assertEqual(leaked, 0, "private terms inside a bundle (count only)")

    def test_bundle_list_refuses_private_paths(self):
        for rel in ("private/redaction-terms.json", "Private/x.json", "a/redaction-terms.json",
                    "redaction-terms.json.bak", "private\\redaction-terms.json", "x.private.json",
                    "bundle/../private/other.json", "docs/../x.json", "a/private/b.txt"):
            self.assertTrue(bundle.is_private_path(rel), rel)
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "bundle").mkdir()
            (base / "private").mkdir()
            (base / "private" / "redaction-terms.json").write_text("{}", encoding="utf-8")
            (base / "bundle" / "FILES.txt").write_text("private/redaction-terms.json\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                bundle.bundle_report(base)
            (base / "bundle" / "s.sha256").write_text("0" * 64 + "  private/redaction-terms.json\n", encoding="utf-8")
            self.assertIn("lists a private path", "\n".join(bundle.check_sidecars(base)))

    def test_run_export_excludes_it(self):
        from shadowclone import cli
        from shadowclone.pipeline import run_request
        config, spec = cli._prepare(ROOT / "examples" / "demo-config.json", ROOT / "examples" / "demo-spec.json", ROOT)
        terms = [t.lower() for t in (cc.private_terms(ROOT) or [])]
        with tempfile.TemporaryDirectory() as d:
            result = run_request(config, spec, Path(d), now=datetime(2026, 11, 7, tzinfo=timezone.utc))
            files = [p for p in Path(d).rglob("*") if p.is_file()]
            self.assertTrue(files)
            leaked = 0
            for p in files:
                rel = p.relative_to(d).as_posix()
                self.assertFalse(bundle.is_private_path(rel), "private file in export")
                body = p.read_bytes().decode("utf-8", "replace").lower()
                leaked += sum(1 for t in terms if re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", body))
            body = json.dumps(result).lower()
            leaked += sum(1 for t in terms if re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", body))
        self.assertEqual(leaked, 0, "private terms inside a run export (count only)")

    def test_example_is_placeholders_only(self):
        doc = json.loads((ROOT / "examples" / "redaction-terms.example.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["schema"], cc.load_contract("redaction.v1.json")["private_terms_schema"])
        self.assertTrue(all(t.startswith("<") for t in doc["terms"]))


class WakeBudgetContractTests(unittest.TestCase):
    """Phase 2: wake_budget.v1 is shared; the runtime reads the same ceilings and tier rules."""

    def test_shipped_wake_budget_is_clean_and_tier_one_only(self):
        doc = cc.load_contract("wake-budget.v1.json")
        self.assertEqual(cc.check_wake_budget(doc, cc.load_contract("write-ownership.v1.json")), [])
        self.assertEqual(doc["auto_update"]["allowed_tiers"], [1])
        self.assertEqual(doc["verification_tiers"]["change"]["exam_replay"]["parent_consulted"], "disputes_only")

    def test_wake_budget_roles_resolve_with_a_runtime_bot_id(self):
        doc = cc.load_contract("wake-budget.v1.json")
        paths = [row["path"].replace("<bot_id>", BOT_ID) for row in doc["always_loaded"] if row["path"]]
        self.assertIn(f"bots/{BOT_ID}/soul.md", paths)
        self.assertTrue(all(manifest_sha256.path_problem(p) is None for p in paths))


class AttackRegressionTests(unittest.TestCase):
    """Fixes from the Phase 1 second-reviewer attack (P1 staged drift, P2 cross-repo drift, P3 unusable terms)."""

    def _repo_copy(self, d):
        import os
        repo = Path(d) / "repo"
        shutil.copytree(ROOT / "tools", repo / "tools")
        shutil.copytree(ROOT / "contracts", repo / "contracts")
        for logical, local in (("tools/manifest_sha256.py", "shadowclone/manifest_sha256.py"),
                               ("tools/private_paths.py", "shadowclone/private_paths.py"),
                               ("tools/provenance.py", "shadowclone/provenance.py")):
            if (ROOT / local).is_file():
                (repo / "shadowclone").mkdir(exist_ok=True)
                shutil.copy2(ROOT / local, repo / local)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", HOME=d)
        return repo, env

    def test_p1_pre_commit_checks_the_index_not_the_work_tree(self):
        if shutil.which("git") is None:
            self.skipTest("git not available")
        with tempfile.TemporaryDirectory() as d:
            repo, env = self._repo_copy(d)

            def git(*a):
                return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, env=env)

            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@localhost")
            git("config", "core.hooksPath", "tools/hooks")
            (repo / ".gitignore").write_text("/private/\n", encoding="utf-8")
            git("add", "-A")
            self.assertEqual(git("commit", "-q", "-m", "base").returncode, 0)
            target = repo / "contracts" / "naming.v1.json"
            good = target.read_bytes()
            target.write_bytes(good + b" ")
            git("add", "contracts/naming.v1.json")
            target.write_bytes(good)  # work tree looks clean, index is drifted
            self.assertNotEqual(git("commit", "-q", "-m", "drift").returncode, 0)

    def test_p2_compare_with_catches_a_one_repo_edit(self):
        import hashlib
        import re as _re
        with tempfile.TemporaryDirectory() as d:
            repo, _env = self._repo_copy(d)
            self.assertEqual(cc.compare_with(repo, ROOT), [])
            p = repo / "contracts" / "naming.v1.json"
            p.write_bytes(p.read_bytes().replace(b"63", b"200"))
            pins = repo / "contracts" / "SHARED.sha256"
            text = pins.read_text(encoding="utf-8")
            text = _re.sub(r"^[0-9a-f]{64}  contracts/naming.v1.json$",
                           hashlib.sha256(p.read_bytes()).hexdigest() + "  contracts/naming.v1.json", text, flags=_re.M)
            pins.write_text(text, encoding="utf-8")
            self.assertEqual(cc.check_pins(repo), [])  # passes its own pins ...
            self.assertIn("contracts/SHARED.sha256 differs between the two repos", cc.compare_with(repo, ROOT))

    def test_p3_present_but_unusable_terms_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            repo, env = self._repo_copy(d)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], env=env, check=True)
            (repo / "private").mkdir()
            terms = repo / "private" / "redaction-terms.json"
            for body in ('{"schema": "shadowclone.private.v0", "leak_terms": ["zzx"]}', "{", '{"schema": "redaction_terms.v1"}'):
                terms.write_text(body, encoding="utf-8")
                r = subprocess.run([sys.executable, str(repo / "tools" / "leak_check.py"), "--tracked"],
                                   capture_output=True, text=True, env=env)
                self.assertEqual(r.returncode, 2, body)
                self.assertNotIn("zzx", r.stdout + r.stderr)
            terms.unlink()
            r = subprocess.run([sys.executable, str(repo / "tools" / "leak_check.py"), "--tracked"],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0)
            self.assertIn("generic only", r.stdout + r.stderr)

    def test_i2_private_file_refused_by_path_even_with_empty_terms(self):
        if shutil.which("git") is None:
            self.skipTest("git not available")
        with tempfile.TemporaryDirectory() as d:
            repo, env = self._repo_copy(d)

            def git(*a):
                return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, env=env)

            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@localhost")
            git("config", "core.hooksPath", "tools/hooks")
            (repo / ".gitignore").write_text("/private/\n", encoding="utf-8")
            git("add", "-A")
            self.assertEqual(git("commit", "-q", "-m", "base").returncode, 0)
            (repo / "private").mkdir()
            (repo / "private" / "redaction-terms.json").write_text(
                '{"schema": "redaction_terms.v1", "terms": [], "installation": {"model_server": {"host": "h.example", "port": 1}}}',
                encoding="utf-8")
            git("add", "-f", "private/redaction-terms.json")
            self.assertNotEqual(git("commit", "-q", "-m", "leak").returncode, 0)
            git("reset", "-q")
            (repo / "sub").mkdir()
            (repo / "sub" / "x.private.json").write_text("{}", encoding="utf-8")
            git("add", "sub/x.private.json")
            self.assertEqual(git("commit", "-q", "--no-verify", "-m", "bypass").returncode, 0)
            r = subprocess.run([sys.executable, str(repo / "tools" / "leak_check.py"), "--range", "HEAD~1..HEAD"],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 1)
            self.assertIn("private file path", r.stdout)

    def test_dotslash_vault_shapes_and_sidecar_normalisation(self):
        """Owner decision: one leading './' is normalised away; checks then run on the normalised path."""
        cases = {c["name"]: c for c in json.loads((VECTORS / "manifest_sha256.v1.json").read_text(encoding="utf-8"))["cases"]}
        for name in ("vault-shape-dotslash-manifest-nested", "vault-shape-dotslash-sha256sums", "vault-shape-dotslash-deep"):
            entries, problems = manifest_sha256.parse(cases[name]["text"], cases[name]["manifest_name"])
            self.assertEqual(problems, [], name)
            self.assertTrue(entries and all(not r.startswith("./") for _, r in entries), name)
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "bundle").mkdir()
            (base / "bundle" / "x.tar").write_bytes(b"tar bytes")
            good = manifest_sha256.file_sha256(base / "bundle" / "x.tar")
            side = base / "bundle" / "x.sha256"
            side.write_text(f"{good}  ./bundle/x.tar\n", encoding="utf-8")
            self.assertEqual(bundle.check_sidecars(base), [])
            side.write_text(f"{'1' * 64}  ./bundle/x.tar\n", encoding="utf-8")
            self.assertEqual(bundle.check_sidecars(base), ["bundle/x.sha256: bundle/x.tar mismatch"])
            side.write_text(f"{good}  ./bundle/x.tar\n{good}  bundle/x.tar\n", encoding="utf-8")
            self.assertEqual(bundle.check_sidecars(base), ["bundle/x.sha256 line 2: duplicate"])
            side.write_text(f"{good}  ./private/redaction-terms.json\n", encoding="utf-8")
            self.assertEqual(bundle.check_sidecars(base), ["bundle/x.sha256: lists a private path"])
            side.write_text(f"{good}  ./../x.tar\n{good}  ././x.tar\n{good}  .//x.tar\n", encoding="utf-8")
            self.assertEqual(bundle.check_sidecars(base), ["bundle/x.sha256 line 1: path-traversal",
                                                          "bundle/x.sha256 line 2: path-traversal",
                                                          "bundle/x.sha256 line 3: path-absolute"])


class PrivatePathsVectorTests(unittest.TestCase):
    """Phase 3: one private-path rule (redaction.v1 private_paths) for leak_check, contracts_check and bundle."""

    def test_vector(self):
        vec = json.loads((VECTORS / "private_paths.v1.json").read_text(encoding="utf-8"))
        for case in vec["cases"]:
            self.assertEqual(cc.is_private_path(case["path"]), case["private"], case["path"])
            self.assertEqual(bundle.is_private_path(case["path"]), case["private"], case["path"])


class ProvenanceVectorTests(unittest.TestCase):
    """Phase 4: provenance claims (provenance.v1), same verdicts in both repos."""

    def setUp(self):
        self.vec = json.loads((VECTORS / "provenance.v1.json").read_text(encoding="utf-8"))
        self.mod = cc._load_shared_module(ROOT, "tools/provenance.py")
        self.now = self.mod.parse_stamp(self.vec["now"])

    def test_vector(self):
        for case in self.vec["cases"]:
            claims, problems = self.mod.parse_claims([case["line"]])
            if case.get("problem"):
                self.assertTrue(problems and not claims, case["name"])
                continue
            self.assertEqual(problems, [], case["name"])
            verdict = self.mod.judge(claims, self.vec["manifest"], self.now, None, cc.is_private_path)[0]
            self.assertEqual(verdict["status"], case["status"], case["name"])

    def test_fence_round_trip_and_cli(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "logs").mkdir()
            (root / "logs" / "run-1.md").write_text("finished\n", encoding="utf-8")
            digest = hashlib.sha256(b"finished\n").hexdigest()
            (root / "manifest.sha256").write_text(f"{digest}  logs/run-1.md\n", encoding="utf-8")
            claim = self.mod.make_claim("Run 1 finished", "logs/run-1.md", digest, "2026-12-01T10:00:00Z", run_id="TEST61")
            note = root / "handoff.md"
            note.write_text("# Handoff\n\n## Provenance\n\n" + self.mod.fence([claim]), encoding="utf-8")
            def run(*extra):
                return subprocess.run([sys.executable, str(ROOT / "tools" / "contracts_check.py"), "--provenance", str(note),
                                       "--manifest", str(root / "manifest.sha256"), "--now", "2026-12-04T22:00:00Z", *extra],
                                      capture_output=True, text=True, check=False)
            r = run("--notes-root", str(root))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("Run 1 finished", r.stdout)  # claim text is never printed
            (root / "logs" / "run-1.md").write_text("failed\n", encoding="utf-8")
            r = run("--notes-root", str(root))
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("file_mismatch", r.stdout)
            self.assertEqual(run().returncode, 0)  # without --notes-root only the manifest is compared
            note.write_text("```provenance\n{\"claim\": \"x\"}\n```\n", encoding="utf-8")
            self.assertEqual(run().returncode, 2)
            note.write_text("```provenance\n", encoding="utf-8")
            self.assertEqual(run().returncode, 2)

    def test_block_vector(self):
        for case in self.vec["blocks"]:
            lines, problems = self.mod.extract_blocks(case["text"])
            self.assertEqual(bool(problems), case["problem"], case["name"])
            if not case["problem"]:
                self.assertEqual(len(lines), case["lines"], case["name"])

    def test_contract_matches_module(self):
        self.assertEqual(cc.check_provenance_contract(cc.load_contract("provenance.v1.json", ROOT), ROOT), [])
        doc = cc.load_contract("provenance.v1.json", ROOT)
        doc["statuses"] = doc["statuses"][:-1]
        self.assertTrue(cc.check_provenance_contract(doc, ROOT))


if __name__ == "__main__":
    unittest.main()
