"""Настройки [tool.impact] и их приоритет над флагами CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from testimpact.cli import _apply_config, build_parser
from testimpact.config import load_config

PYPROJECT = """
[project]
name = "demo"

[tool.impact]
base = "origin/develop"
strict = true
fallback_all = true
mode = "all"
no_cache = true
ignore = ["gen/*", "*.pb.py"]
"""


@pytest.fixture
def configured(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    return tmp_path


def test_config_is_parsed(configured: Path) -> None:
    config = load_config(configured)

    assert config.base == "origin/develop"
    assert config.strict is True
    assert config.fallback_all is True
    assert config.mode == "all"
    assert config.no_cache is True
    assert config.ignore == ("gen/*", "*.pb.py")


def test_missing_section_gives_defaults(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")

    config = load_config(tmp_path)

    assert config.base is None
    assert config.strict is False
    assert config.ignore == ()


def test_broken_toml_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.impact\nbase=", encoding="utf-8")

    assert load_config(tmp_path).base is None


def test_unknown_mode_is_dropped(configured: Path) -> None:
    (configured / "pyproject.toml").write_text('[tool.impact]\nmode = "whatever"\n', encoding="utf-8")

    assert load_config(configured).mode is None


def test_cli_args_win_over_config(configured: Path) -> None:
    args = build_parser().parse_args(["select", "--root", str(configured), "--base", "origin/main"])

    _apply_config(args)

    assert args.base == "origin/main"  # флаг сильнее конфига
    assert args.strict is True  # из конфига
    assert args.mode == "all"
    assert args.no_cache is True
    assert "*.pb.py" in args.ignore


def test_config_applies_when_flags_absent(configured: Path) -> None:
    args = build_parser().parse_args(["select", "--root", str(configured)])

    _apply_config(args)

    assert args.base == "origin/develop"


def test_fallback_parser_reads_documented_subset(tmp_path: Path) -> None:
    """Резервный разбор (Python < 3.11) понимает то, что описано в README."""
    from testimpact.config import _read_section_fallback

    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\n\n'
        "[tool.impact]\n"
        'base = "origin/main"   \n'
        "strict = true\n"
        "no_cache = false\n"
        'ignore = ["gen/*", "*.pb.py"]\n'
        "\n[tool.other]\nbase = \"ignored\"\n",
        encoding="utf-8",
    )

    section = _read_section_fallback(tmp_path / "pyproject.toml")

    assert section["base"] == "origin/main"
    assert section["strict"] is True
    assert section["no_cache"] is False
    assert section["ignore"] == ["gen/*", "*.pb.py"]


def test_fallback_parser_ignores_other_sections(tmp_path: Path) -> None:
    from testimpact.config import _read_section_fallback

    (tmp_path / "pyproject.toml").write_text('[tool.other]\nbase = "nope"\n', encoding="utf-8")

    assert _read_section_fallback(tmp_path / "pyproject.toml") == {}


def test_config_survives_without_tomllib(configured: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """На 3.9/3.10 tomllib нет — конфиг должен читаться резервным путём."""
    import builtins

    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "tomllib":
            raise ModuleNotFoundError("no tomllib")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", fake_import)

    config = load_config(configured)

    assert config.base == "origin/develop"
    assert config.mode == "all"
    assert config.ignore == ("gen/*", "*.pb.py")


def test_lang_is_parsed(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[tool.impact]\nlang = "ru"\n', encoding="utf-8")

    assert load_config(tmp_path).lang == "ru"


def test_unknown_lang_is_dropped(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[tool.impact]\nlang = "klingon"\n', encoding="utf-8")

    assert load_config(tmp_path).lang is None
