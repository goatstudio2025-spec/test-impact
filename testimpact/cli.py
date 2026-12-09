"""Командная строка impact: отбор и запуск только затронутых тестов."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from .gitdiff import GitError, changed_files, guess_base, repo_root
from .index import build_index
from .select import Selection, all_tests, select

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


def _load(root: Path, base: str | None, *, untracked: bool, paths: list[str] | None) -> dict:
    return changed_files(root, base, paths=paths, include_untracked=untracked)


def _print_selection(selection: Selection, base: str | None, *, explain: bool) -> None:
    print(
        f"{_paint('impact', '1')} · база: {base or 'HEAD'} · "
        f"тестов: {selection.selected} из {selection.total} "
        f"({selection.reduction_pct}% пропущено)"
    )
    if selection.config_trigger:
        print(f"  конфиг {selection.config_trigger} → запускаем всё")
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
    if args.all:
        tests = all_tests(root)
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
        changed = _load(root, args.base, untracked=not args.no_untracked, paths=args.path or None)
    except GitError as exc:
        print(f"impact: git: {exc}", file=sys.stderr)
        return 2

    selection = select(root, changed, strict=args.strict)
    if not selection.tests and args.fallback_all:
        selection.tests = all_tests(root)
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
                    "ignored": selection.ignored,
                    "config_trigger": selection.config_trigger,
                    "reasons": selection.reasons,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if args.quiet:
            for path in selection.tests:
                print(path)
        else:
            _print_selection(selection, args.base, explain=args.explain)
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    root = _head(Path(args.root))
    command = args.command or [sys.executable, "-m", "pytest"]

    if args.all:
        tests = all_tests(root)
        print(f"{_paint('impact', '1')} · --all: {len(tests)} тестов", flush=True)
    else:
        try:
            changed = _load(root, args.base, untracked=not args.no_untracked, paths=args.path or None)
        except GitError as exc:
            print(f"impact: git: {exc}", file=sys.stderr)
            return 2
        selection = select(root, changed, strict=args.strict)
        tests = list(selection.tests)
        if not tests and args.fallback_all:
            tests = all_tests(root)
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
    index = build_index(root)
    name = args.module
    if name not in index.modules and name not in index.packages:
        print(f"impact: модуль {name} не найден", file=sys.stderr)
        return 1
    dependents = index.dependents(name)
    print(f"{name}: {len(dependents)} импортёров")
    for dependent in sorted(dependents, key=lambda item: index.modules[item].path):
        print(f"  {index.modules[dependent].path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="impact",
        description="Запускает только те тесты, которые затронуты изменением кода.",
    )
    parser.add_argument("--version", action="version", version=f"impact {__version__}")
    sub = parser.add_subparsers(dest="command_name", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--base", help="с чем сравнивать (по умолчанию origin/main, main, HEAD)")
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

    p_select = sub.add_parser("select", help="напечатать затронутые тестовые файлы")
    common(p_select)
    p_select.add_argument("--json", action="store_true", help="машиночитаемый вывод")
    p_select.add_argument("--quiet", action="store_true", help="только пути, по одному в строке")
    p_select.set_defaults(handler=_cmd_select)

    p_run = sub.add_parser("run", help="запустить затронутые тесты")
    common(p_run)
    p_run.add_argument("runner", nargs=argparse.REMAINDER, help="команда после --, например: -- pytest -q")
    p_run.set_defaults(handler=_cmd_run)

    p_who = sub.add_parser("who-imports", help="кто импортирует модуль")
    p_who.add_argument("module", help="точечное имя модуля, например pkg.cli")
    p_who.add_argument("--root", default=".")
    p_who.set_defaults(handler=_cmd_who_imports)

    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_io()
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "runner", None):
        runner = list(args.runner)
        if runner and runner[0] == "--":
            runner = runner[1:]
        args.command = runner or None
    return args.handler(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
