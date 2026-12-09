"""Отбор тестов, затронутых изменениями.

Идея: тест зависит от модуля, если от тестового модуля до изменённого есть
путь по графу импортов. Всё остальное считается незатронутым.
"""

from __future__ import annotations

import fnmatch
from collections import deque
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .cache import Cache
from .gitdiff import ChangedFile
from .index import Index, build_index, is_ignored_path, is_test_path, module_name_for_path, test_modules

__all__ = ["Classified", "Selection", "all_tests", "classify", "select"]

# Файлы, изменение которых может повлиять на любой тест.
_GLOBAL_CONFIG = {
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "tox.ini",
    "pytest.ini",
    "poetry.lock",
    "uv.lock",
    "Pipfile",
    "Pipfile.lock",
    "poetry.toml",
    "hatch.toml",
    "MANIFEST.in",
}
# Изменения, которые точно не влияют на тесты.
_IGNORED_SUFFIXES = {
    ".md",
    ".rst",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".ico",
    ".webp",
    ".pdf",
}


def _is_global_config(path: str) -> bool:
    pure = PurePosixPath(path)
    name = pure.name
    if name in _GLOBAL_CONFIG:
        return True
    if name.startswith("requirements") and name.endswith((".txt", ".in")):
        return True
    return pure.parts[:2] == (".github", "workflows")


def _is_docs(path: str) -> bool:
    pure = PurePosixPath(path)
    if pure.suffix.lower() in _IGNORED_SUFFIXES:
        return True
    return bool(pure.parts) and pure.parts[0] in {"docs", "doc", "examples", "assets"}


@dataclass
class Selection:
    """Результат отбора: какие тесты запускать и почему."""

    tests: list[str] = field(default_factory=list)
    total: int = 0
    reasons: dict[str, list[str]] = field(default_factory=dict)
    changed_modules: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    vanished: list[str] = field(default_factory=list)
    config_trigger: str | None = None
    parse_errors: dict[str, str] = field(default_factory=dict)

    @property
    def selected(self) -> int:
        return len(self.tests)

    @property
    def skipped(self) -> int:
        return self.total - len(self.tests)

    @property
    def reduction_pct(self) -> float:
        if not self.total:
            return 0.0
        return round(100.0 * self.skipped / self.total, 1)


@dataclass
class Classified:
    """Разбор диффа с точки зрения тестов."""

    modules: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    config_trigger: str | None = None
    conftest_dirs: list[str] = field(default_factory=list)
    vanished: list[str] = field(default_factory=list)


def _import_chain(index: Index, start: str, targets: set[str], *, strict: bool = False) -> list[str] | None:
    """Кратчайший путь по импортам от тестового модуля до затронутого.

    По умолчанию через ``__init__.py`` пакетов не идём: там обычно только
    ре-экспорты, и без этого любой модуль пакета «влияет» на весь пакет.
    С ``strict=True`` учитываем и такие связи.
    """
    parent: dict[str, str | None] = {start: None}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        if node in targets and node != start:
            chain: list[str] = []
            cursor: str | None = node
            while cursor is not None:
                module = index.modules.get(cursor)
                chain.append(module.path if module else cursor.replace(".", "/") + ".py")
                cursor = parent[cursor]
            return list(reversed(chain))
        module = index.modules.get(node)
        if module is not None and module.is_package and not strict:
            continue
        for dep in sorted(index.deps.get(node, ())):
            if dep not in parent:
                parent[dep] = node
                queue.append(dep)
    return None


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def classify(
    index: Index,
    changed: dict[str, ChangedFile],
    *,
    ignore: tuple[str, ...] = (),
) -> Classified:
    """Делит изменённые файлы на модули, конфиги, conftest и незначимые."""
    result = Classified()
    modules: set[str] = set()

    for path in sorted(changed):
        if is_ignored_path(path) or _matches(path, ignore):
            continue
        if _is_global_config(path):
            result.config_trigger = result.config_trigger or path
            continue
        pure = PurePosixPath(path)
        if pure.name == "conftest.py":
            # conftest влияет на все тесты своей директории и вложенных
            parent = str(pure.parent)
            result.conftest_dirs.append("" if parent == "." else parent)
            continue
        if _is_docs(path):
            result.ignored.append(path)
            continue
        if path in index.by_path:
            modules.add(index.by_path[path].name)
            continue
        name = module_name_for_path(index, path)
        if name and pure.suffix == ".py":
            # файла нет в индексе: удалён или добавлен только в диффе
            result.vanished.append(path)
        else:
            result.ignored.append(path)

    result.modules = sorted(modules)
    return result


def _conftest_for(test_path: str, conftest_dirs: list[str]) -> str | None:
    for parent in conftest_dirs:
        if parent == "":
            return "conftest.py"
        if test_path.startswith(parent + "/"):
            return f"{parent}/conftest.py"
    return None


def select(
    root,
    changed: dict[str, ChangedFile],
    *,
    index: Index | None = None,
    strict: bool = False,
    cache: Cache | None = None,
    mode: str = "any",
    ignore: tuple[str, ...] = (),
) -> Selection:
    """Отбирает тестовые файлы, затронутые изменениями ``changed``.

    ``mode="any"`` (по умолчанию) — тест нужен, если достижим хотя бы один
    изменённый модуль. ``mode="all"`` — только если достижимы все: так
    остаются тесты, которые покрывают изменение целиком.
    """
    index = index or build_index(root, cache=cache)
    tests = test_modules(index)
    info = classify(index, changed, ignore=ignore)
    changed_modules = set(info.modules)

    result = Selection(
        total=len(tests),
        changed_modules=info.modules,
        ignored=info.ignored,
        vanished=info.vanished,
        config_trigger=info.config_trigger,
        parse_errors=dict(index.parse_errors),
    )

    if info.config_trigger:
        result.tests = [module.path for module in tests]
        for module in tests:
            result.reasons[module.path] = [module.path, info.config_trigger]
        return result

    # Удалённые модули: тесты, которые на них ссылаются, ломаются.
    extra_targets: set[str] = set()
    vanished_reason: dict[str, str] = {}
    for path in info.vanished:
        name = module_name_for_path(index, path)
        if not name:
            continue
        for importer in index.importers_of_unresolved(name):
            extra_targets.add(importer)
            vanished_reason.setdefault(importer, path)

    targets = changed_modules | extra_targets
    changed_paths = {path for path in changed}

    for module in tests:
        if module.path in changed_paths:
            result.tests.append(module.path)
            result.reasons[module.path] = [module.path]
            continue
        conftest = _conftest_for(module.path, info.conftest_dirs)
        if conftest:
            result.tests.append(module.path)
            result.reasons[module.path] = [module.path, conftest]
            continue
        if module.name in extra_targets:
            result.tests.append(module.path)
            result.reasons[module.path] = [module.path, vanished_reason.get(module.name, "?")]
            continue
        if mode == "all" and len(changed_modules) > 1:
            chains = [_import_chain(index, module.name, {one}, strict=strict) for one in sorted(changed_modules)]
            if all(chain is not None for chain in chains):
                result.tests.append(module.path)
                result.reasons[module.path] = [part for chain in chains for part in (chain or [])]
            continue
        chain = _import_chain(index, module.name, targets, strict=strict)
        if chain is not None:
            result.tests.append(module.path)
            result.reasons[module.path] = chain
    return result


def all_tests(root, *, cache: Cache | None = None) -> list[str]:
    """Все тестовые файлы проекта."""
    index = build_index(root, cache=cache)
    return [module.path for module in test_modules(index) if is_test_path(module.path)]
