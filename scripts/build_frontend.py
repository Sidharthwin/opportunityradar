#!/usr/bin/env python3
"""Use a verified bundled frontend, rebuilding only when its source changes."""
import hashlib
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"


def source_hash():
    files = sorted([*list((FRONTEND / "src").rglob("*")), FRONTEND / "index.html", FRONTEND / "package.json", FRONTEND / "package-lock.json", FRONTEND / "vite.config.js"])
    h = hashlib.sha256()
    for path in files:
        if path.is_file():
            h.update(str(path.relative_to(FRONTEND)).encode())
            h.update(path.read_bytes())
    return h.hexdigest()


def main():
    marker = FRONTEND / "dist/.source-hash"
    digest = source_hash()
    if marker.exists() and marker.read_text().strip() == digest and (FRONTEND / "dist/index.html").exists():
        print("Using the current bundled React production build.")
        return
    if not shutil.which("npm"):
        raise SystemExit("Frontend source changed. Install Node.js 22.12+ and run python3 scripts/build_frontend.py to rebuild it.")
    if not (FRONTEND / "node_modules").exists():
        subprocess.run(["npm", "ci"], cwd=FRONTEND, check=True)
    subprocess.run(["npm", "run", "build"], cwd=FRONTEND, check=True)
    marker.write_text(digest + "\n")


if __name__ == "__main__":
    main()
