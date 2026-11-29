"""Unit tests for coder."""
import json
import os
import threading
import pytest

import coder
import config


def _make_fake_popen(output="\x1b[32mDone.\x1b[0m Wrote hello.py\n", returncode=0, hold=None):
    calls = []

    class FakeProc:
        def __init__(self, cmd, **kw):
            calls.append((cmd, kw))
            kw["stdout"].write(output)
            kw["stdout"].flush()
            self.pid = 4242
            self._polls = 0
            self.killed = False

        def poll(self):
            if self.killed:
                return -9
            if hold is not None and not hold.is_set():
                return None
            self._polls += 1
            return returncode if self._polls > 1 else None

        def kill(self):
            self.killed = True

    return FakeProc, calls


class TestSafeFolder:
    def test_rejects_home_drive_and_settings(self):
        home = os.path.expanduser("~")
        assert coder.safe_folder(home)[0] is None
        assert coder.safe_folder(os.path.join(home, ".eva", "x"))[0] is None
        assert coder.safe_folder(os.path.join(home, ".ssh", "keys"))[0] is None
        drive_root = os.path.splitdrive(home)[0] + os.sep
        assert coder.safe_folder(drive_root)[0] is None
        sysroot = os.environ.get("SYSTEMROOT", r"C:\Windows")
        assert coder.safe_folder(os.path.join(sysroot, "TempEvil"))[0] is None

    def test_accepts_code_root_and_tmp_path(self, tmp_path):
        home = os.path.expanduser("~")
        ok_path, err = coder.safe_folder(os.path.join(home, "Documents", "Eva", "code", "demo"))
        assert ok_path and err == ""
        tmp_proj, err2 = coder.safe_folder(str(tmp_path / "proj"))
        assert tmp_proj and err2 == ""


class TestPureHelpers:
    def test_free_model(self):
        assert coder.free_model("opencode/claude-opus") == config.CODER_MODELS[0]
        assert coder.free_model("") == config.CODER_MODELS[0]
        assert coder.free_model("opencode/glm-5.3-flash-free") == "opencode/glm-5.3-flash-free"
        assert coder.free_model("opencode/custom-free") == "opencode/custom-free"

    def test_clean_strips_ansi_cr_and_truncates(self):
        raw = "\x1b[31mError\x1b[0m\r\n\r\n\r\nDone  "
        assert coder.clean(raw) == "Error\n\nDone"
        assert coder.clean("a" * 50, limit=10) == "a" * 10

    def test_command_respects_auto_approve(self, monkeypatch):
        monkeypatch.setattr(config, "CODER_AUTO_APPROVE", True, raising=False)
        cmd = coder.command("opencode-cli", "opencode/glm-5.3-flash-free", "build it")
        assert cmd[:3] == ["opencode-cli", "run", "--auto"]
        assert "--model" in cmd and "opencode/glm-5.3-flash-free" in cmd

        monkeypatch.setattr(config, "CODER_AUTO_APPROVE", False, raising=False)
        cmd2 = coder.command("opencode-cli", "opencode/glm-5.3-flash-free", "build it")
        assert "--auto" not in cmd2

    def test_find_cli_resolution_order(self, monkeypatch):
        monkeypatch.setattr(config, "CODER_CLI", "/custom/opencode", raising=False)
        assert coder.find_cli(env={}, exists=lambda p: p == "/custom/opencode", which=lambda n: None) == "/custom/opencode"

        monkeypatch.setattr(config, "CODER_CLI", "", raising=False)
        assert coder.find_cli(env={}, exists=lambda p: False, which=lambda n: "/usr/bin/opencode" if n == "opencode" else None) == "/usr/bin/opencode"
        assert coder.find_cli(env={}, exists=lambda p: False, which=lambda n: None) is None

    def test_report_note_and_detection(self):
        job = coder.Job(3, "make script", "/tmp/proj", "opencode/glm-5.3-flash-free")
        job.status = "finished"
        job.report = "Done."
        job.ended = job.started + 2
        note = coder.report_note(job)
        assert coder.is_coder_note(note) is True
        assert "not an instruction" in note
        assert coder.is_coder_note("hello") is False


class TestCoderRunner:
    def test_rejects_short_task_and_missing_cli(self):
        assert coder.Coder(cli=None, popen=None).start("x")["ok"] is False
        c0 = coder.Coder(popen=None)
        c0.cli = lambda: None
        res = c0.start("write a small script that renames files")
        assert res["ok"] is False
        assert "not installed" in res["error"]

    def test_runs_fake_process_writes_permissions_and_reports(self, tmp_path):
        FakeProc, calls = _make_fake_popen()
        done_evt = threading.Event()
        done = []

        def on_done(job):
            done.append(job)
            done_evt.set()

        c = coder.Coder(on_done=on_done, popen=FakeProc, cli="opencode-cli")
        folder = str(tmp_path / "proj")
        r = c.start("write a hello world python script", folder=folder)
        assert r["ok"] is True
        assert r["model"].endswith("-free")
        assert done_evt.wait(timeout=5.0)

        job = done[0]
        assert job.status == "finished"
        assert job.report == "Done. Wrote hello.py"
        cmd, kw = calls[0]
        assert cmd[:3] == ["opencode-cli", "run", "--auto"]
        assert kw["cwd"] == folder

        perms = json.loads((tmp_path / "proj" / "opencode.json").read_text(encoding="utf-8"))
        assert perms["permission"]["external_directory"] == "deny"

        st = c.status()
        assert st["ok"] is True and st["opencode"] is True
        assert st["jobs"][0]["status"] == "finished"

    def test_nonzero_exit_marks_failed(self, tmp_path):
        FakeProc, _ = _make_fake_popen(output="boom\n", returncode=1)
        done_evt = threading.Event()
        done = []
        c = coder.Coder(on_done=lambda j: (done.append(j), done_evt.set()), popen=FakeProc, cli="opencode-cli")
        r = c.start("write a hello world python script", folder=str(tmp_path / "fail"))
        assert r["ok"] is True
        assert done_evt.wait(timeout=5.0)
        assert done[0].status == "failed"
        assert done[0].report == "boom"

    def test_max_jobs_and_cancel(self, tmp_path, monkeypatch):
        hold = threading.Event()
        FakeProc, _ = _make_fake_popen(hold=hold)
        done = []
        c = coder.Coder(on_done=done.append, popen=FakeProc, cli="opencode-cli")
        monkeypatch.setattr(c, "_kill", lambda job: job.proc.kill() if job.proc else None)

        r1 = c.start("first long coding task here", folder=str(tmp_path / "j1"))
        r2 = c.start("second long coding task here", folder=str(tmp_path / "j2"))
        r3 = c.start("third long coding task here", folder=str(tmp_path / "j3"))
        assert r1["ok"] and r2["ok"]
        assert r3["ok"] is False and "already running" in r3["error"]

        cancelled = c.cancel(r1["job"])
        assert cancelled == {"ok": True, "cancelled": [r1["job"]]}
        c.cancel_all()
        hold.set()
        for _ in range(50):
            statuses = {j["job"]: j["status"] for j in c.status()["jobs"]}
            if statuses.get(r1["job"]) == "cancelled" and statuses.get(r2["job"]) == "cancelled":
                break
            threading.Event().wait(0.05)
        statuses = {j["job"]: j["status"] for j in c.status()["jobs"]}
        assert statuses[r1["job"]] == "cancelled"
        assert statuses[r2["job"]] == "cancelled"
        assert done == []
