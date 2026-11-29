"""Unit tests for command_policy."""
import pytest

import command_policy as cp


class TestParse:
    @pytest.mark.parametrize("cmd", ["", "   ", "\t\n"])
    def test_rejects_empty(self, cmd):
        argv, err = cp.parse(cmd)
        assert argv is None
        assert err == "empty command"

    @pytest.mark.parametrize(
        "cmd",
        [
            "ls | cat",
            "echo hi & whoami",
            "whoami && hostname",
            "whoami; reboot",
            "cat a > b",
            "cat < a",
            "echo `whoami`",
            "echo $(whoami)",
        ],
    )
    def test_rejects_shell_operators(self, cmd):
        argv, err = cp.parse(cmd)
        assert argv is None
        assert "shell operators" in err

    def test_rejects_unclosed_quote(self):
        argv, err = cp.parse('echo "unclosed')
        assert argv is None
        assert "could not parse" in err

    def test_parses_valid_command(self):
        argv, err = cp.parse("git status -s")
        assert err is None
        assert argv == ["git", "status", "-s"]


class TestProgramName:
    def test_normalizes_path_and_exe(self):
        assert cp.program_name([r"C:\Windows\System32\WHOAMI.EXE"]) == "whoami"
        assert cp.program_name(["/usr/bin/git"]) == "git"


class TestIsReadOnly:
    @pytest.mark.parametrize(
        "cmd",
        [
            "whoami",
            "hostname -f",
            "ipconfig /all",
            "ping example.com",
            "dir /s /b *.json",
            "cat notes.txt",
            "git status",
            "git log -n 5",
            "git diff",
            "git branch -a",
            "git show HEAD",
            "python --version",
            "python3 -V",
            "node -v",
            "pip list",
            "pip3 show pytest",
            "npm --version",
            "npm ls",
        ],
    )
    def test_allows_read_only_commands(self, cmd):
        argv, err = cp.parse(cmd)
        assert err is None
        assert cp.is_read_only(argv) is True

    @pytest.mark.parametrize(
        "cmd",
        [
            "whoami extra",
            "rm -rf x",
            "git",
            "git push",
            "git -c core.pager=evil log",
            "git log --output=out.txt",
            "git --exec=evil status",
            "git --upload-pack=evil status",
            "python script.py",
            "python",
            "pip install x",
            "pip",
            "npm install x",
            "curl https://example.com",
        ],
    )
    def test_rejects_mutating_or_unsafe_commands(self, cmd):
        argv, err = cp.parse(cmd)
        assert err is None
        assert cp.is_read_only(argv) is False


class TestIsDenied:
    @pytest.mark.parametrize(
        "cmd",
        [
            "format c:",
            "diskpart",
            "rd /s x",
            "rmdir x",
            "del secret.txt",
            "shutdown /r",
            "reg delete x",
            "bcdedit",
        ],
    )
    def test_denies_dangerous_programs(self, cmd):
        argv, err = cp.parse(cmd)
        assert err is None
        assert cp.is_denied(argv) is True

    @pytest.mark.parametrize("cmd", ["whoami", "git status", "rm x"])
    def test_does_not_deny_other_programs(self, cmd):
        argv, err = cp.parse(cmd)
        assert err is None
        assert cp.is_denied(argv) is False
