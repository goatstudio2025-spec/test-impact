from __future__ import annotations

from testimpact.gitdiff import ChangedFile, parse_diff

DIFF = """\
diff --git a/pkg/core.py b/pkg/core.py
index 1111111..2222222 100644
--- a/pkg/core.py
+++ b/pkg/core.py
@@ -3,0 +4,2 @@ def add(a, b):
+    # комментарий
+    # ещё один
diff --git a/pkg/gone.py b/pkg/gone.py
deleted file mode 100644
index 3333333..0000000
--- a/pkg/gone.py
+++ /dev/null
@@ -1,2 +0,0 @@
-def gone():
-    pass
diff --git a/data/blob.bin b/data/blob.bin
index 4444444..5555555 100644
Binary files a/data/blob.bin and b/data/blob.bin differ
"""


def test_parse_diff_collects_paths_and_ranges() -> None:
    files = parse_diff(DIFF)

    assert set(files) == {"pkg/core.py", "pkg/gone.py", "data/blob.bin"}
    assert files["pkg/core.py"].added == [(4, 5)]
    assert not files["pkg/core.py"].whole


def test_deleted_and_binary_files_are_whole() -> None:
    files = parse_diff(DIFF)

    assert files["pkg/gone.py"].deleted
    assert files["pkg/gone.py"].whole
    assert files["data/blob.bin"].binary
    assert files["data/blob.bin"].whole


def test_unchanged_input_gives_nothing() -> None:
    assert parse_diff("") == {}
    assert parse_diff("diff --git a/x b/x\n") == {}


def test_quoted_path_is_unquoted() -> None:
    diff = (
        'diff --git "a/dir with space/f\\303\\251.py" "b/dir with space/f\\303\\251.py"\n'
        '--- "a/dir with space/f\\303\\251.py"\n'
        '+++ "b/dir with space/f\\303\\251.py"\n'
        "@@ -1 +1 @@\n"
        "-old\n"
        "+new\n"
    )
    assert list(parse_diff(diff)) == ["dir with space/fé.py"]


def test_changed_file_helpers() -> None:
    changed = ChangedFile(path="pkg/core.py", added=[(1, 2)])
    assert not changed.whole
    assert ChangedFile(path="pkg/core.py").whole
