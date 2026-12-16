import datetime as dt
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


def fixed_trip(root):
    from personal_assistant.state import Ledger
    from personal_assistant.trips import import_trip

    ledger = Ledger(root)
    import_trip(ledger, "fixture", "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
                "UID:fixed-trip\r\nDTSTART;TZID=Asia/Seoul:20260906T130000\r\n"
                "SUMMARY:Meeting\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    return ledger


def test_base_environment(tmp_path):
    from icalendar import Calendar

    if os.environ.get("CI"):
        import ruamel.yaml  # noqa: F401  CI installs it (requirements.txt); this test must never skip there.
    else:
        pytest.importorskip("ruamel.yaml", reason="the Hermes base fallback needs ruamel.yaml")
    result = subprocess.run([sys.executable, "-c", """
import json, sys
from importlib.abc import MetaPathFinder
from pathlib import Path
from types import SimpleNamespace

class BlockExtras(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {"yaml", "icalendar", "jsonschema", "pytz"}:
            raise ImportError(fullname)

sys.meta_path.insert(0, BlockExtras())
sys.path.insert(0, "tests")
from test_gateway_state_unavailable import Context, load_plugin_entrypoint
from test_non_member_deps import fixed_trip
import personal_assistant
from personal_assistant.trips import export_trip
from personal_assistant.yaml_compat import safe_load

root = Path(sys.argv[1])
sys.modules["hermes_constants"] = SimpleNamespace(get_hermes_home=lambda: root)
ctx = Context()
load_plugin_entrypoint().register(ctx)
assert safe_load("enabled: true") == {"enabled": True}
assert safe_load("a: yes\\nb: on\\nc: 010\\nd: 1:30") == {"a": True, "b": True, "c": 8, "d": 90}
sys.stdout.buffer.write(Path(export_trip(fixed_trip(root), "fixture", root / "export")["calendar"]).read_bytes())
pa = ctx.tools["pa"]["handler"]
assert json.loads(pa({"operation": "contacts", "data": {"action": "dedupe",
    "path": "imports/contacts/input.csv", "name": "demo"}})) == {
    "error": "This Personal Assistant action needs the Python package jsonschema. "
    "Hermes installs it with its `mcp` or `all` extra; ask the person who runs Hermes to enable one of them."}
assert json.loads(pa({"operation": "status"}))["trip_count"] == 1
""", str(tmp_path)], cwd=ROOT, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode()
    assert result.stderr.count(b"jsonschema") == 1
    assert b"PA operation contacts rejected: MissingDependency" in result.stderr
    assert b"Traceback" not in result.stderr
    assert [str(event["UID"]) for event in Calendar.from_ical(result.stdout).walk("VEVENT")] == ["fixed-trip"]


def test_manifest_declares_no_dependencies():
    import yaml

    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert {"python_dependencies", "pip_dependencies"}.isdisjoint(manifest)


def test_vendored_icalendar_matches_wheel(tmp_path, monkeypatch):
    import icalendar
    from personal_assistant import trips

    if icalendar.__version__ != "6.3.2":
        pytest.skip("byte comparison requires the icalendar 6.3.2 wheel")
    ledger = fixed_trip(tmp_path)
    clock = Mock(wraps=dt.datetime)
    clock.now.return_value = dt.datetime(2026, 9, 1, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(trips, "dt", Mock(wraps=dt, datetime=clock))
    vendored = trips.export_trip(ledger, "fixture", tmp_path / "vendored")["calendar"]
    for name in ("Calendar", "Event", "Timezone"):
        monkeypatch.setattr(trips, name, getattr(icalendar, name))
    wheel = trips.export_trip(ledger, "fixture", tmp_path / "wheel")["calendar"]
    assert Path(vendored).read_bytes() == Path(wheel).read_bytes()
