"""Кэш результатов разбора AST.

Разбор файлов через ``ast`` — самая дорогая часть `impact`. Результат зависит
только от содержимого файла, поэтому кэш хранит импорты и имена верхнего
уровня по ключу (mtime_ns, size). Файл кэша лежит в ``.git/``, чтобы не
попадать в коммиты и не требовать правок .gitignore.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["Cache", "CacheEntry", "cache_path"]

_VERSION = 1


@dataclass(frozen=True)
class CacheEntry:
    """Сохранённый результат разбора одного файла."""

    mtime_ns: int
    size: int
    defines: tuple[str, ...] = ()
    imports: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass
class Cache:
    """Загруженный кэш; ``path=None`` — кэш отключён."""

    path: Path | None = None
    entries: dict[str, CacheEntry] = field(default_factory=dict)
    hits: int = 0
    misses: int = 0

    @property
    def enabled(self) -> bool:
        return self.path is not None

    @classmethod
    def load(cls, root: Path, *, enabled: bool = True) -> Cache:
        path = cache_path(root) if enabled else None
        cache = cls(path=path)
        if path is None or not path.is_file():
            return cache
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cache
        if not isinstance(raw, dict) or raw.get("version") != _VERSION:
            return cache
        for rel, item in (raw.get("files") or {}).items():
            try:
                cache.entries[rel] = CacheEntry(
                    mtime_ns=int(item["mtime_ns"]),
                    size=int(item["size"]),
                    defines=tuple(item.get("defines") or ()),
                    imports=tuple((base, tuple(names)) for base, names in item.get("imports") or ()),
                )
            except (KeyError, TypeError, ValueError):
                continue
        return cache

    def get(self, rel: str, mtime_ns: int, size: int) -> CacheEntry | None:
        entry = self.entries.get(rel)
        if entry is not None and entry.mtime_ns == mtime_ns and entry.size == size:
            self.hits += 1
            return entry
        self.misses += 1
        return None

    def put(self, rel: str, entry: CacheEntry) -> None:
        self.entries[rel] = entry

    def save(self, live: set[str] | None = None) -> Path | None:
        if self.path is None:
            return None
        payload = {
            "version": _VERSION,
            "files": {
                rel: {
                    "mtime_ns": entry.mtime_ns,
                    "size": entry.size,
                    "defines": list(entry.defines),
                    "imports": [[base, list(names)] for base, names in entry.imports],
                }
                for rel, entry in self.entries.items()
                if live is None or rel in live
            },
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            return None
        return self.path


def cache_path(root: Path) -> Path | None:
    """Путь к файлу кэша: внутри .git, если проект под git."""
    git_dir = root / ".git"
    if git_dir.is_dir():
        return git_dir / "impact-cache.json"
    return None
