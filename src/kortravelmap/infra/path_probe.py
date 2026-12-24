"""파일이 "없음"과 "확인할 수 없음"을 가르는 존재 확인.

Python 3.14의 ``Path.exists()``·``is_file()``·``is_dir()``은 상위 폴더에 들어갈 권한이 없을 때도
False다. 없다고 기록하거나 지우는 근거로 쓰면 멀쩡한 파일이 사라진 것으로 남는다. 여기 함수는
3.13까지처럼 정말 없을 때만 False고 그 밖에는 ``OSError``를 낸다.
"""

from __future__ import annotations

import errno
import stat
from pathlib import Path

__all__ = ["is_dir", "is_file", "path_exists"]

_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})


def _mode(path: Path) -> int | None:
    try:
        return path.stat().st_mode
    except OSError as exc:
        if exc.errno in _ABSENT_ERRNOS:
            return None
        raise


def path_exists(path: Path) -> bool:
    return _mode(path) is not None


def is_dir(path: Path) -> bool:
    mode = _mode(path)
    return mode is not None and stat.S_ISDIR(mode)


def is_file(path: Path) -> bool:
    mode = _mode(path)
    return mode is not None and stat.S_ISREG(mode)
