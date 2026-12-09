"""Human-facing CLI strings.

English is the default so the public README matches real output; Russian is
available through ``--lang ru``, ``IMPACT_LANG=ru`` or ``[tool.impact] lang``.
"""

from __future__ import annotations

from typing import Any

__all__ = ["LANGS", "resolve_lang", "t"]

LANGS = ("en", "ru")

_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "header": "· base: {base} · tests: {selected} of {total} ({pct}% skipped)",
        "config": "  config {path} → running everything",
        "vanished": "  deleted modules: {paths}",
        "ignored": "  cannot affect tests: {paths}",
        "nothing": "  no impacted tests",
        "parse_errors": "  failed to parse: {paths}",
        "all": "· --all: {total} tests",
        "all_reason": "all tests (--all)",
        "fallback": "· nothing impacted, --fallback-all → all tests",
        "nothing_to_run": "impact: nothing to run (exit 0)",
        "command_missing": "impact: command not found: {command}",
        "module_missing": "impact: module {name} not found",
        "importers": "{name}: {count} importers",
    },
    "ru": {
        "header": "· база: {base} · тестов: {selected} из {total} ({pct}% пропущено)",
        "config": "  конфиг {path} → запускаем всё",
        "vanished": "  удалённые модули: {paths}",
        "ignored": "  не влияет на тесты: {paths}",
        "nothing": "  затронутых тестов нет",
        "parse_errors": "  не удалось разобрать: {paths}",
        "all": "· --all: {total} тестов",
        "all_reason": "все тесты (--all)",
        "fallback": "· затронутых нет, --fallback-all → все тесты",
        "nothing_to_run": "impact: запускать нечего (exit 0)",
        "command_missing": "impact: команда не найдена: {command}",
        "module_missing": "impact: модуль {name} не найден",
        "importers": "{name}: {count} импортёров",
    },
}


def resolve_lang(cli_value: str | None = None, config_value: str | None = None, env_value: str | None = None) -> str:
    """Pick the output language: CLI flag, then environment, then config."""
    for candidate in (cli_value, env_value, config_value):
        if candidate and candidate in LANGS:
            return candidate
    return "en"


def t(key: str, lang: str = "en", **fields: Any) -> str:
    """Format a message; falls back to English and then to the key itself."""
    table = _MESSAGES.get(lang) or _MESSAGES["en"]
    template = table.get(key) or _MESSAGES["en"].get(key) or key
    try:
        return template.format(**fields)
    except (KeyError, IndexError):
        return template
