"""Отбор тестов, затронутых изменениями.

Идея: тест зависит от модуля, если от тестового модуля до изменённого есть
путь по графу импортов. Всё остальное считается незатронутым.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import PurePosixPath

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


@dataclass
class Classified:
    """Разбор диффа с точки зрения тестов."""

    modules: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    config_trigger: str | None = None
    conftest_dirs: list[str] = field(default_factory=list)


def classify(index: Index, changed: dict[str, ChangedFile]) -> Classified:
    """Делит изменённые файлы на модули, конфиги, conftest и незначимые."""
    result = Classified()
    modules: set[str] = set()

    for path in sorted(changed):
        if is_ignored_path(path):
            continue
        if _is_global_config(path):
            result.config_trigger = result.config_trigger or path
            continue
        if PurePosixPath(path).name == "conftest.py":
            # conftest влияет на все тесты своей директории и вложенных
            parent = str(PurePosixPath(path).parent)
            if parent != ".":
                result.conftest_dirs.append(parent)
            continue
        if _is_docs(path):
            result.ignored.append(path)
            continue
        name = module_name_for_path(index, path)
        if name:
            modules.add(name)
        else:
            result.ignored.append(path)

    result.modules = sorted(modules)
    return result


def _conftest_for(test_path: str, conftest_dirs: list[str]) -> str | None:
    for parent in conftest_dirs:
        if test_path.startswith(parent + "/"):
            return f"{parent}/conftest.py"
    return None


def select(
    root,
    changed: dict[str, ChangedFile],
    *,
    index: Index | None = None,
    strict: bool = False,
) -> Selection:
    """Отбирает тестовые файлы, затронутые изменениями ``changed``."""
    index = index or build_index(root)
    tests = test_modules(index)
    info = classify(index, changed)
    changed_modules = set(info.modules)

    result = Selection(
        total=len(tests),
        changed_modules=info.modules,
        ignored=info.ignored,
        config_trigger=info.config_trigger,
        parse_errors=dict(index.parse_errors),
    )

    if info.config_trigger:
        result.tests = [module.path for module in tests]
        for module in tests:
            result.reasons[module.path] = [module.path, info.config_trigger]
        return result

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
        chain = _import_chain(index, module.name, changed_modules, strict=strict)
        if chain is not None:
            result.tests.append(module.path)
            result.reasons[module.path] = chain
    return result


def all_tests(root) -> list[str]:
    """Все тестовые файлы проекта."""
    return [module.path for module in test_modules(build_index(root)) if is_test_path(module.path)]
