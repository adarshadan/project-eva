"""Deletion guard: Eva's own housekeeping deletes only inside the folder it owns.

A path is "inside" a root when, after resolving links and "..", it lies strictly below that root. A root
that is a drive or filesystem root, or the user's home folder itself, owns nothing: a misconfigured root
must never turn housekeeping into deleting the user's files (security review, 16 Dec 2026, finding 4).
"""
from __future__ import annotations

import os

from logger import get_logger

log = get_logger(__name__)


def _real(p: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def owns(root: str) -> bool:
    """A root that may own deletable things: not a drive root, not the home folder, not empty."""
    if not root:
        return False
    r = _real(root)
    return os.path.dirname(r) != r and r != _real(os.path.expanduser("~"))


def inside(path: str, root: str) -> bool:
    if not path or not owns(root):
        return False
    p, r = _real(path), _real(root)
    try:
        return p != r and os.path.commonpath([p, r]) == r
    except ValueError:                         # different drives
        return False


def checked(path: str, root: str) -> bool:
    """inside(), logging a refusal: call before deleting path."""
    ok = inside(path, root)
    if not ok:
        log.warning("Refused to delete %s: it is not inside %s", path, root)
    return ok
