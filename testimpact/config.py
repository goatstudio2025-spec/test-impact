"""Чтение настроек impact из pyproject.toml.

Настройки читаются из ``[tool.impact]`` и работают как значения по умолчанию:
флаги командной строки их перекрывают.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = ["Config", "load_config"]


@dataclass(frozen=True)
class Config:
    """Настройки из ``[tool.impact]``."""

    base: str | None = None
    strict: bool = False
    fallback_all: bool = False
    mode: str | None = None
    no_cache: bool = False
    ignore: tuple[str, ...] = ()


def _load_toml(path: Path) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:  # Python < 3.11
        return {}
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, ValueError):
        return {}


def load_config(root: Path) -> Config:
    """Читает ``[tool.impact]`` из pyproject.toml в корне, если он есть."""
    path = root / "pyproject.toml"
    if not path.is_file():
        return Config()
    data = _load_toml(path)
    section = (data.get("tool") or {}).get("impact")
    if not isinstance(section, dict):
        return Config()

    ignore = section.get("ignore") or ()
    if isinstance(ignore, str):
        ignore = (ignore,)
    try:
        ignore = tuple(str(item) for item in ignore)
    except TypeError:
        ignore = ()

    mode = section.get("mode")
    if isinstance(mode, str) and mode in {"any", "all"}:
        pass
    else:
        mode = None

    return Config(
        base=str(section["base"]) if section.get("base") else None,
        strict=bool(section.get("strict", False)),
        fallback_all=bool(section.get("fallback_all", False)),
        mode=mode,
        no_cache=bool(section.get("no_cache", False)),
        ignore=ignore,
    )
