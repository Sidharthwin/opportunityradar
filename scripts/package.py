#!/usr/bin/env python3
"""Package source + verified production assets, excluding local secrets and user data."""
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    subprocess.run([sys.executable, str(ROOT / "scripts/build_frontend.py")], check=True)
    names = ["README.md", ".env.example", ".gitignore", ".dockerignore", "Dockerfile", "compose.yaml", "requirements.txt", "requirements-dev.txt"]
    for folder in ("radar", "workflows", "scripts", "tests", "config", "docs", "frontend"):
        for path in (ROOT / folder).rglob("*"):
            if path.is_file() and not {"node_modules", "__pycache__"}.intersection(path.parts):
                names.append(str(path.relative_to(ROOT)))
    names = sorted(set(names))
    secrets = []
    if (ROOT / ".env").exists():
        env = dict(line.split("=", 1) for line in (ROOT / ".env").read_text().splitlines() if "=" in line and not line.startswith("#"))
        secrets = [env.get(key, "").encode() for key in ("RADAR_API_KEY", "N8N_ENCRYPTION_KEY", "RADAR_UI_PASSWORD") if env.get(key)]
    files = {}
    for name in names:
        content = (ROOT / name).read_bytes()
        if any(value in content for value in secrets):
            raise SystemExit("Local credential detected in archive input: " + name)
        files[name] = hashlib.sha256(content).hexdigest()
    output = ROOT / "output"
    output.mkdir(exist_ok=True)
    archive = output / "opportunityradar-complete-project.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.write(ROOT / name, "opportunityradar/" + name)
        z.writestr("opportunityradar/checksums.json", json.dumps(files, indent=2) + "\n")
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
    shutil.copy2(archive, output / "opportunityradar-n8n.zip")
    print(f"Packaged {len(names)} files with checksums; local secrets and user data excluded.")
    print(archive)


if __name__ == "__main__":
    main()
