"""Local operator-managed workspaces, each with an isolated database and documents."""
import re
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from .engine import iso
from .models import Profile, Command
from .service import Radar
from .store import Store


class Users:
    def __init__(self, root):
        self.root = root

    def list(self):
        with self.root.store.connection() as db:
            profile = self.root.require(db, "profiles", "default")["profile"]
            stored = self.root.store.get(db, "settings", "users") or {"users": []}
            return [{"id": "default", "name": profile["name"], "is_test": False}, *stored["users"]]

    def get(self, user_id="default"):
        if user_id == "default":
            return self.root
        if not re.fullmatch(r"[a-f0-9]{32}", user_id) or not any(u["id"] == user_id for u in self.list()):
            raise HTTPException(404, "User workspace not found")
        return self._open(user_id)

    def _open(self, user_id):
        path = Path(self.root.store.path).parent / "users" / user_id / "radar.sqlite3"
        return Radar(Store(path), self.root.config)

    def create(self, profile, is_test=False):
        profile = Profile.model_validate(profile).model_dump()
        user_id = uuid4().hex
        radar = self._open(user_id)
        radar.command(Command(action="profile.update", data=profile))
        user = {"id": user_id, "name": profile["name"], "is_test": bool(is_test), "created_at": iso()}
        with self.root.store.connection() as db:
            row = self.root.store.get(db, "settings", "users") or {"users": []}
            row["users"].append(user)
            self.root.store.put(db, "settings", "users", row)
            self.root.log(db, "user.created", {"user_id": user_id, "is_test": bool(is_test)})
        return user


def split_run(users, run_id):
    if "--" not in run_id:
        return users.get(), run_id
    user_id, local_id = run_id.split("--", 1)
    return users.get(user_id), local_id


def scope_summary(result, user_id):
    if user_id != "default":
        result = {**result, "run_id": user_id + "--" + result["run_id"]}
    return {**result, "user_id": user_id}
