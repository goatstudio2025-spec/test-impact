"""Кэш разбора AST: переиспользование и инвалидация по mtime/size."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from testimpact.cache import Cache, CacheEntry, cache_path
from testimpact.index import build_index


def _project(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "core.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_core.py").write_text(
        "from pkg.core import f\n\n\ndef test_f():\n    assert f() == 1\n", encoding="utf-8"
    )
    return tmp_path


def test_cache_path_lives_in_git_dir(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    assert cache_path(tmp_path) == tmp_path / ".git" / "impact-cache.json"
    assert cache_path(tmp_path / "nope") is None


def test_second_build_uses_cache(tmp_path: Path) -> None:
    root = _project(tmp_path)

    first = Cache.load(root)
    build_index(root, cache=first)
    assert first.hits == 0
    assert first.misses == 3

    second = Cache.load(root)
    index = build_index(root, cache=second)

    assert second.hits == 3
    assert index.cache_hits == 3
    assert index.cache_misses == 0
    assert index.deps["tests.test_core"] == {"pkg.core", "pkg"}


def test_changed_file_invalidates_only_itself(tmp_path: Path) -> None:
    root = _project(tmp_path)
    build_index(root, cache=Cache.load(root))

    target = root / "pkg" / "core.py"
    target.write_text("def f():\n    return 2\n", encoding="utf-8")
    stat = target.stat()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000))

    cache = Cache.load(root)
    build_index(root, cache=cache)

    assert cache.hits == 2
    assert cache.misses == 1


def test_cache_is_written_and_pruned(tmp_path: Path) -> None:
    root = _project(tmp_path)
    build_index(root, cache=Cache.load(root))
    path = root / ".git" / "impact-cache.json"
    assert path.is_file()

    (root / "pkg" / "gone.py").write_text("X = 1\n", encoding="utf-8")
    build_index(root, cache=Cache.load(root))
    (root / "pkg" / "gone.py").unlink()
    cache = Cache.load(root)
    build_index(root, cache=cache)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert "pkg/gone.py" not in data["files"]
    assert data["version"] == 1


def test_broken_cache_file_is_ignored(tmp_path: Path) -> None:
    root = _project(tmp_path)
    path = root / ".git" / "impact-cache.json"
    path.write_text("{ not json", encoding="utf-8")

    cache = Cache.load(root)

    assert cache.entries == {}
    assert build_index(root, cache=cache).modules


def test_version_mismatch_drops_cache(tmp_path: Path) -> None:
    root = _project(tmp_path)
    path = root / ".git" / "impact-cache.json"
    path.write_text(json.dumps({"version": 999, "files": {"a.py": {}}}), encoding="utf-8")

    assert Cache.load(root).entries == {}


def test_entry_roundtrip(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    entry = CacheEntry(mtime_ns=1, size=2, defines=("f",), imports=(("pkg.core", ("f",)),))
    cache = Cache(path=cache_path(tmp_path), entries={"pkg/core.py": entry})
    cache.save()

    loaded = Cache.load(tmp_path)

    assert loaded.entries["pkg/core.py"].imports == (("pkg.core", ("f",)),)


@pytest.mark.parametrize("enabled", [True, False])
def test_disabled_cache_does_not_touch_disk(tmp_path: Path, enabled: bool) -> None:
    root = _project(tmp_path)

    build_index(root, cache=Cache.load(root, enabled=enabled))

    assert (root / ".git" / "impact-cache.json").is_file() is enabled
