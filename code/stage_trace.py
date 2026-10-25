"""Stage this challenge's GitHub Copilot session for agent-trace.zip, with credentials removed from the copy.

    python code/stage_trace.py [--output agent-trace] [--zip]

Quit the Copilot app first, so that the session files are complete.

* It finds the Copilot session folders (under ~/.copilot/session-state) whose workspace.yaml names this repository and
  copies them into agent-trace/copilot/<session-id>/, keeping their structure. The originals are never changed.
* It leaves out lock files, and never copies config.json, session-store.db, .env or another credential or settings file.
* It replaces every API key found in the copies (the values in .env and in the environment, and anything shaped like a
  common API key) with a marker of the same length, which keeps JSON lines and the SQLite database valid.
* It refuses to finish when anything credential-like is left, naming the files and the counts, never the values.
* With --zip it writes agent-trace.zip next to the folder, with forward-slash entries.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import sys
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Mapping

ROOT = Path(__file__).resolve().parent.parent
TOOL = "copilot"
LEFT_OUT = {".workspace-fork.lock"}
LEFT_OUT_SUFFIXES = (".lock", ".hold")
NEVER_COPIED = {"config.json", "auth.json", "mcp.json", "mcp_config.json", "session-store.db", "session-store.db-shm", "session-store.db-wal", ".env"}
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.IGNORECASE)
MINIMUM_SECRET_LENGTH = 16
SHAPES = [  # what common credentials look like, so a key that is not in .env is still found
    re.compile(rb"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(rb"AQ\.[0-9A-Za-z_\-]{20,}"),
    re.compile(rb"gh[pousr]_[0-9A-Za-z]{30,}"),
    re.compile(rb"github_pat_[0-9A-Za-z_]{30,}"),
    re.compile(rb"sk-[0-9A-Za-z_\-]{20,}"),
    re.compile(rb"AKIA[0-9A-Z]{16}"),
    re.compile(rb"Bearer [0-9A-Za-z._\-]{20,}"),
]
PRIVATE_KEY = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")


def decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="ignore")
    return raw.decode("utf-8-sig", errors="ignore")


def secret_values(env_file: Path, environ: Mapping[str, str]) -> list[bytes]:
    """The secrets this machine holds: values in .env and in the environment under a name that looks like a credential."""
    values: set[str] = set()
    if env_file.exists():
        for line in decode(env_file.read_bytes()).splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.removeprefix("export ").partition("=")
            if SECRET_NAME.search(name):
                values.add(value.strip().strip("'\""))
    values.update(value for name, value in environ.items() if SECRET_NAME.search(name))
    return sorted((v.encode() for v in values if len(v) >= MINIMUM_SECRET_LENGTH), key=len, reverse=True)


def _marker(length: int) -> bytes:
    return b"[REDACTED" + b"_" * (length - 10) + b"]" if length >= 10 else b"x" * length


def redact(data: bytes, secrets: list[bytes]) -> tuple[bytes, int]:
    """The data with every secret replaced by a marker of the same length, and how many were replaced."""
    replaced = 0

    def blank(match: re.Match) -> bytes:
        nonlocal replaced
        replaced += 1
        return _marker(len(match.group(0)))

    for secret in secrets:
        data = re.sub(re.escape(secret), blank, data)
    for shape in SHAPES:
        data = shape.sub(blank, data)
    return data, replaced


def leftovers(data: bytes, secrets: list[bytes]) -> int:
    """How many credential-like strings remain."""
    return sum(data.count(s) for s in secrets) + sum(len(shape.findall(data)) for shape in SHAPES) + len(PRIVATE_KEY.findall(data))


def find_sessions(session_root: Path, repo_root: Path = ROOT) -> list[Path]:
    """The session folders whose workspace.yaml names this repository."""
    found = []
    for folder in sorted(p for p in session_root.iterdir() if p.is_dir()) if session_root.exists() else []:
        workspace = folder / "workspace.yaml"
        if workspace.exists() and repo_root.name.lower() in workspace.read_text(encoding="utf-8", errors="ignore").lower():
            found.append(folder)
    return found


def _copy_names(folder: Path) -> list[Path]:
    return [
        p for p in sorted(folder.rglob("*"))
        if p.is_file() and p.name not in LEFT_OUT and p.name not in NEVER_COPIED and not p.name.endswith(LEFT_OUT_SUFFIXES)
    ]


def stage(sessions: list[Path], destination: Path, secrets: list[bytes]) -> dict:
    """Copy the sessions into destination/copilot/<id>/ with secrets redacted. Returns a report; `problems` must be empty."""
    report = {"files": 0, "bytes": 0, "redactions": {}, "unreadable": [], "problems": []}
    target = destination / TOOL
    if target.exists():
        shutil.rmtree(target)
    for session in sessions:
        for source in _copy_names(session):
            relative = source.relative_to(session)
            out = target / session.name / relative
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                data = source.read_bytes()
            except OSError as error:
                report["unreadable"].append(f"{session.name}/{relative.as_posix()} ({error.__class__.__name__}): quit the app and run this again")
                continue
            clean, replaced = redact(data, secrets)
            out.write_bytes(clean)
            report["files"] += 1
            report["bytes"] += len(clean)
            if replaced:
                report["redactions"][f"{session.name}/{relative.as_posix()}"] = replaced
            left = leftovers(clean, secrets)
            if left:
                report["problems"].append(f"{session.name}/{relative.as_posix()}: {left} credential-like strings remain")
            if source.suffix == ".db":
                try:
                    with closing(sqlite3.connect(f"file:{out.as_posix()}?mode=ro", uri=True)) as db:
                        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            report["problems"].append(f"{session.name}/{relative.as_posix()}: the database is damaged after redaction")
                except sqlite3.Error as error:
                    report["problems"].append(f"{session.name}/{relative.as_posix()}: cannot be opened after redaction ({error})")
    return report


def zip_folder(folder: Path, archive_path: Path) -> int:
    count = 0
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                archive.write(path, f"{folder.name}/{path.relative_to(folder).as_posix()}")
                count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=ROOT / "agent-trace", help="the staging folder (default: agent-trace in the repository root)")
    parser.add_argument("--zip", action="store_true", help="also write agent-trace.zip next to the staging folder")
    parser.add_argument("--sessions", type=Path, default=Path.home() / ".copilot" / "session-state", help="where Copilot keeps its sessions")
    args = parser.parse_args()
    sessions = find_sessions(args.sessions)
    if not sessions:
        print(f"No Copilot session for this repository was found under {args.sessions}.")
        return 1
    secrets = secret_values(ROOT / ".env", os.environ)
    print(f"{len(sessions)} session(s) for this repository; {len(secrets)} secret value(s) known from .env and the environment (never printed)")
    report = stage(sessions, args.output, secrets)
    print(f"staged {report['files']} files, {report['bytes'] / 1024 / 1024:.1f} MB, into {args.output / TOOL}")
    for name, count in report["redactions"].items():
        print(f"  redacted {count} credential(s) in {name}")
    for line in report["unreadable"]:
        print(f"  WARNING not copied: {line}")
    if report["problems"]:
        print("STOPPED, do not submit this folder:")
        for line in report["problems"]:
            print(f"  {line}")
        return 1
    if report["unreadable"]:
        return 1
    if args.zip:
        archive = args.output.parent / "agent-trace.zip"
        print(f"wrote {archive} ({zip_folder(args.output, archive)} files, {archive.stat().st_size / 1024 / 1024:.1f} MB)")
    print("Clean: no credential-like string is left in the staged copy. Rotate any key that appeared in a session.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
