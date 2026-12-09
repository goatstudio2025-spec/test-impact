from __future__ import annotations

from pathlib import Path

import pytest

from testimpact.gitdiff import ChangedFile
from testimpact.index import build_index, is_test_path, module_name_for_path
from testimpact.index import test_modules as index_test_modules
from testimpact.select import all_tests, select


def _changed(*paths: str) -> dict[str, ChangedFile]:
    return {path: ChangedFile(path=path, added=[(1, 1)]) for path in paths}


def test_index_finds_modules_and_packages(project: Path) -> None:
    index = build_index(project)

    assert {"pkg", "pkg.core", "pkg.cli", "tests.test_core"} <= set(index.modules)
    assert "pkg" in index.packages
    assert index.by_path["pkg/cli.py"].name == "pkg.cli"
    assert not index.parse_errors


def test_index_follows_transitive_imports(project: Path) -> None:
    index = build_index(project)

    assert index.deps["pkg.cli"] == {"pkg.util", "pkg"}
    assert index.deps["pkg.util"] == {"pkg.core", "pkg"}
    assert index.deps["tests.test_core"] == {"pkg.core", "pkg"}


def test_dependents_are_direct_only(project: Path) -> None:
    index = build_index(project)

    assert index.dependents("pkg.core") == {"pkg.util", "tests.test_core"}


def test_test_detection() -> None:
    assert is_test_path("tests/test_core.py")
    assert is_test_path("pkg/core_test.py")
    assert is_test_path("test/e2e_flow.py")
    assert not is_test_path("pkg/core.py")
    assert not is_test_path("tests/__init__.py")
    assert not is_test_path("tests/conftest.py")


def test_core_change_reaches_transitive_test(project: Path) -> None:
    selection = select(project, _changed("pkg/core.py"))

    # core -> util -> cli -> test_cli, плюс прямой импорт в test_core
    assert selection.tests == ["tests/test_cli.py", "tests/test_core.py"]
    assert selection.total == 4
    assert selection.skipped == 2
    assert selection.reasons["tests/test_cli.py"] == [
        "tests/test_cli.py",
        "pkg/cli.py",
        "pkg/util.py",
        "pkg/core.py",
    ]


def test_unrelated_change_selects_nothing(project: Path) -> None:
    selection = select(project, _changed("pkg/other.py"))

    assert selection.tests == ["tests/test_other.py"]


def test_docs_change_is_ignored(project: Path) -> None:
    selection = select(project, _changed("README.md", "docs/guide.md"))

    assert selection.tests == []
    assert "README.md" in selection.ignored


def test_config_change_runs_everything(project: Path) -> None:
    selection = select(project, _changed("pyproject.toml"))

    assert selection.config_trigger == "pyproject.toml"
    assert selection.selected == selection.total == 4


def test_conftest_change_runs_directory_tests(project: Path) -> None:
    selection = select(project, _changed("tests/conftest.py"))

    assert selection.tests == [
        "tests/test_cli.py",
        "tests/test_core.py",
        "tests/test_other.py",
        "tests/test_pure.py",
    ]


def test_new_test_file_is_selected(project: Path) -> None:
    (project / "tests" / "test_new.py").write_text("def test_x():\n    assert 1\n", encoding="utf-8")

    selection = select(project, _changed("tests/test_new.py"))

    assert selection.tests == ["tests/test_new.py"]


def test_deleted_module_still_maps_to_module_name(project: Path) -> None:
    index = build_index(project)
    deleted = ChangedFile(path="pkg/other.py", deleted=True)

    selection = select(project, {"pkg/other.py": deleted}, index=index)

    assert module_name_for_path(index, "pkg/other.py") == "pkg.other"
    assert selection.tests == ["tests/test_other.py"]


def test_all_tests_helper(project: Path) -> None:
    index = build_index(project)

    assert [module.path for module in index_test_modules(index)] == all_tests(project)
    assert len(all_tests(project)) == 4


def _write(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


@pytest.fixture
def reexport_project(tmp_path: Path) -> Path:
    """Пакет, который ре-экспортирует функцию из подмодуля."""
    _write(tmp_path, "pkg/__init__.py", "from pkg.a import fa\n")
    _write(tmp_path, "pkg/a.py", "def fa():\n    return 1\n")
    _write(tmp_path, "pkg/b.py", "def fb():\n    return 2\n")
    _write(tmp_path, "tests/test_reexport.py", "from pkg import fa\n\n\ndef test_fa():\n    assert fa() == 1\n")
    _write(tmp_path, "tests/test_package_only.py", "import pkg\n\n\ndef test_mod():\n    assert pkg\n")
    _write(tmp_path, "tests/test_b.py", "from pkg.b import fb\n\n\ndef test_fb():\n    assert fb() == 2\n")
    return tmp_path


def test_reexport_resolves_to_submodule(reexport_project: Path) -> None:
    selection = select(reexport_project, _changed("pkg/a.py"))

    assert selection.tests == ["tests/test_reexport.py"]


def test_import_of_package_alone_is_not_strict(reexport_project: Path) -> None:
    # test_package_only импортирует только пакет: без --strict такая связь не тянется
    selection = select(reexport_project, _changed("pkg/a.py"))
    assert "tests/test_package_only.py" not in selection.tests

    strict = select(reexport_project, _changed("pkg/a.py"), strict=True)
    assert "tests/test_package_only.py" in strict.tests


def test_unrelated_submodule_not_selected(reexport_project: Path) -> None:
    selection = select(reexport_project, _changed("pkg/b.py"))

    assert selection.tests == ["tests/test_b.py"]


def test_root_conftest_runs_everything(project: Path) -> None:
    (project / "conftest.py").write_text("import pytest\n", encoding="utf-8")

    selection = select(project, _changed("conftest.py"))

    assert selection.selected == selection.total == 4
    assert selection.reasons["tests/test_pure.py"] == ["tests/test_pure.py", "conftest.py"]


def test_deleted_module_selects_its_importers(project: Path) -> None:
    (project / "pkg" / "util.py").unlink()
    changed = {"pkg/util.py": ChangedFile(path="pkg/util.py", deleted=True)}

    selection = select(project, changed)

    # pkg/util.py импортирует pkg/cli.py, а он — tests/test_cli.py
    assert selection.tests == ["tests/test_cli.py"]
    assert selection.vanished == ["pkg/util.py"]


def test_deleted_unknown_module_selects_nothing_extra(project: Path) -> None:
    changed = {"pkg/never_existed.py": ChangedFile(path="pkg/never_existed.py", deleted=True)}

    selection = select(project, changed)

    assert selection.tests == []
    assert selection.vanished == ["pkg/never_existed.py"]


def test_mode_all_requires_every_changed_module(project: Path) -> None:
    changed = _changed("pkg/core.py", "pkg/util.py")

    any_mode = select(project, changed, mode="any")
    all_mode = select(project, changed, mode="all")

    assert any_mode.tests == ["tests/test_cli.py", "tests/test_core.py"]
    assert all_mode.tests == ["tests/test_cli.py"]


def test_ignore_patterns_skip_paths(project: Path) -> None:
    selection = select(project, _changed("pkg/other.py"), ignore=("pkg/other.py",))

    assert selection.tests == []
    assert selection.ignored == []


def test_ignored_service_paths_do_not_appear(project: Path) -> None:
    selection = select(project, _changed("pkg/__pycache__/core.cpython-312.pyc"))

    assert selection.tests == []
    assert selection.ignored == []
