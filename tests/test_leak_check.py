# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""Leak guard: the tracked tree is clean, and the detector catches planted values."""

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("leak_check", ROOT / "tools" / "leak_check.py")
lc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lc)


class LeakCheckTests(unittest.TestCase):
    def test_tracked_tree_is_clean(self):
        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "leak_check.py"), "--tracked"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:])

    def test_detector_catches_generic_and_private_terms(self):
        pat = lc.compile_patterns(["zzhostname"])
        # Built by joining pieces so this file itself stays clean for the leak check.
        j = "".join
        samples = [j(["server at 192", ".168.1.20"]), j(["ip 172", ".20.0.1"]), j(["ip 10", ".1.2.3"]),
                   j(["mail a.b", "@example.net"]), j(["path /ho", "me/alice/x"]), j(["C:", "\\", "Users", "\\", "Bob"]),
                   j(["box.tail1234.ts", ".net"]), j(["RT", "X 4090 card"]), j(["GT", "X 970"]),
                   j(["i7", "-8700K cpu"]), j(["Ryz", "en 5 3600"]), j(["64G", "B RAM"]), "node ZZHOSTNAME here",
                   j(["tailnet 100", ".101.2.3"])]
        for s in samples:
            hits = []
            lc.scan_text("x", s.encode(), pat, hits)
            self.assertEqual(len(hits), 1, s)

    def test_detector_ignores_placeholders(self):
        pat = lc.compile_patterns(["zzhostname"])
        for s in ["192.0.2.10", "model-host.invalid", "agent-host", "parent-bot@localhost", "the owner",
                  "zzhostnames-plural-is-a-different-word", "/home/user/.netrc", "127.0.0.1:9"]:
            hits = []
            lc.scan_text("x", s.encode(), pat, hits)
            self.assertEqual(hits, [], s)

    def test_hidden_by_default(self):
        pat = lc.compile_patterns(["zzhostname"])
        hits = []
        lc.scan_text("f", b"zzhostname", pat, hits)
        self.assertNotIn("zzhostname", hits[0])

    def test_commit_msg_hook_blocks_message_and_identity_leaks(self):
        import os
        import shutil
        import tempfile
        if shutil.which("git") is None:
            self.skipTest("git not available")
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            shutil.copytree(ROOT / "tools", repo / "tools")
            shutil.copytree(ROOT / "contracts", repo / "contracts")
            (repo / "shadowclone").mkdir()
            shutil.copy2(ROOT / "shadowclone" / "manifest_sha256.py", repo / "shadowclone" / "manifest_sha256.py")
            shutil.copy2(ROOT / "shadowclone" / "private_paths.py", repo / "shadowclone" / "private_paths.py")
            shutil.copy2(ROOT / "shadowclone" / "provenance.py", repo / "shadowclone" / "provenance.py")
            (repo / "private").mkdir()
            (repo / "private" / "redaction-terms.json").write_text(
                '{"schema": "redaction_terms.v1", "terms": ["zzsecretnode"]}', encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(GIT_CONFIG_NOSYSTEM="1", HOME=d)

            def git(*a):
                return subprocess.run(["git", "-C", d, *a], capture_output=True, text=True, env=env)

            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@localhost")
            git("config", "core.hooksPath", "tools/hooks")
            (repo / ".gitignore").write_text("/private/\n", encoding="utf-8")
            n = 0

            def attempt(*extra):
                nonlocal n
                n += 1
                (repo / f"f{n}.txt").write_text("clean\n", encoding="utf-8")
                git("add", "-A")
                return git("commit", "-q", *extra).returncode

            self.assertNotEqual(attempt("-m", "touches zzsecretnode"), 0)
            self.assertNotEqual(attempt("-m", "ok", "--author", "ZZSECRETNODE <x@localhost>"), 0)
            self.assertNotEqual(attempt("-m", "ok\n\nCo-authored-by: a <a" + "@example.net>"), 0)
            git("config", "user.name", "zzsecretnode")
            self.assertNotEqual(attempt("-m", "ok"), 0)  # committer identity
            git("config", "user.name", "Test")
            # Comment lines are scanned too, because --cleanup=verbatim keeps them.
            self.assertNotEqual(attempt("--cleanup=verbatim", "-m", "fine\n\n# zzsecretnode"), 0)
            self.assertEqual(attempt("-m", "a clean message"), 0)
            # pre-commit: a staged private term is refused (the hook really ran with terms loaded)
            (repo / "notes.txt").write_text("host zzsecretnode\n", encoding="utf-8")
            git("add", "notes.txt")
            self.assertNotEqual(git("commit", "-q", "-m", "x").returncode, 0)
            (repo / "notes.txt").write_text("clean\n", encoding="utf-8")
            git("add", "notes.txt")
            self.assertEqual(git("commit", "-q", "-m", "x").returncode, 0)
            # pre-commit: a drifted shared contract is refused by contracts_check
            with (repo / "contracts" / "naming.v1.json").open("a", encoding="utf-8") as fh:
                fh.write(" ")
            self.assertNotEqual(attempt("-m", "drift"), 0)
            git("checkout", "--", ".")
            git("reset", "-q")
            # fail closed: without the shared redaction contract the hooks refuse
            (repo / "contracts" / "redaction.v1.json").unlink()
            r = subprocess.run([sys.executable, str(repo / "tools" / "leak_check.py"), "--tracked"],
                               capture_output=True, text=True, env=env, cwd=d)
            self.assertEqual(r.returncode, 2)

    def test_hook_calls_the_checker(self):
        hook = (ROOT / "tools" / "hooks" / "pre-commit").read_text(encoding="utf-8")
        self.assertIn("leak_check.py\" --staged", hook)
        self.assertIn("contracts_check.py", hook)
        msg_hook = (ROOT / "tools" / "hooks" / "commit-msg").read_text(encoding="utf-8")
        self.assertIn("leak_check.py\" --message \"$1\"", msg_hook)


if __name__ == "__main__":
    unittest.main()
