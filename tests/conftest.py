from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Создаёт тестовый проект в стиле src-layout и возвращает его корень."""

    def write(rel: str, body: str) -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    write("pkg/__init__.py", "")
    write("pkg/core.py", "def add(a, b):\n    return a + b\n")
    write("pkg/util.py", "from pkg.core import add\n\n\ndef twice(x):\n    return add(x, x)\n")
    write("pkg/cli.py", "from pkg.util import twice\n\n\ndef run(x):\n    return twice(x)\n")
    write("pkg/other.py", "VALUE = 1\n")
    write("tests/__init__.py", "")
    write("tests/test_core.py", "from pkg.core import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    write("tests/test_cli.py", "from pkg.cli import run\n\n\ndef test_run():\n    assert run(2) == 4\n")
    write("tests/test_other.py", "from pkg.other import VALUE\n\n\ndef test_value():\n    assert VALUE == 1\n")
    write("tests/test_pure.py", "def test_nothing():\n    assert True\n")
    return tmp_path
