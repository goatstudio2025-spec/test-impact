"""Индекс Python-модулей проекта и граф импортов между ними.

Строится без запуска кода: файлы читаются через ``ast`` (и кэшируются между
запусками). Внешние пакеты (pytest, requests, ...) в граф не попадают — только
модули самого проекта.

Имя модуля считается по цепочке пакетов, а не по пути от корня: для
``src/pkg/core.py`` это ``pkg.core``, а не ``src.pkg.core``. Так работают
src-layout и namespace-пакеты.

Отдельно разбираются ре-экспорты: если ``pkg/__init__.py`` содержит
``from pkg.a import fa``, то ``from pkg import fa`` в тесте даёт зависимость
от ``pkg/a.py``, а не от всего пакета.
"""

from __future__ import annotations

import ast
import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .cache import Cache, CacheEntry

__all__ = [
    "Index",
    "Module",
    "RawImport",
    "build_index",
    "is_ignored_path",
    "iter_python_files",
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
# Каталоги-контейнеры, из которых пакеты кладут в sys.path (src-layout).
_SOURCE_DIRS = {"src", "lib", "libs", "source", "python"}


def _is_ignored(path: Path) -> bool:
    return any(part in _IGNORED_DIRS or part.endswith(_IGNORED_SUFFIXES) for part in path.parts)


def iter_python_files(root: Path) -> list[Path]:
    """Все .py проекта без захода в .git, venv, кэши и сборку."""
    found: list[Path] = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name in _IGNORED_DIRS or entry.name.endswith(_IGNORED_SUFFIXES):
                            continue
                        stack.append(Path(entry.path))
                    elif entry.name.endswith(".py"):
                        found.append(Path(entry.path))
        except OSError:
            continue
    return sorted(found)


def is_ignored_path(path: str) -> bool:
    """Служебный путь: кэш, venv, сборка, скомпилированные файлы."""
    parts = PurePosixPath(path).parts
    if any(part in _IGNORED_DIRS or part.endswith(_IGNORED_SUFFIXES) for part in parts):
        return True
    return PurePosixPath(path).suffix in {".pyc", ".pyo", ".pyd"}


@dataclass(frozen=True)
class Module:
    """Python-модуль проекта."""

    name: str  # импортируемое имя: "pkg.sub.mod"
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
    raw: dict[str, set[str]] = field(default_factory=dict)
    exports: dict[tuple[str, str], str] = field(default_factory=dict)
    duplicates: dict[str, list[str]] = field(default_factory=dict)
    parse_errors: dict[str, str] = field(default_factory=dict)
    cache_hits: int = 0
    cache_misses: int = 0

    def dependents(self, name: str) -> set[str]:
        """Модули, которые прямо импортируют ``name``."""
        return {mod for mod, edges in self.deps.items() if name in edges}

    def importers_of_unresolved(self, name: str) -> set[str]:
        """Модули, которые ссылаются на ``name``, но он не найден на диске.

        Нужно для удалённых файлов: самого модуля уже нет в индексе,
        зато его имя осталось в импортах тех, кто его использовал.
        """
        prefix = f"{name}."
        return {
            module
            for module, names in self.raw.items()
            if any(item == name or item.startswith(prefix) for item in names)
        }


def _importable_name(root: Path, rel: PurePosixPath, seen: dict[str, bool] | None = None) -> str:
    """Импортируемое имя модуля для пути внутри репозитория.

    Считается по цепочке каталогов с ``__init__.py``, поэтому src-layout
    (``src/pkg/core.py``) даёт ``pkg.core``. Если пакетов нет вовсе
    (namespace-пакеты), срезается типовой корень вроде ``src``.
    """
    parts = list(rel.with_suffix("").parts)
    if not parts:
        return ""
    is_init = parts[-1] == "__init__"
    cache: dict[str, bool] = {} if seen is None else seen

    def is_package_dir(prefix: list[str]) -> bool:
        key = "/".join(prefix)
        if key not in cache:
            cache[key] = (root.joinpath(*prefix) / "__init__.py").is_file()
        return cache[key]

    start = len(parts) - 1
    prefix = parts[:-1]
    while prefix and is_package_dir(prefix):
        start -= 1
        prefix = prefix[:-1]

    if start < len(parts) - 1 or is_init:
        name_parts = parts[start:]
        if name_parts and name_parts[-1] == "__init__":
            name_parts = name_parts[:-1]
        if name_parts:
            return ".".join(name_parts)

    if len(parts) > 1 and parts[0] in _SOURCE_DIRS:
        name_parts = parts[1:]
        if name_parts and name_parts[-1] == "__init__":
            name_parts = name_parts[:-1]
        if name_parts:
            return ".".join(name_parts)
    return ".".join(parts)


def module_name_for_path(index: Index, path: str) -> str | None:
    """Имя модуля для пути из диффа; работает и для уже удалённых файлов."""
    module = index.by_path.get(path)
    if module is not None:
        return module.name
    if not path.endswith(".py"):
        return None
    return _importable_name(index.root, PurePosixPath(path)) or None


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


def _candidates(raw: RawImport) -> set[str]:
    """Строки, которыми импорт может ссылаться на модуль проекта."""
    found: set[str] = set()
    for name in raw.names:
        found.add(f"{raw.base}.{name}" if raw.base else name)
    if raw.base:
        found.add(raw.base)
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


def build_index(root: Path, *, cache: Cache | None = None) -> Index:
    """Сканирует проект и строит индекс модулей вместе с графом импортов."""
    index = Index(root=root)
    raws: dict[str, list[RawImport]] = {}
    defined: dict[str, set[str]] = {}
    live: set[str] = set()

    files = iter_python_files(root)
    init_cache: dict[str, bool] = {}
    for path in files:
        rel = PurePosixPath(path.relative_to(root).as_posix())
        name = _importable_name(root, rel, init_cache)
        if not name:
            continue
        rel_str = rel.as_posix()
        live.add(rel_str)
        module = Module(name=name, path=rel_str, is_package=rel.name == "__init__.py")
        if name in index.modules:
            index.duplicates.setdefault(name, [index.modules[name].path]).append(rel_str)
            continue
        index.modules[name] = module
        index.by_path[module.path] = module
        if module.is_package:
            index.packages.add(name)

        entry: CacheEntry | None = None
        if cache is not None:
            try:
                stat = path.stat()
            except OSError:
                stat = None
            if stat is not None:
                entry = cache.get(rel_str, stat.st_mtime_ns, stat.st_size)

        if entry is not None:
            defined[name] = set(entry.defines)
            raws[name] = [RawImport(base, tuple(names)) for base, names in entry.imports]
            index.cache_hits += 1
            continue

        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=module.path)
        except (SyntaxError, OSError) as exc:
            index.parse_errors[module.path] = f"{type(exc).__name__}: {exc}"
            index.deps[name] = set()
            index.raw[name] = set()
            continue
        if cache is not None and entry is None:
            index.cache_misses += 1
        imports = _raw_imports(tree, _package_of(module))
        defined[name] = _top_level_names(tree)
        raws[name] = imports
        if cache is not None and cache.enabled:
            try:
                stat = path.stat()
            except OSError:
                stat = None
            if stat is not None:
                cache.put(
                    rel_str,
                    CacheEntry(
                        mtime_ns=stat.st_mtime_ns,
                        size=stat.st_size,
                        defines=tuple(sorted(defined[name])),
                        imports=tuple((raw.base, tuple(raw.names)) for raw in imports),
                    ),
                )

    # Ре-экспорты: то, что __init__.py пакета импортирует из своих подмодулей.
    for package in index.packages:
        prefix = f"{package}."
        for child_name, names in defined.items():
            if child_name.startswith(prefix) and child_name.count(".") == package.count(".") + 1:
                for name in names:
                    index.exports.setdefault((package, name), child_name)

    for module in index.modules.values():
        imports = raws.get(module.name)
        if imports is None:
            index.deps[module.name] = set()
            index.raw[module.name] = set()
            continue
        edges: set[str] = set()
        strings: set[str] = set()
        for raw in imports:
            strings |= _candidates(raw)
            for hit in _resolve(raw, index):
                if hit != module.name:
                    edges.add(hit)
        index.deps[module.name] = edges
        index.raw[module.name] = strings

    if cache is not None and cache.enabled:
        cache.save(live)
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
