"""Тесты CLI: реальные вызовы через main() без сети и без git там, где можно."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from testimpact.cli import main


def test_select_all_lists_test_files(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["select", "--all", "--root", str(project)]) == 0

    out = capsys.readouterr().out
    assert "tests/test_core.py" in out
    assert "tests/conftest.py" not in out


def test_select_json_is_machine_readable(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["select", "--all", "--root", str(project), "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == 4
    assert "tests/test_cli.py" in payload["tests"]


def test_select_quiet_prints_paths_only(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["select", "--all", "--root", str(project), "--quiet"]) == 0

    lines = capsys.readouterr().out.strip().splitlines()
    assert all(line.endswith(".py") for line in lines)


def test_who_imports_unknown_module(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["who-imports", "pkg.nope", "--root", str(project)]) == 1
    assert "not found" in capsys.readouterr().err


def test_who_imports_lists_dependents(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["who-imports", "pkg.core", "--root", str(project)]) == 0

    out = capsys.readouterr().out
    assert "pkg/util.py" in out
    assert "tests/test_core.py" in out


def test_output_survives_cp1252_stdout(project: Path) -> None:
    """Windows-консоль с cp1252 не должна ронять русский вывод."""
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict", write_through=True)
    original = sys.stdout
    sys.stdout = stream
    try:
        code = main(["select", "--all", "--root", str(project)])
        stream.flush()
    finally:
        sys.stdout = original

    assert code == 0
    assert "tests/test_core.py" in buffer.getvalue().decode("utf-8", "replace")


def test_english_is_default(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["select", "--all", "--root", str(project)]) == 0

    assert "--all: 4 tests" in capsys.readouterr().out


def test_lang_flag_switches_to_russian(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["select", "--all", "--root", str(project), "--lang", "ru"]) == 0

    assert "--all: 4 тестов" in capsys.readouterr().out


def test_lang_from_environment(project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMPACT_LANG", "ru")

    assert main(["select", "--all", "--root", str(project)]) == 0

    assert "тестов" in capsys.readouterr().out


def test_lang_from_config(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (project / "pyproject.toml").write_text('[tool.impact]\nlang = "ru"\n', encoding="utf-8")

    assert main(["select", "--all", "--root", str(project)]) == 0

    assert "тестов" in capsys.readouterr().out


def test_unknown_lang_in_config_falls_back_to_english(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "pyproject.toml").write_text('[tool.impact]\nlang = "de"\n', encoding="utf-8")

    assert main(["select", "--all", "--root", str(project)]) == 0

    assert "tests" in capsys.readouterr().out
