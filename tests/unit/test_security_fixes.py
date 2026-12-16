"""Security review, 16 Dec 2026: personal data is cleaned from logs (finding 3); housekeeping deletes only
inside the folder it owns (finding 4)."""
import logging
import os

import audit
from core import safe_paths


def test_personal_data_is_cleaned_and_ordinary_numbers_are_kept():
    line = ("model said: mail ann.lee@example.com, call +91 98300 12345 or (415) 555-0134, card "
            "4111 1111 1111 1111; fp 1734355200.5, handle 1311982, order 1234567890123")
    out = audit.redact_personal(line)
    for gone in ("ann.lee@example.com", "98300 12345", "555-0134", "4111 1111 1111 1111"):
        assert gone not in out
    for kept in ("1734355200.5", "1311982", "1234567890123"):           # not Luhn-valid / not a phone
        assert kept in out


def test_the_log_filter_cleans_a_line_before_it_is_written():
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "reply %s nvapi-%s", ("bob@test.org", "A" * 30), None)
    assert audit.RedactingFilter().filter(rec)
    msg = rec.getMessage()
    assert "bob@test.org" not in msg and "AAAAAAAAAAAAAAAAAAAA" not in msg and "[EMAIL]" in msg


def test_every_root_handler_has_the_filter():
    import logger  # noqa: F401 -- sets up the handlers
    hs = logging.getLogger().handlers
    file_hs = [h for h in hs if isinstance(h, logging.FileHandler)]
    assert all(any(isinstance(f, audit.RedactingFilter) for f in h.filters) for h in file_hs)


def test_deletion_is_confined_to_the_folder_it_owns(tmp_path):
    root = tmp_path / "replays"
    (root / "a").mkdir(parents=True)
    assert safe_paths.inside(str(root / "a"), str(root))
    assert not safe_paths.inside(str(root), str(root))                  # never the root itself
    assert not safe_paths.inside(str(root / ".." / "x"), str(root))     # no climbing out
    assert not safe_paths.inside(str(tmp_path), str(root))
    drive = os.path.abspath(os.sep)
    assert not safe_paths.owns(drive) and not safe_paths.owns(os.path.expanduser("~")) and not safe_paths.owns("")
    assert not safe_paths.inside(os.path.join(drive, "Windows"), drive)


def test_replay_prune_never_deletes_outside_its_root(tmp_path, monkeypatch):
    from core import replay
    home = os.path.expanduser("~")
    removed = []
    monkeypatch.setattr(replay.shutil, "rmtree", lambda p, **k: removed.append(p))
    monkeypatch.setattr(replay.os, "listdir", lambda r: ["Documents", "Desktop"])
    monkeypatch.setattr(replay.os.path, "isdir", lambda p: True)
    replay.prune(home, keep=1)                                            # a misconfigured root
    assert removed == []
