"""Командная строка impact: отбор и запуск только затронутых тестов."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from .cache import Cache
from .config import Config, load_config
from .gitdiff import GitError, changed_files, repo_root
from .index import Index, build_index, is_test_path, test_modules
from .select import Selection, select

__all__ = ["build_parser", "main"]

_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _setup_io() -> None:
    """UTF-8 на выводе: иначе Windows-консоль с cp1252 падает на кириллице."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        encoding = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if encoding in {"utf8", "utf_8"}:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):  # поток уже закрыт или не TextIOWrapper
            pass


def _paint(text: str, code: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if _COLOR else text


def _head(root: Path) -> Path:
    try:
        return repo_root(root)
    except GitError:
        return root.resolve()


def _index_for(root: Path, args: argparse.Namespace) -> Index:
    cache = Cache.load(root, enabled=not args.no_cache)
    return build_index(root, cache=cache)


def _all_tests(index: Index) -> list[str]:
    return [module.path for module in test_modules(index) if is_test_path(module.path)]


def _print_selection(selection: Selection, base: str | None, *, explain: bool) -> None:
    print(
        f"{_paint('impact', '1')} · база: {base or 'HEAD'} · "
        f"тестов: {selection.selected} из {selection.total} "
        f"({selection.reduction_pct}% пропущено)"
    )
    if selection.config_trigger:
        print(f"  конфиг {selection.config_trigger} → запускаем всё")
    if selection.vanished:
        print(f"  удалённые модули: {', '.join(selection.vanished)}")
    if selection.ignored:
        shown = ", ".join(selection.ignored[:5])
        if len(selection.ignored) > 5:
            shown += f" и ещё {len(selection.ignored) - 5}"
        print(f"  не влияет на тесты: {shown}")
    if not selection.tests:
        print("  затронутых тестов нет")
    for path in selection.tests:
        print(f"  {path}")
        chain = selection.reasons.get(path) or []
        if explain and len(chain) > 1:
            print("    " + " → ".join(chain))
    if selection.parse_errors:
        print(f"  не удалось разобрать: {', '.join(sorted(selection.parse_errors))}")


def _cmd_select(args: argparse.Namespace) -> int:
    root = _head(Path(args.root))
    index = _index_for(root, args)

    if args.all:
        tests = _all_tests(index)
        payload = {"tests": tests, "total": len(tests), "base": None, "reason": "все тесты (--all)"}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        elif args.quiet:
            for path in tests:
                print(path)
        else:
            print(f"{_paint('impact', '1')} · --all: {len(tests)} тестов")
            for path in tests:
                print(f"  {path}")
        return 0

    try:
        changed = changed_files(root, args.base, paths=args.path or None, include_untracked=not args.no_untracked)
    except GitError as exc:
        print(f"impact: git: {exc}", file=sys.stderr)
        return 2

    selection = select(root, changed, index=index, strict=args.strict, mode=args.mode or "any", ignore=args.ignore)
    if not selection.tests and args.fallback_all:
        selection.tests = _all_tests(index)
        selection.reasons = {path: [path] for path in selection.tests}

    if args.json:
        print(
            json.dumps(
                {
                    "base": args.base or "HEAD",
                    "tests": selection.tests,
                    "total": selection.total,
                    "selected": selection.selected,
                    "skipped": selection.skipped,
                    "changed_modules": selection.changed_modules,
                    "vanished": selection.vanished,
                    "ignored": selection.ignored,
                    "config_trigger": selection.config_trigger,
                    "mode": args.mode or "any",
                    "reasons": selection.reasons,
                    "cache": {"hits": index.cache_hits, "misses": index.cache_misses},
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.quiet:
        for path in selection.tests:
            print(path)
    else:
        _print_selection(selection, args.base, explain=args.explain)
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    root = _head(Path(args.root))
    command = args.command or [sys.executable, "-m", "pytest"]
    index = _index_for(root, args)

    if args.all:
        tests = _all_tests(index)
        print(f"{_paint('impact', '1')} · --all: {len(tests)} тестов", flush=True)
    else:
        try:
            changed = changed_files(root, args.base, paths=args.path or None, include_untracked=not args.no_untracked)
        except GitError as exc:
            print(f"impact: git: {exc}", file=sys.stderr)
            return 2
        selection = select(root, changed, index=index, strict=args.strict, mode=args.mode or "any", ignore=args.ignore)
        tests = list(selection.tests)
        if not tests and args.fallback_all:
            tests = _all_tests(index)
            print(f"{_paint('impact', '1')} · затронутых нет, --fallback-all → все тесты", flush=True)
        _print_selection(selection, args.base, explain=args.explain)
        if not tests:
            print("impact: запускать нечего (exit 0)")
            return 0

    argv = [*command, *tests]
    print(f"impact: {' '.join(argv)}", flush=True)
    try:
        return subprocess.call(argv, cwd=str(root))
    except FileNotFoundError:
        print(f"impact: команда не найдена: {command[0]}", file=sys.stderr)
        return 127


def _cmd_who_imports(args: argparse.Namespace) -> int:
    root = _head(Path(args.root))
    index = _index_for(root, args)
    name = args.module
    if name not in index.modules and name not in index.packages:
        print(f"impact: модуль {name} не найден", file=sys.stderr)
        return 1
    dependents = index.dependents(name)
    print(f"{name}: {len(dependents)} импортёров")
    for dependent in sorted(dependents, key=lambda item: index.modules[item].path):
        print(f"  {index.modules[dependent].path}")
    return 0


def _add_common(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--base", help="с чем сравнивать (по умолчанию из [tool.impact] или origin/main, main, HEAD)")
    sp.add_argument("--root", default=".", help="корень проекта (по умолчанию — корень git)")
    sp.add_argument("--path", action="append", help="ограничить дифф путём (можно несколько)")
    sp.add_argument("--all", action="store_true", help="все тесты, без анализа")
    sp.add_argument("--no-untracked", action="store_true", help="не учитывать новые неотслеживаемые файлы")
    sp.add_argument("--fallback-all", action="store_true", help="если затронутых нет, запустить все")
    sp.add_argument("--explain", action="store_true", help="показать цепочку импортов")
    sp.add_argument(
        "--strict",
        action="store_true",
        help="идти по ре-экспортам через __init__.py (больше тестов, меньше риска пропустить)",
    )
    sp.add_argument(
        "--mode",
        choices=("any", "all"),
        help="any: хватает одного изменённого модуля; all: тест должен покрывать все",
    )
    sp.add_argument("--no-cache", action="store_true", help="не читать и не писать кэш разбора")
    sp.add_argument(
        "--ignore",
        action="append",
        help="glob-шаблон файлов, которые не влияют на тесты (можно несколько)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="impact",
        description="Запускает только те тесты, которые затронуты изменением кода.",
    )
    parser.add_argument("--version", action="version", version=f"impact {__version__}")
    sub = parser.add_subparsers(dest="command_name", required=True)

    p_select = sub.add_parser("select", help="напечатать затронутые тестовые файлы")
    _add_common(p_select)
    p_select.add_argument("--json", action="store_true", help="машиночитаемый вывод")
    p_select.add_argument("--quiet", action="store_true", help="только пути, по одному в строке")
    p_select.set_defaults(handler=_cmd_select)

    p_run = sub.add_parser("run", help="запустить затронутые тесты")
    _add_common(p_run)
    p_run.add_argument("runner", nargs=argparse.REMAINDER, help="команда после --, например: -- pytest -q")
    p_run.set_defaults(handler=_cmd_run)

    p_who = sub.add_parser("who-imports", help="кто импортирует модуль")
    p_who.add_argument("module", help="точечное имя модуля, например pkg.cli")
    p_who.add_argument("--root", default=".")
    p_who.add_argument("--no-cache", action="store_true")
    p_who.set_defaults(handler=_cmd_who_imports)

    return parser


def _apply_config(args: argparse.Namespace) -> None:
    """Достраивает аргументы значениями из [tool.impact]."""
    config: Config = load_config(_head(Path(args.root)))
    if getattr(args, "base", None) is None:
        args.base = config.base
    args.strict = bool(getattr(args, "strict", False)) or config.strict
    args.fallback_all = bool(getattr(args, "fallback_all", False)) or config.fallback_all
    args.no_cache = bool(getattr(args, "no_cache", False)) or config.no_cache
    args.mode = getattr(args, "mode", None) or config.mode
    args.ignore = tuple(getattr(args, "ignore", None) or ()) + config.ignore


def main(argv: list[str] | None = None) -> int:
    _setup_io()
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "runner", None):
        runner = list(args.runner)
        if runner and runner[0] == "--":
            runner = runner[1:]
        args.command = runner or None
    _apply_config(args)
    return args.handler(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
