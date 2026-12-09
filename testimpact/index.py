"""Индекс Python-модулей проекта и граф импортов между ними.

Строится без запуска кода: файлы читаются через ``ast``. Внешние пакеты
(pytest, requests, ...) в граф не попадают — только модули самого проекта.

Отдельно разбираются ре-экспорты: если ``pkg/__init__.py`` содержит
``from pkg.a import fa``, то ``from pkg import fa`` в тесте даёт зависимость
от ``pkg/a.py``, а не от всего пакета.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

__all__ = [
    "Index",
    "Module",
    "RawImport",
    "build_index",
    "is_ignored_path",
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
    return any(part in _IGNORED_DIRS or part.endswith(_IGNORED_SUFFIXES) for part in path.parts)


def is_ignored_path(path: str) -> bool:
    """Служебный путь: кэш, venv, сборка, скомпилированные файлы."""
    parts = PurePosixPath(path).parts
    if any(part in _IGNORED_DIRS or part.endswith(_IGNORED_SUFFIXES) for part in parts):
        return True
    return PurePosixPath(path).suffix in {".pyc", ".pyo", ".pyd"}


@dataclass(frozen=True)
class Module:
    """Python-модуль проекта."""

    name: str  # точечное имя от корня репозитория: "pkg.sub.mod"
    path: str  # путь от корня репозитория с posix-разделителями
    is_package: bool = False


@dataclass(frozen=True)
class RawImport:
    """Импорт до разрешения в модуль проекта."""

    base: str
    names: tuple[str, ...] = ()


@dataclass
class Index:
    """Результат сканирования: модули, пакеты, граф зависимостей и ре-экспорты."""

    root: Path
    modules: dict[str, Module] = field(default_factory=dict)
    packages: set[str] = field(default_factory=set)
    by_path: dict[str, Module] = field(default_factory=dict)
    deps: dict[str, set[str]] = field(default_factory=dict)
    exports: dict[tuple[str, str], str] = field(default_factory=dict)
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
    return _dotted(PurePosixPath(path)) or None


def _package_of(module: Module) -> str:
    if module.is_package:
        return module.name
    return module.name.rsplit(".", 1)[0] if "." in module.name else ""


def _top_level_names(tree: ast.Module) -> set[str]:
    """Имена, которые модуль определяет на верхнем уровне (для ре-экспорта)."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def _absolute_base(node: ast.ImportFrom, package: str) -> str:
    """Раскрывает ``from .sub import x`` в абсолютное имя пакета."""
    if not node.level:
        return node.module or ""
    parts = package.split(".") if package else []
    drop = node.level - 1
    if drop > 0:
        parts = parts[:-drop] if drop <= len(parts) else []
    if node.module:
        parts = [*parts, *node.module.split(".")]
    return ".".join(part for part in parts if part)


def _raw_imports(tree: ast.Module, package: str) -> list[RawImport]:
    found: list[RawImport] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(RawImport(alias.name))
        elif isinstance(node, ast.ImportFrom):
            base = _absolute_base(node, package)
            names = tuple(alias.name for alias in node.names if alias.name != "*")
            if base or names:
                found.append(RawImport(base, names))
    return found


def _resolve(raw: RawImport, index: Index) -> list[str]:
    """Строка импорта -> существующие модули/пакеты проекта."""
    hits: list[str] = []

    def add_prefixes(name: str) -> None:
        parts = name.split(".")
        for size in range(len(parts), 0, -1):
            candidate = ".".join(parts[:size])
            if candidate in index.modules or candidate in index.packages:
                if candidate not in hits:
                    hits.append(candidate)

    for name in raw.names:
        # from pkg.mod import thing  ->  pkg.mod.thing, если это подмодуль
        if raw.base and f"{raw.base}.{name}" in index.modules:
            add_prefixes(f"{raw.base}.{name}")
            continue
        # from pkg import thing, где pkg/__init__.py ре-экспортирует thing
        exported = index.exports.get((raw.base, name))
        if exported:
            add_prefixes(exported)
    if raw.base:
        add_prefixes(raw.base)
    return hits


def build_index(root: Path) -> Index:
    """Сканирует проект и строит индекс модулей вместе с графом импортов."""
    index = Index(root=root)
    trees: dict[str, ast.Module] = {}
    defined: dict[str, set[str]] = {}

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

        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=module.path)
        except (SyntaxError, OSError) as exc:
            index.parse_errors[module.path] = f"{type(exc).__name__}: {exc}"
            continue
        trees[module.name] = tree
        defined[module.name] = _top_level_names(tree)

    # Ре-экспорты: то, что __init__.py пакета импортирует из своих подмодулей.
    for package in index.packages:
        prefix = f"{package}."
        for child_name, names in defined.items():
            if child_name.startswith(prefix) and child_name.count(".") == package.count(".") + 1:
                for name in names:
                    index.exports.setdefault((package, name), child_name)

    for module in index.modules.values():
        tree = trees.get(module.name)
        if tree is None:
            index.deps[module.name] = set()
            continue
        edges: set[str] = set()
        for raw in _raw_imports(tree, _package_of(module)):
            for hit in _resolve(raw, index):
                if hit != module.name:
                    edges.add(hit)
        index.deps[module.name] = edges

    return index


def is_test_path(path: str) -> bool:
    """Похож ли путь на тестовый файл."""
    pure = PurePosixPath(path)
    if pure.suffix != ".py" or pure.name in {"__init__.py", "conftest.py"}:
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
