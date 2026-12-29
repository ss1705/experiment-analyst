"""Look for secrets before they can be committed. Exit 0: nothing found. 1: something found.
2: the scan could not run. Matches are shown with their middle masked, never whole.

  python scripts/secret_scan.py --staged    what the next commit would add (the pre-commit hook)
  python scripts/secret_scan.py             every file git tracks or would add (without git: every
                                            file in the folder except .env, libraries and the database)
  python scripts/secret_scan.py --history   every object in the repository, old commits included
  python scripts/secret_scan.py --ignored   ignored files, except .env, cloud logins and libraries

Install the hook once per clone:
  printf '#!/bin/sh\\ncd "$(git rev-parse --show-toplevel)" && exec .venv/bin/python scripts/secret_scan.py --staged\\n' \\
    > .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
KEY_SHAPES = {
    "openai/anthropic key": r"sk-[A-Za-z0-9_-]{20,}", "nvidia key": r"nvapi-[A-Za-z0-9_-]{20,}",
    "google key": r"AIza[0-9A-Za-z_-]{30,}", "google oauth": r"ya29\.[0-9A-Za-z_-]{20,}",
    "google refresh token": r"\b1//0[0-9A-Za-z_-]{30,}", "google client secret": r"GOCSPX-[0-9A-Za-z_-]{20,}",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY", "github token": r"gh[pousr]_[0-9A-Za-z]{30,}|github_pat_[0-9A-Za-z_]{30,}",
    "aws key id": r"\bAKIA[0-9A-Z]{16}\b", "slack token": r"xox[abprs]-[0-9A-Za-z-]{10,}",
    "signed token (JWT)": r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"}
# Not secrets, but not to be committed either.
PRIVATE_DETAILS = {"billing account": r"\b[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}\b",
                   "email address": r"[A-Za-z0-9._+-]+@[A-Za-z0-9-]+\.(?:com|edu|org|net|io)\b"}
SKIPPED_IGNORED = (".venv/", ".gcloud/", "__pycache__/", ".env")


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def names(*args: str) -> list[str]:
    return [n for n in git(*args, "-z").decode().split("\0") if n]


def masked(text: str) -> str:
    return text[:4] + "*" * (len(text) - 8) + text[-4:] if len(text) >= 12 else "*" * len(text)


def findings(where: str, text: str, values: dict[str, str], shapes: dict[str, str]) -> list[str]:
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for name, value in values.items():
            if value in line:  # a real value: name it, show none of it
                found.append(f"{where}:{number}  the value of {name} from .env")
        for kind, shape in shapes.items():
            for match in re.finditer(shape, line):
                found.append(f"{where}:{number}  {kind}: {masked(match.group())}")
    return found


def staged() -> list[tuple[str, str]]:
    return [(f, git("show", f":{f}").decode("utf-8", "replace"))
            for f in names("diff", "--cached", "--name-only", "--diff-filter=ACMRT")]


def working_tree(ignored: bool) -> list[tuple[str, str]]:
    listing = ["ls-files", "--others", "--exclude-standard"]
    listing += ["--ignored"] if ignored else ["--cached"]
    return [(f, (ROOT / f).read_bytes().decode("utf-8", "replace")) for f in names(*listing)
            if (ROOT / f).is_file()
            and not (ignored and any(f.startswith(s) or f"/{s}" in f for s in SKIPPED_IGNORED))]


def folder() -> list[tuple[str, str]]:
    """For an unpacked archive, which has no git: a scan of nothing must not look like a pass."""
    skipped = {".git", ".venv", ".gcloud", "__pycache__", ".env"}
    return [(str(p.relative_to(ROOT)), p.read_bytes().decode("utf-8", "replace"))
            for p in sorted(ROOT.rglob("*"))
            if p.is_file() and p.suffix != ".duckdb" and not skipped & set(p.relative_to(ROOT).parts)]


def history() -> list[tuple[str, str]]:
    """Every blob, commit and tag in the object database, reachable or not."""
    paths = dict(line.split(" ", 1) for line in
                 git("rev-list", "--all", "--reflog", "--objects").decode().splitlines() if " " in line)
    items = []
    for line in git("cat-file", "--batch-all-objects", "--batch-check").decode().splitlines():
        oid, kind, _ = line.split()
        if kind == "tree":
            continue
        text = git("cat-file", "-p", oid).decode("utf-8", "replace")
        if kind == "blob":
            commits = git("log", "--all", "--format=%h", f"--find-object={oid}").decode().split()
            where = (f"{paths.get(oid, 'file in no commit')} (object {oid[:8]}, added or removed in "
                     f"{','.join(commits) or 'no commit'})")
        else:  # the message only: author lines carry the committer's own address by design
            text = "\n".join(l for l in text.partition("\n\n")[2].splitlines()
                             if not l.startswith("Co-Authored-By:"))
            where = f"{kind} message {oid[:8]}"
        items.append((where, text))
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    for flag in ("--staged", "--history", "--ignored"):
        mode.add_argument(flag, action="store_true")
    parser.add_argument("--env-file", default=ROOT / ".env", type=Path)
    args = parser.parse_args()
    if args.env_file.exists():
        env = dotenv_values(stream=args.env_file.open(encoding="utf-8"))
    else:
        env = {}
        print("note: no .env file, so only key shapes are checked", file=sys.stderr)
    secret_names = "KEY|TOKEN|SECRET|PASSWORD" + ("" if args.ignored else "|PROJECT")
    values = {k: v for k, v in env.items() if v and len(v) >= 8 and re.search(secret_names, k)}
    shapes = KEY_SHAPES if args.ignored else KEY_SHAPES | PRIVATE_DETAILS
    plain = not (args.staged or args.history or args.ignored or (ROOT / ".git").exists())
    items = (staged() if args.staged else history() if args.history
             else folder() if plain else working_tree(args.ignored))
    if not items and not args.staged:
        raise RuntimeError("nothing to scan")
    found = [f for where, text in items for f in findings(where, text, values, shapes)]
    label = next((m for m in ("staged", "history", "ignored") if getattr(args, m)),
                 "folder without git" if plain else "working tree")
    print(f"secret scan ({label}): {len(items)} items, {len(values)} .env values, "
          f"{len(shapes)} patterns, {len(found)} findings")
    for line in found:
        print("  " + line)
    return 1 if found else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # a scan that cannot run must block, not pass
        print(f"secret scan could not run: {type(e).__name__}", file=sys.stderr)
        sys.exit(2)
