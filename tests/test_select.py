from __future__ import annotations

from pathlib import Path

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
