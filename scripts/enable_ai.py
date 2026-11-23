#!/usr/bin/env python3
"""Enable a local model without placing any API credential in the browser."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from setup import read_env

ROOT = Path(__file__).resolve().parent.parent


def host_ready():
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as response:
            return json.load(response)
    except Exception:
        return None


def start_host():
    if host_ready() is not None:
        return
    if not shutil.which("ollama"):
        raise SystemExit("Ollama is not installed. Use python3 scripts/enable_ai.py --docker instead.")
    log = ROOT / ".local/ollama.log"
    with log.open("ab") as stream:
        subprocess.Popen(["ollama", "serve"], stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                         start_new_session=True, env={**os.environ, "OLLAMA_NO_CLOUD": "1"})
    log.chmod(0o600)
    for _ in range(30):
        if host_ready() is not None:
            return
        time.sleep(0.5)
    raise SystemExit("Local Ollama did not become ready. See .local/ollama.log")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--docker", action="store_true", help="Run Ollama inside the optional Docker service")
    parser.add_argument("--model", default=None, help="Local model name to use/pull")
    args = parser.parse_args()
    subprocess.run([sys.executable, str(ROOT / "scripts/setup.py")], check=True)
    if args.docker:
        model = args.model or "qwen2.5:3b"
        subprocess.run(["docker", "compose", "--profile", "ai", "up", "-d", "ollama"], cwd=ROOT, check=True)
        subprocess.run(["docker", "compose", "--profile", "ai", "exec", "-T", "ollama", "ollama", "pull", model], cwd=ROOT, check=True)
        url = "http://ollama:11434"
    else:
        if sys.platform != "darwin":
            raise SystemExit("Use --docker on this platform. Host mode is configured for Docker Desktop on macOS.")
        start_host()
        installed = [m["name"] for m in host_ready().get("models", []) if "embed" not in m["name"].lower()]
        model = args.model or (installed[0] if installed else "qwen2.5:3b")
        if model not in installed:
            subprocess.run(["ollama", "pull", model], check=True)
        url = "http://host.docker.internal:11434"
    path = ROOT / ".env"
    settings = {"OLLAMA_URL": url, "OLLAMA_MODEL": model}
    lines = [line for line in path.read_text().splitlines() if line.split("=", 1)[0] not in settings]
    path.write_text("\n".join(lines) + "\n" + "\n".join(f"{k}={v}" for k, v in settings.items()) + "\n")
    subprocess.run(["docker", "compose", "up", "-d", "radar"], cwd=ROOT, check=True)
    print("Local model configured: " + model)
    print("Give draft-generation consent in My profile, save, then refresh your matches.")


if __name__ == "__main__":
    main()
