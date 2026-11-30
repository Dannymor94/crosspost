"""Read-only storage probe with synthetic capacity readings."""

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/storage_headroom.py"
SPEC = importlib.util.spec_from_file_location("storage_headroom", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
storage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(storage)


@pytest.mark.parametrize(
    "blocks,inodes,expected",
    [(100, 100, True), (99, 100, False), (100, 99, False)],
)
def test_reserved_bytes_and_inodes(tmp_path, monkeypatch, blocks, inodes, expected):
    monkeypatch.setattr(
        os,
        "statvfs",
        lambda _path: SimpleNamespace(f_bavail=blocks, f_frsize=4096, f_favail=inodes),
    )
    result = storage.check_directory(tmp_path, 409600, 100)
    assert result["ok"] is expected
    assert result["available_bytes"] == blocks * 4096
    assert list(tmp_path.iterdir()) == []


def test_missing_or_symlink_is_not_a_valid_volume(tmp_path):
    link = tmp_path / "link"
    link.symlink_to(tmp_path, target_is_directory=True)
    for path in (link, tmp_path / "missing"):
        with pytest.raises(ValueError):
            storage.check_directory(path, 1, 1)


def test_cli_checks_both_volumes_and_never_deletes(tmp_path, monkeypatch, capsys):
    import json

    runtime = tmp_path / "runtime"
    backups = tmp_path / "backups"
    runtime.mkdir()
    backups.mkdir()
    sentinel = backups / "keep"
    sentinel.write_text("unchanged")
    monkeypatch.setattr(
        os,
        "statvfs",
        lambda path: SimpleNamespace(
            f_bavail=100 if path == runtime else 1, f_frsize=4096, f_favail=100
        ),
    )
    assert (
        storage.main(
            [
                "--runtime",
                str(runtime),
                "--backups",
                str(backups),
                "--min-runtime-bytes",
                "409600",
                "--min-backup-bytes",
                "409600",
                "--min-inodes",
                "100",
            ]
        )
        == 1
    )
    result = json.loads(capsys.readouterr().out)
    assert result["runtime"]["ok"] and not result["backups"]["ok"]
    assert sentinel.read_text() == "unchanged"
