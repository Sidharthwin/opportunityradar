#!/usr/bin/env python3
"""Provision local services, import workflows once, and publish authenticated triggers."""
import argparse
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from setup import read_env
from enable_ai import start_host

ROOT = Path(__file__).resolve().parent.parent


def compose(*args):
    subprocess.run(["docker", "compose", *args], cwd=ROOT, check=True)


def wait(url, seconds=180):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(2)
    raise SystemExit("Service did not become healthy: " + url + ". Inspect docker compose logs.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reimport", action="store_true", help="Replace the four packaged workflows with their bundled versions")
    args = parser.parse_args()
    subprocess.run([sys.executable, str(ROOT / "scripts/setup.py")], check=True)
    subprocess.run([sys.executable, str(ROOT / "scripts/build_frontend.py")], check=True)
    port = read_env().get("N8N_PORT", "5680")
    if "host.docker.internal" in read_env().get("OLLAMA_URL", "") and sys.platform == "darwin":
        start_host()
    subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    marker = ROOT / ".local/initialized"
    compose("up", "-d", "--build", "radar")
    wait("http://127.0.0.1:8000/health")
    if not marker.exists() or args.reimport:
        # n8n CLI changes to SQLite must happen while the server is stopped.
        compose("stop", "n8n")
        compose("run", "--rm", "--no-deps", "n8n", "import:credentials", "--input=/bootstrap/credentials.json")
        compose("run", "--rm", "--no-deps", "n8n", "import:workflow", "--separate", "--input=/workflows")
        for wid in ("radarErrors00001", "radarDiscover001", "radarRemind00001", "radarCommand001"):
            compose("run", "--rm", "--no-deps", "n8n", "publish:workflow", "--id=" + wid)
        marker.write_text("Workflows imported and published. Use --reimport to restore bundled versions.\n")
    compose("up", "-d", "n8n")
    wait(f"http://127.0.0.1:{port}/healthz")
    print(f"\nReady: App http://localhost:8000 | n8n http://localhost:{port} | API docs http://localhost:8000/docs")
    print("App password: .local/ui-login.txt")
    print("Create your local n8n owner account on first visit. Run: python3 scripts/demo.py")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Startup step failed ({exc.returncode}). Start Docker Desktop and inspect the command output above.")
