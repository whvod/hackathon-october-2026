"""Build code.zip for submission.

    python code/package.py [--output PATH] [--verify]

The archive holds README.md, the requirements files and everything under code/ except caches, run history and local
secrets. It never holds the dataset, a virtual environment, a nested archive or a .env file, and its entries use forward
slashes so that it extracts the same way on every platform.

--verify extracts the archive into a temporary directory next to a copy of the dataset, runs `python code/main.py` there
with no API key in the environment, and checks that the output equals the repository's output.csv byte for byte.
"""
from __future__ import annotations

import argparse
import filecmp
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

CODE = Path(__file__).resolve().parent
ROOT = CODE.parent
TOP_LEVEL = ("README.md", "requirements.txt", "requirements-live.txt")
SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".git", ".idea", ".vscode"}
SKIP_NAMES = {"history.jsonl", ".last_eval_digests.json", ".DS_Store"}
SKIP_SUFFIXES = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".pyc"}  # archives are rejected by the submission, caches are noise


def included_files(root: Path = ROOT) -> list[Path]:
    files = [root / name for name in TOP_LEVEL if (root / name).exists()]
    for path in sorted((root / "code").rglob("*")):
        if not path.is_file() or SKIP_DIRS & set(path.relative_to(root).parts):
            continue
        if path.name in SKIP_NAMES or path.name.startswith(".env") or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        files.append(path)
    return files


def build(output: Path, root: Path = ROOT) -> list[str]:
    """Write the archive and return the names of the entries."""
    names = []
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in included_files(root):
            name = path.relative_to(root).as_posix()
            archive.write(path, name)
            names.append(name)
    return names


def verify(archive_path: Path) -> bool:
    """Whether a clean extraction, given only the dataset, reproduces the repository's output.csv exactly."""
    environment = {key: value for key, value in os.environ.items() if "API_KEY" not in key}
    with tempfile.TemporaryDirectory(prefix="code_zip_check_") as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(root)
        shutil.copytree(ROOT / "dataset", root / "dataset")
        subprocess.run([sys.executable, "code/main.py"], cwd=root, env=environment, check=True, capture_output=True)
        return filecmp.cmp(root / "output.csv", ROOT / "output.csv", shallow=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=ROOT / "code.zip")
    parser.add_argument("--verify", action="store_true", help="extract the archive, run it, and compare its output.csv with the repository's")
    args = parser.parse_args()
    names = build(args.output)
    print(f"wrote {args.output} ({len(names)} files, {args.output.stat().st_size / 1024:.0f} KB)")
    if args.verify:
        identical = verify(args.output)
        print("verified: a clean extraction reproduces output.csv byte for byte" if identical else "VERIFY FAILED: the extracted copy's output.csv differs from the repository's")
        return 0 if identical else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
