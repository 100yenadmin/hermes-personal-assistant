"""Every setting the desk hooks read at the top level is in the manifest, and "off" is understood however YAML reads it."""
from pathlib import Path
import re

import pytest
import yaml

from personal_assistant.desk_hooks import DeskHooks

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))["config_schema"]


def test_the_manifest_names_the_setting():
    read = set(re.findall(r'get_config\("(\w+)"', (ROOT / "personal_assistant/desk_hooks.py").read_text(encoding="utf-8")))
    assert {"desk_hooks", "desk"} <= read and read <= set(SCHEMA)
    assert SCHEMA["desk_hooks"]["default"] == "off" and "type" not in SCHEMA["desk_hooks"]


@pytest.mark.parametrize("written, mode", [("off", "off"), ('"off"', "off"), ("shadow", "shadow"), ("enforce", "enforce"), ("on", "off")])
def test_the_setting_as_yaml_reads_it(tmp_path, written, mode):
    config = yaml.safe_load(f"desk_hooks: {written}")
    assert DeskHooks(tmp_path, config.get).mode == mode
