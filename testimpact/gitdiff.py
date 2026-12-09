"""Чтение `git diff` и превращение его в список изменённых файлов.

Модуль ничего не знает про тесты: на выходе — компактное описание того,
что изменилось (путь + диапазоны новых строк), которым пользуется select.py.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["ChangedFile", "GitError", "changed_files", "guess_base", "parse_diff", "repo_root"]


class GitError(RuntimeError):
    """Git недоступен или завершился с ошибкой."""


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "r": "\r"}
_DIFF_GIT = "diff --git "


@dataclass
class ChangedFile:
    """Один изменённый файл.

    ``added`` — диапазоны (начало, конец) новых строк; пустой список означает
    «файл изменён целиком» (удалён, бинарный или добавлен пустым).
    """

    path: str
    added: list[tuple[int, int]] = field(default_factory=list)
    deleted: bool = False
    binary: bool = False

    @property
    def whole(self) -> bool:
        return self.deleted or self.binary or not self.added

    def __repr__(self) -> str:  # pragma: no cover - только для отладки
        kind = "deleted" if self.deleted else "binary" if self.binary else "modified"
        return f"ChangedFile({self.path!r}, {kind}, {len(self.added)} hunks)"


def _git(args: list[str], cwd: Path, check: bool = True) -> str:
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:  # pragma: no cover - зависит от системы
        raise GitError("git не найден в PATH") from exc
    if check and proc.returncode != 0:
        message = (proc.stderr or proc.stdout).strip()
        raise GitError(message or f"git {' '.join(args)} завершился с кодом {proc.returncode}")
    return proc.stdout


def repo_root(path: Path) -> Path:
    """Корень git-репозитория, в котором лежит ``path``."""
    out = _git(["rev-parse", "--show-toplevel"], path).strip()
    if not out:
        raise GitError(f"{path} не является git-репозиторием")
    return Path(out)


def guess_base(root: Path) -> str | None:
    """Пытается угадать базовую ветку: origin/HEAD, origin/main, origin/master."""
    try:
        out = _git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], root).strip()
        if out:
            return out
    except GitError:
        pass
    for candidate in ("origin/main", "origin/master", "main", "master"):
        try:
            _git(["rev-parse", "--verify", "--quiet", candidate], root)
        except GitError:
            continue
        return candidate
    return None


def _unquote(path: str) -> str:
    """git экранирует неудобные имена в кавычках: '"a\\tb.py"'.

    Не-ASCII байты git пишет восьмеричными кодами UTF-8 (\\303\\251 -> «é»),
    поэтому собираем байты и декодируем в конце.
    """
    if not (len(path) >= 2 and path[0] == '"' and path[-1] == '"'):
        return path
    body = path[1:-1]
    buffer = bytearray()
    i = 0
    while i < len(body):
        char = body[i]
        if char == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in _ESCAPES:
                buffer.extend(_ESCAPES[nxt].encode("utf-8"))
                i += 2
                continue
            if nxt.isdigit():
                buffer.append(int(body[i + 1 : i + 4], 8) & 0xFF)
                i += 4
                continue
            buffer.extend(nxt.encode("utf-8"))
            i += 2
            continue
        buffer.extend(char.encode("utf-8"))
        i += 1
    return buffer.decode("utf-8", "replace")


def _split_header(line: str) -> tuple[str, str]:
    """Достаёт оба пути из строки ``diff --git a/x b/y``."""
    rest = line[len(_DIFF_GIT) :]
    if rest.startswith('"'):
        end = 1
        while end < len(rest):
            if rest[end] == "\\":
                end += 2
                continue
            if rest[end] == '"':
                break
            end += 1
        first = rest[: end + 1]
        second = rest[end + 1 :].strip()
        return _strip_prefix(first), _strip_prefix(second)
    cut = rest.find(" b/")
    if cut != -1:
        return _strip_prefix(rest[:cut]), _strip_prefix(rest[cut + 1 :])
    parts = rest.split(" ", 1)
    return _strip_prefix(parts[0]), _strip_prefix(parts[1]) if len(parts) > 1 else ""


def _strip_prefix(path: str) -> str:
    path = _unquote(path.strip())
    if path.startswith(("a/", "b/")):
        return path[2:]
    return path


def parse_diff(text: str) -> dict[str, ChangedFile]:
    """Разбирает вывод ``git diff`` в словарь {путь: ChangedFile}."""
    files: dict[str, ChangedFile] = {}
    current: ChangedFile | None = None
    old_path = ""
    new_path = ""

    for line in text.splitlines():
        if line.startswith(_DIFF_GIT):
            current = None
            old_path, new_path = _split_header(line)
        elif line.startswith("--- "):
            raw = line[4:]
            if raw.strip() != "/dev/null":
                old_path = _strip_prefix(raw)
        elif line.startswith("+++ "):
            raw = line[4:]
            if raw.strip() == "/dev/null":
                if old_path:
                    files[old_path] = ChangedFile(path=old_path, deleted=True)
                current = None
            else:
                new_path = _strip_prefix(raw)
                current = ChangedFile(path=new_path)
                files[current.path] = current
        elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            # у бинарных файлов нет строк ---/+++, поэтому опираемся на заголовок
            if current is None and new_path:
                current = ChangedFile(path=new_path, binary=True)
                files[current.path] = current
            else:
                current.binary = True
        elif line.startswith("@@"):
            match = _HUNK.match(line)
            if match and current is not None:
                start = int(match.group(1))
                count = int(match.group(2) or 1)
                if count > 0:
                    current.added.append((start, start + count - 1))
    return files


def changed_files(
    root: Path,
    base: str | None = None,
    *,
    paths: list[str] | None = None,
    include_untracked: bool = False,
) -> dict[str, ChangedFile]:
    """Изменённые файлы относительно ``base`` (по умолчанию — рабочее дерево vs база)."""
    if base is None:
        base = guess_base(root)
    args = ["diff", "--no-color", "--unified=0", "--no-renames", "--diff-filter=ACDMRT"]
    args.append(base if base is not None else "HEAD")
    if paths:
        args.extend(["--", *paths])

    files = parse_diff(_git(args, root))

    if include_untracked:
        for line in _git(["ls-files", "--others", "--exclude-standard"], root).splitlines():
            path = line.strip()
            if path:
                files.setdefault(path, ChangedFile(path=path))
    return files
