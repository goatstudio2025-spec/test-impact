"""Read impact settings from pyproject.toml.

Settings come from ``[tool.impact]`` and act as defaults: command-line flags
win over them.

On Python 3.11+ the standard ``tomllib`` is used. There is none on 3.9–3.10,
and pulling a dependency in for a single section is not worth it, so a small
parser handles the documented subset there: strings, booleans and single-line
arrays of strings.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = ["Config", "load_config"]

LANGS = ("en", "ru")


@dataclass(frozen=True)
class Config:
    """Settings from ``[tool.impact]``."""

    base: str | None = None
    strict: bool = False
    fallback_all: bool = False
    mode: str | None = None
    no_cache: bool = False
    ignore: tuple[str, ...] = ()
    lang: str | None = None


def _parse_scalar(raw: str) -> object:
    """A value from simple TOML: string, bool, number or array of strings."""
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
    """Read ``[tool.impact]`` without tomllib (Python < 3.11)."""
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
    """Read ``[tool.impact]`` from pyproject.toml in the project root."""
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

    lang = section.get("lang")
    if not isinstance(lang, str) or lang not in LANGS:
        lang = None

    return Config(
        base=str(section["base"]) if section.get("base") else None,
        strict=bool(section.get("strict", False)),
        fallback_all=bool(section.get("fallback_all", False)),
        mode=mode,
        no_cache=bool(section.get("no_cache", False)),
        ignore=ignore,
        lang=lang,
    )
