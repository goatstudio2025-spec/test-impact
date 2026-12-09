"""impact — запускает только те тесты, которые затронуты диффом.

Публичный API маленький, потому что инструмент в первую очередь CLI:

    from testimpact import select_from_diff

    selection = select_from_diff("origin/main")
    print(selection.tests)
"""

from __future__ import annotations

from pathlib import Path

from .cache import Cache
from .gitdiff import GitError, changed_files, repo_root
from .select import Selection, all_tests, select

__version__ = "0.2.0"
__all__ = [
    "Cache",
    "GitError",
    "Selection",
    "__version__",
    "all_tests",
    "select",
    "select_from_diff",
]


def select_from_diff(
    base: str | None = None,
    *,
    root: str | Path = ".",
    include_untracked: bool = True,
    strict: bool = False,
    mode: str = "any",
    use_cache: bool = True,
    ignore: tuple[str, ...] = (),
) -> Selection:
    """Отбирает затронутые тесты относительно ветки ``base``."""
    project = Path(root).resolve()
    try:
        project = repo_root(project)
    except GitError:
        pass
    changed = changed_files(project, base, include_untracked=include_untracked)
    cache = Cache.load(project, enabled=use_cache)
    return select(project, changed, strict=strict, cache=cache, mode=mode, ignore=ignore)
