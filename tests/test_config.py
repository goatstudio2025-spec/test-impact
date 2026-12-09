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
