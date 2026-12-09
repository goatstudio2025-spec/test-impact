"""Имена модулей: src-layout, namespace-пакеты, обычный пакет в корне."""

from __future__ import annotations

from pathlib import Path

from testimpact.index import build_index, module_name_for_path


def _write(root: Path, rel: str, body: str = "") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_src_layout_uses_package_chain(tmp_path: Path) -> None:
    _write(tmp_path, "src/pkg/__init__.py")
    _write(tmp_path, "src/pkg/core.py", "def add(a, b):\n    return a + b\n")
    _write(tmp_path, "src/pkg/sub/mod.py", "X = 1\n")

    index = build_index(tmp_path)

    assert set(index.modules) == {"pkg", "pkg.core", "pkg.sub.mod"}
    assert index.by_path["src/pkg/core.py"].name == "pkg.core"
    assert module_name_for_path(index, "src/pkg/core.py") == "pkg.core"


def test_src_layout_imports_resolve(tmp_path: Path) -> None:
    _write(tmp_path, "src/pkg/__init__.py")
    _write(tmp_path, "src/pkg/core.py", "def add(a, b):\n    return a + b\n")
    _write(tmp_path, "src/pkg/util.py", "from pkg.core import add\n")
    _write(tmp_path, "tests/test_util.py", "from pkg.util import add\n")

    index = build_index(tmp_path)

    assert index.deps["pkg.util"] == {"pkg.core", "pkg"}
    assert index.deps["tests.test_util"] == {"pkg.util", "pkg"}


def test_namespace_package_without_dunder_init(tmp_path: Path) -> None:
    _write(tmp_path, "src/pkg/core.py", "X = 1\n")
    _write(tmp_path, "src/pkg/util.py", "from pkg.core import X\n")

    index = build_index(tmp_path)

    # __init__.py нет — срезаем src по известному корню
    assert set(index.modules) == {"pkg.core", "pkg.util"}
    assert index.deps["pkg.util"] == {"pkg.core"}


def test_plain_package_in_root_stays_flat(tmp_path: Path) -> None:
    _write(tmp_path, "pkg/__init__.py")
    _write(tmp_path, "pkg/mod.py", "X = 1\n")

    index = build_index(tmp_path)

    assert set(index.modules) == {"pkg", "pkg.mod"}


def test_deleted_file_name_is_derived_from_path(tmp_path: Path) -> None:
    _write(tmp_path, "src/pkg/__init__.py")
    _write(tmp_path, "src/pkg/core.py", "X = 1\n")
    index = build_index(tmp_path)

    (tmp_path / "src" / "pkg" / "core.py").unlink()

    assert module_name_for_path(index, "src/pkg/core.py") == "pkg.core"


def test_duplicate_module_names_are_reported(tmp_path: Path) -> None:
    _write(tmp_path, "pkg/__init__.py")
    _write(tmp_path, "pkg/mod.py", "X = 1\n")
    _write(tmp_path, "src/pkg/mod.py", "Y = 2\n")

    index = build_index(tmp_path)

    assert "pkg.mod" in index.duplicates
    assert index.duplicates["pkg.mod"] == ["pkg/mod.py", "src/pkg/mod.py"]
