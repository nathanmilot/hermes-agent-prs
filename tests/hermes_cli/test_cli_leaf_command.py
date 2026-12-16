"""`/leaf` opens the last assistant response, or a given markdown file, in the leaf pager."""
import shutil
import subprocess
from pathlib import Path

import pytest
from cli import HermesCLI
from hermes_cli import cli_loops_mixin


def _stub_instance(history):
    cli = HermesCLI.__new__(HermesCLI)
    cli.conversation_history = history
    return cli


@pytest.fixture(autouse=True)
def _terminal(monkeypatch):
    monkeypatch.setattr(cli_loops_mixin, "_pager_has_terminal", lambda: True)


def _capture_call(monkeypatch, leaf_path="/usr/local/bin/leaf", tmux_path=None):
    seen = {}

    def fake_call(argv):
        seen["argv"] = argv
        if argv[0] != "tmux":  # popup argv carries a shell command, not a file path
            seen["body"] = Path(argv[1]).read_text()
        return 0

    def fake_which(name):
        return {"leaf": leaf_path, "tmux": tmux_path}.get(name)

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(subprocess, "call", fake_call)
    return seen


def test_leaf_command_opens_last_response(monkeypatch):
    seen = _capture_call(monkeypatch)
    cli = _stub_instance([
        {"role": "user", "content": "question"},
        {"role": "assistant", "content": "# Answer\n\n- one\n"},
    ])

    cli._cmd_leaf("/leaf")

    assert seen["argv"][0] == "/usr/local/bin/leaf"
    assert seen["body"] == "# Answer\n\n- one\n"


def test_leaf_command_opens_named_file(tmp_path, monkeypatch):
    seen = _capture_call(monkeypatch)
    target = tmp_path / "notes.md"
    target.write_text("# Notes\n")

    _stub_instance([])._cmd_leaf(f"/leaf {target}")

    assert seen["argv"][1] == str(target)
    assert seen["body"] == "# Notes\n"


def test_leaf_command_without_leaf_does_not_spawn(monkeypatch):
    def explode(argv):
        raise AssertionError(f"leaf must not run: {argv}")

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(subprocess, "call", explode)

    _stub_instance([{"role": "assistant", "content": "hi"}])._cmd_leaf("/leaf")


def test_leaf_command_without_terminal_does_not_spawn(monkeypatch):
    """Outside tmux there is nothing to draw a full-screen pager on."""
    def explode(*args, **kwargs):
        raise AssertionError(f"leaf must not run: {args}")

    monkeypatch.setattr(cli_loops_mixin, "_pager_has_terminal", lambda: False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/local/bin/leaf" if name == "leaf" else None)
    monkeypatch.setattr(subprocess, "call", explode)
    monkeypatch.setattr(subprocess, "Popen", explode)

    _stub_instance([{"role": "assistant", "content": "hi"}])._cmd_leaf("/leaf")


def test_leaf_command_uses_tmux_popup_without_terminal(monkeypatch):
    """The TUI worker has no tty; a detached tmux popup draws over the pane instead."""
    seen = {}

    class FakePopen:
        def __init__(self, argv, **kwargs):
            seen["argv"] = argv

        def poll(self):
            return None

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    monkeypatch.setattr(shutil, "which", lambda name: {"leaf": "/usr/local/bin/leaf",
                                                       "tmux": "/usr/bin/tmux"}[name])
    monkeypatch.setattr(cli_loops_mixin, "_pager_has_terminal", lambda: False)
    monkeypatch.setenv("TMUX", "/tmp/tmux-1000/default,1,0")

    _stub_instance([{"role": "assistant", "content": "# Answer\n"}])._cmd_leaf("/leaf")

    assert seen["argv"][:3] == ["tmux", "display-popup", "-E"]
    assert seen["argv"][-1].startswith("/usr/local/bin/leaf ")
    assert seen["argv"][-1].endswith("hermes-leaf.md")


def test_leaf_inline_width_follows_the_tmux_pane(tmp_path, monkeypatch):
    """The TUI worker has no tty; the pane width minus gutter(3) and reserve(4) is the body it wraps in."""
    tmux = tmp_path / "tmux"
    tmux.write_text("#!/bin/sh\necho 57\n")
    tmux.chmod(0o755)
    monkeypatch.setenv("TMUX_PANE", "%3")
    monkeypatch.setattr(shutil, "which", lambda name: str(tmux) if name == "tmux" else None)

    assert cli_loops_mixin._leaf_inline_width() == 50


def test_leaf_inline_width_falls_back_to_columns(monkeypatch):
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setenv("COLUMNS", "120")
    monkeypatch.setattr(shutil, "which", lambda name: None)

    assert cli_loops_mixin._leaf_inline_width() == 116


def test_leaf_inline_prints_raw_ansi_and_flags_output(tmp_path, monkeypatch):
    """The worker strips slash output's escapes; this command's SGR is the payload, so it opts out."""
    import cli as cli_mod

    script = tmp_path / "leaf"
    script.write_text("#!/bin/sh\nprintf '\\033[38;2;120;210;170mHead\\033[0m\\n'\n")
    script.chmod(0o755)
    monkeypatch.setattr(shutil, "which", lambda name: str(script) if name == "leaf" else None)
    printed = []
    monkeypatch.setattr(cli_mod, "_cprint", printed.append)

    cli = _stub_instance([{"role": "assistant", "content": "# Hi\n"}])
    cli._cmd_leaf_inline("/leaf-inline")

    assert printed == ["\x1b[38;2;120;210;170mHead\x1b[0m"]
    assert cli._output_has_ansi is True
