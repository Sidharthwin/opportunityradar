import json
import shutil
from pathlib import Path

import pytest

from radar.models import Command
from radar.service import Radar
from radar.store import Store


@pytest.fixture
def radar(tmp_path):
    config = tmp_path / "config"
    shutil.copytree(Path(__file__).resolve().parent.parent / "config", config)
    # Test fixtures must not depend on the operator's current live source settings.
    (config / "sources.json").write_text(json.dumps([{"id": "demo", "kind": "demo", "enabled": True, "credibility": 1.0}]))
    return Radar(Store(tmp_path / "radar.sqlite3"), config)


def command(radar, action, **data):
    return radar.command(Command(action=action, data=data))


def cycle(radar, key=None):
    run_id = radar.start(key)["run_id"]
    radar.discover(run_id)
    radar.evaluate_run(run_id)
    return radar.prepare_run(run_id)
