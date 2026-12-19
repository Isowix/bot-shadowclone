# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Hash the portable file list and print the checkout HEAD. No stored commit."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from shadowclone import manifest_sha256, private_paths

# Private files never enter a bundle, whatever FILES.txt says. The rule is the shared
# redaction.v1 private_paths section, implemented once in private_paths.py.
_RULES: dict = {}


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def read_head(repo: Path) -> str:
    git = repo / ".git"
    if git.is_file():
        text = git.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir: "):
            pointed = Path(text.split(" ", 1)[1])
            git = pointed if pointed.is_absolute() else (repo / pointed)
    head_path = git / "HEAD"
    if not head_path.is_file():
        return "unknown"
    head = head_path.read_text(encoding="utf-8").strip()
    if head.startswith("ref: "):
        ref = head[5:].strip()
        ref_path = git / ref
        if ref_path.is_file():
            value = ref_path.read_text(encoding="utf-8").strip()
            if len(value) == 40 and all(ch in "0123456789abcdef" for ch in value):
                return value
        packed = git / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#") or line.startswith("^"):
                    continue
                sha, _, name = line.partition(" ")
                if name.strip() == ref and len(sha) == 40:
                    return sha
        return "unknown"
    if len(head) == 40 and all(ch in "0123456789abcdef" for ch in head):
        return head
    return "unknown"


def iter_bundle_files(repo: Path) -> list[Path]:
    listing = repo / "bundle" / "FILES.txt"
    if not listing.is_file():
        raise FileNotFoundError("bundle/FILES.txt is missing")
    paths: list[Path] = []
    for line in listing.read_text(encoding="utf-8").splitlines():
        relative = line.strip()
        if not relative or relative.startswith("#"):
            continue
        if is_private_path(relative):
            raise ValueError(f"private file refused in bundle list: line {len(paths) + 1}")
        path = repo / relative
        if not path.is_file():
            raise FileNotFoundError(relative)
        paths.append(path)
    return paths


def is_private_path(relative: str) -> bool:
    """True for anything under private/ or named like the private terms or config file; '..' is refused."""
    if "rules" not in _RULES:
        _RULES["rules"] = private_paths.load_rules(repo_root())
    return private_paths.is_private_path(relative, _RULES["rules"])


def check_sidecars(repo: Path | None = None) -> list[str]:
    """Validate every bundle/*.sha256 with the shared manifest_sha256 validator.

    Same rules as the reinstantiation coherence check. The tar named in each
    sidecar is hashed against its file; member hashes are checked by the tests.
    """
    root = repo if repo is not None else repo_root()
    problems: list[str] = []
    for sidecar in sorted((root / "bundle").glob("*.sha256")):
        name = sidecar.relative_to(root).as_posix()
        entries, found = manifest_sha256.parse_file(sidecar)
        problems += [f"{name} line {number}: {code}" for number, code in found]
        for digest, relative in entries:
            if is_private_path(relative):
                problems.append(f"{name}: lists a private path")
        tars = [(d, r) for d, r in entries if r.startswith("bundle/") and r.endswith(".tar")]
        problems += [f"{name}: {relative} {code}" for relative, code in manifest_sha256.verify(tars, root)]
    return problems


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(65536)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def bundle_report(repo: Path | None = None) -> str:
    root = repo if repo is not None else repo_root()
    lines = [f"HEAD {read_head(root)}"]
    for path in iter_bundle_files(root):
        relative = path.relative_to(root).as_posix()
        lines.append(f"{file_sha256(path)}  {relative}")
    return "\n".join(lines) + "\n"
