"""Чтение настроек impact из pyproject.toml.

Настройки читаются из ``[tool.impact]`` и работают как значения по умолчанию:
флаги командной строки их перекрывают.

На Python 3.11+ используется стандартный ``tomllib``. На 3.9–3.10 его нет, а
тащить зависимость ради одной секции не хочется, поэтому там работает
упрощённый разбор: строки, булевы значения и массивы строк в одну строку —
ровно то, что описано в README.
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


def _parse_scalar(raw: str) -> object:
    """Значение из простого TOML: строка, bool, число или массив строк."""
    text = raw.strip()
    if text.startswith("[") and text.endswith("]"):
        body = text[1:-1].strip()
        if not body:
            return []
        return [_parse_scalar(part) for part in body.split(",")]
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        return text[1:-1]
    if text in {"true", "false"}:
        return text == "true"
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _read_section_fallback(path: Path) -> dict:
    """Упрощённое чтение ``[tool.impact]`` без tomllib (Python < 3.11)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}

    section: dict[str, object] = {}
    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            inside = stripped.replace(" ", "") == "[tool.impact]"
            continue
        if not inside or "=" not in stripped:
            continue
        key, _, raw = stripped.partition("=")
        section[key.strip()] = _parse_scalar(raw)
    return section


def _read_section(path: Path) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:
        return _read_section_fallback(path)

    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, ValueError):
        return {}
    section = (data.get("tool") or {}).get("impact")
    return section if isinstance(section, dict) else {}


def load_config(root: Path) -> Config:
    """Читает ``[tool.impact]`` из pyproject.toml в корне, если он есть."""
    path = root / "pyproject.toml"
    if not path.is_file():
        return Config()
    section = _read_section(path)
    if not section:
        return Config()

    ignore = section.get("ignore") or ()
    if isinstance(ignore, str):
        ignore = (ignore,)
    try:
        ignore = tuple(str(item) for item in ignore)
    except TypeError:
        ignore = ()

    mode = section.get("mode")
    if not isinstance(mode, str) or mode not in {"any", "all"}:
        mode = None

    return Config(
        base=str(section["base"]) if section.get("base") else None,
        strict=bool(section.get("strict", False)),
        fallback_all=bool(section.get("fallback_all", False)),
        mode=mode,
        no_cache=bool(section.get("no_cache", False)),
        ignore=ignore,
    )
