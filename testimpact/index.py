"""Индекс Python-модулей проекта и граф импортов между ними.

Строится без запуска кода: файлы читаются через ``ast``. Внешние пакеты
(pytest, requests, ...) в граф не попадают — только модули самого проекта.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

__all__ = [
    "Index",
    "Module",
    "build_index",
    "is_test_path",
    "module_name_for_path",
    "test_modules",
]

_IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "env",
    ".env",
    ".tox",
    ".nox",
    "build",
    "dist",
    "site-packages",
    "htmlcov",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".eggs",
}
_IGNORED_SUFFIXES = (".egg-info",)


def _is_ignored(path: Path) -> bool:
    for part in path.parts:
        if part in _IGNORED_DIRS or part.endswith(_IGNORED_SUFFIXES):
            return True
    return False


@dataclass(frozen=True)
class Module:
    """Python-модуль проекта."""

    name: str  # точечное имя от корня репозитория: "pkg.sub.mod"
    path: str  # путь от корня репозитория с posix-разделителями
    is_package: bool = False


@dataclass
class Index:
    """Результат сканирования: модули, пакеты и граф зависимостей."""

    root: Path
    modules: dict[str, Module] = field(default_factory=dict)  # имя -> модуль
    packages: set[str] = field(default_factory=set)  # точечные имена пакетов
    by_path: dict[str, Module] = field(default_factory=dict)  # путь -> модуль
    deps: dict[str, set[str]] = field(default_factory=dict)  # модуль -> на что ссылается
    parse_errors: dict[str, str] = field(default_factory=dict)

    def dependents(self, name: str) -> set[str]:
        """Модули, которые прямо импортируют ``name``."""
        return {mod for mod, edges in self.deps.items() if name in edges}


def _dotted(rel: PurePosixPath) -> str:
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def module_name_for_path(index: Index, path: str) -> str | None:
    """Имя модуля для пути из диффа; работает и для уже удалённых файлов."""
    module = index.by_path.get(path)
    if module is not None:
        return module.name
    if not path.endswith(".py"):
        return None
    guessed = _dotted(PurePosixPath(path))
    return guessed or None


def _collect_imports(tree: ast.AST) -> set[str]:
    """Сырые имена импортов из дерева; относительные импорты раскрываются частично."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:  # from . import x / from ..pkg import y
                continue  # без знания пакета точно не разрешить, пакеты обработаем ниже
            for alias in node.names:
                if alias.name == "*":
                    found.add(base)
                    continue
                found.add(f"{base}.{alias.name}" if base else alias.name)
                if base:
                    found.add(base)
    return {name for name in found if name}


def _collect_relative(tree: ast.AST, package: str) -> set[str]:
    """Относительные импорты: ``from . import cli`` внутри пакета ``pkg``."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            base_parts = package.split(".") if package else []
            # level=1 -> текущий пакет, level=2 -> на уровень выше
            drop = node.level - 1
            if drop > 0:
                base_parts = base_parts[:-drop] if drop <= len(base_parts) else []
            if node.module:
                base_parts = [*base_parts, *node.module.split(".")]
            base = ".".join(part for part in base_parts if part)
            for alias in node.names:
                if alias.name != "*":
                    found.add(f"{base}.{alias.name}" if base else alias.name)
            if base:
                found.add(base)
    return found


def _resolve(raw: str, index: Index) -> list[str]:
    """Превращает строку импорта в существующие модули и пакеты проекта."""
    parts = raw.split(".")
    hits: list[str] = []
    for size in range(len(parts), 0, -1):
        candidate = ".".join(parts[:size])
        if candidate in index.modules or candidate in index.packages:
            hits.append(candidate)
    return hits


def build_index(root: Path) -> Index:
    """Сканирует проект и строит индекс модулей вместе с графом импортов."""
    index = Index(root=root)

    files = sorted(p for p in root.rglob("*.py") if not _is_ignored(p.relative_to(root)))
    for path in files:
        rel = PurePosixPath(path.relative_to(root).as_posix())
        name = _dotted(rel)
        if not name:
            continue
        module = Module(name=name, path=rel.as_posix(), is_package=rel.name == "__init__.py")
        index.modules[name] = module
        index.by_path[module.path] = module
        if module.is_package:
            index.packages.add(name)

    for module in index.modules.values():
        path = root / module.path
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=module.path)
        except (SyntaxError, OSError) as exc:
            index.parse_errors[module.path] = f"{type(exc).__name__}: {exc}"
            index.deps[module.name] = set()
            continue

        package = module.name if module.is_package else module.name.rsplit(".", 1)[0] if "." in module.name else ""
        raw = _collect_imports(tree) | _collect_relative(tree, package)
        edges: set[str] = set()
        for name in raw:
            for hit in _resolve(name, index):
                if hit != module.name:
                    edges.add(hit)
        index.deps[module.name] = edges

    return index


def is_test_path(path: str) -> bool:
    """Похож ли путь на тестовый файл."""
    pure = PurePosixPath(path)
    if pure.suffix != ".py" or pure.name == "__init__.py":
        return False
    stem = pure.stem
    if stem.startswith("test_") or stem.endswith("_test"):
        return True
    return any(part in {"test", "tests", "testing"} for part in pure.parts[:-1])


def test_modules(index: Index) -> list[Module]:
    """Все тестовые модули проекта, отсортированные по пути."""
    return sorted(
        (module for module in index.modules.values() if is_test_path(module.path)),
        key=lambda module: module.path,
    )
