#!/usr/bin/env python3
import json
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read_env():
    return dict(line.split("=", 1) for line in (ROOT / ".env").read_text().splitlines()
                if line.strip() and not line.lstrip().startswith("#") and "=" in line)


def main():
    env_path = ROOT / ".env"
    if not env_path.exists():
        text = (ROOT / ".env.example").read_text()
        text = text.replace("replace-with-a-random-secret", secrets.token_urlsafe(36))
        text = text.replace("replace-with-a-different-random-secret", secrets.token_hex(32))
        env_path.write_text(text)
        env_path.chmod(0o600)
    env = read_env()
    if "N8N_PORT" not in env:
        with env_path.open("a") as file:
            file.write("\nN8N_PORT=5680\n")
        env = read_env()
    if not env.get("RADAR_UI_PASSWORD") or env["RADAR_UI_PASSWORD"].startswith("replace-with"):
        password = secrets.token_urlsafe(18)
        lines = [line for line in env_path.read_text().splitlines() if not line.startswith("RADAR_UI_PASSWORD=")]
        env_path.write_text("\n".join(lines) + "\nRADAR_UI_PASSWORD=" + password + "\n")
        env = read_env()
    if not env.get("RADAR_API_KEY") or "replace-with" in env["RADAR_API_KEY"]:
        raise SystemExit("Set a real RADAR_API_KEY in .env, or remove the unused template .env and rerun setup.")
    folder = ROOT / ".local"
    folder.mkdir(exist_ok=True, mode=0o700)
    login = folder / "ui-login.txt"
    login.write_text("OpportunityRadar local workspace\nURL: http://localhost:8000\nPassword: " + env["RADAR_UI_PASSWORD"] + "\n\nKeep this file private. To rotate the password, edit RADAR_UI_PASSWORD in .env and restart radar.\n")
    login.chmod(0o600)
    credentials = [{"id": "radarApiKey000001", "name": "OpportunityRadar API key", "type": "httpHeaderAuth",
                    "data": {"name": "X-Radar-Key", "value": env["RADAR_API_KEY"]}}]
    path = folder / "credentials.json"
    path.write_text(json.dumps(credentials, indent=2) + "\n")
    # The mounted credential file must be readable by n8n's container UID; parent folder is owner-only.
    path.chmod(0o644)
    print("Created/reused .env and local n8n credentials. Secrets are not printed.")
    print("Your app login is saved privately in .local/ui-login.txt")


if __name__ == "__main__":
    main()
