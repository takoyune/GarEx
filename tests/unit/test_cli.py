import json
import os
import subprocess
import sys
from pathlib import Path

import garex

SRC_DIR = str(Path(__file__).resolve().parents[2] / "src")


def test_cli_version_flag():
    env = dict(os.environ, PYTHONPATH=SRC_DIR)
    result = subprocess.run(
        [sys.executable, "-m", "garex", "--version"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0
    assert f"garex {garex.__version__}" in result.stdout


def test_cli_help_flag():
    env = dict(os.environ, PYTHONPATH=SRC_DIR)
    result = subprocess.run(
        [sys.executable, "-m", "garex", "--help"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0
    assert "Visual novel archive browser" in result.stdout


def test_cli_formats_json():
    env = dict(os.environ, PYTHONPATH=SRC_DIR)
    result = subprocess.run(
        [sys.executable, "-m", "garex", "formats", "--backend", "native", "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert isinstance(data, list)
    assert len(data) > 0
    keys = [(item["kind"], item["tag"]) for item in data]
    assert "XP3" in {tag for _kind, tag in keys}
    assert len(keys) == len(set(keys))


def test_cli_probe_and_list_json(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "hi.txt").write_bytes(b"hello cli json")
    arc_path = tmp_path / "sample.xp3"
    with garex.create_archive(arc_path, src, format="XP3", backend="native"):
        pass

    env = dict(os.environ, PYTHONPATH=SRC_DIR)
    probe_res = subprocess.run(
        [sys.executable, "-m", "garex", "probe", str(arc_path), "--backend", "native", "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert probe_res.returncode == 0
    probe_data = json.loads(probe_res.stdout)
    assert probe_data["recognized"] is True
    assert probe_data["format"] == "XP3"
    assert probe_data["backend"] == "native"

    list_res = subprocess.run(
        [sys.executable, "-m", "garex", "list", str(arc_path), "--backend", "native", "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert list_res.returncode == 0
    list_data = json.loads(list_res.stdout)
    assert list_data["format"] == "XP3"
    assert list_data["count"] == 1
    assert list_data["entries"][0]["name"] == "hi.txt"


def test_cli_json_error_output(tmp_path: Path):
    missing = tmp_path / "does_not_exist.xp3"
    env = dict(os.environ, PYTHONPATH=SRC_DIR)
    res = subprocess.run(
        [sys.executable, "-m", "garex", "probe", str(missing), "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode == 1
    err = json.loads(res.stderr)
    assert err["error"] is True
    assert "error_code" in err
    assert "message" in err
    assert "hint" in err
