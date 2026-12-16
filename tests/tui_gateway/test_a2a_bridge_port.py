"""The TUI A2A bridge must advertise the port it actually bound.

A stale A2A_PORT (the plugin's ``interactive_setup`` used to write one into
``~/.hermes/.env``, which every child process reloads) used to leave a session
with no listener while ``~/.hermes/a2a_ports`` still pointed peers at it.
"""

import os
import socket

from tui_gateway import a2a_bridge


def _held_port() -> tuple[socket.socket, int]:
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    return holder, holder.getsockname()[1]


def test_pick_port_skips_a_held_port(monkeypatch):
    holder, taken = _held_port()
    monkeypatch.setenv("A2A_PORT", str(taken))
    try:
        assert a2a_bridge._pick_port() == taken + 1
    finally:
        holder.close()


def test_pick_port_keeps_the_ambient_port_when_free(monkeypatch):
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    monkeypatch.setenv("A2A_PORT", str(free))
    assert a2a_bridge._pick_port() == free


def test_pick_port_gives_up_when_every_candidate_is_taken(monkeypatch):
    monkeypatch.setenv("A2A_PORT", str(a2a_bridge._DEFAULT_PORT))
    monkeypatch.setattr(a2a_bridge, "_port_free", lambda port: False)
    assert a2a_bridge._pick_port() is None


def test_register_port_rewrites_only_its_own_line(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    holder, live = _held_port()
    (tmp_path / "a2a_ports").write_text(f"Other|{live}|pts/1\nmine|9902|pts/2\n")
    try:
        a2a_bridge._register_port("mine", 9907)
    finally:
        holder.close()
    assert (tmp_path / "a2a_ports").read_text().splitlines() == [f"Other|{live}|pts/1", "mine|9907|pts/2"]


def test_register_port_sweeps_lines_whose_listener_is_gone(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    holder, live = _held_port()
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    gone = probe.getsockname()[1]
    probe.close()
    (tmp_path / "a2a_ports").write_text(f"alive|{live}|pts/7\ngone|{gone}|pts/8\ngarbage\n")
    try:
        a2a_bridge._register_port("me", gone + 1)
    finally:
        holder.close()
    lines = (tmp_path / "a2a_ports").read_text().splitlines()
    assert f"alive|{live}|pts/7" in lines
    assert f"gone|{gone}|pts/8" not in lines
    assert "garbage" in lines
    assert f"me|{gone + 1}|" in lines


def test_register_port_appends_a_session_the_wrapper_never_registered(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    a2a_bridge._register_port("anon@pts/4", 9903)
    assert (tmp_path / "a2a_ports").read_text().splitlines() == ["anon@pts/4|9903|pts/4"]


def test_status_line_reports_listener_state():
    try:
        a2a_bridge._LISTENER.clear()
        assert a2a_bridge.status_line() is None

        a2a_bridge._LISTENER.update({"state": "listening", "host": "127.0.0.1", "port": 9907, "name": "mine"})
        assert a2a_bridge.status_line() == "A2A: listening on 127.0.0.1:9907 as mine"

        a2a_bridge._LISTENER.clear()
        a2a_bridge._LISTENER.update({"state": "error", "error": "connect failed: bind_failed"})
        assert a2a_bridge.status_line() == "A2A: not listening — connect failed: bind_failed"
    finally:
        a2a_bridge._LISTENER.clear()


def test_status_page_includes_the_listener_line():
    from tui_gateway.methods_session import _a2a_status_lines

    try:
        assert _a2a_status_lines() == []
        a2a_bridge._LISTENER.update({"state": "listening", "host": "127.0.0.1", "port": 9907, "name": "mine"})
        assert _a2a_status_lines() == ["A2A: listening on 127.0.0.1:9907 as mine"]
    finally:
        a2a_bridge._LISTENER.clear()


def test_scan_window_covers_at_least_a_hundred_ports(monkeypatch):
    monkeypatch.setenv("A2A_PORT", str(a2a_bridge._DEFAULT_PORT))
    probed: list[int] = []

    def _taken(port: int) -> bool:
        probed.append(port)
        return False

    monkeypatch.setattr(a2a_bridge, "_port_free", _taken)
    assert a2a_bridge._pick_port() is None
    assert probed == list(range(a2a_bridge._DEFAULT_PORT, a2a_bridge._DEFAULT_PORT + 100))


def test_session_agent_name_prefers_the_exported_name(monkeypatch):
    monkeypatch.setenv("A2A_AGENT_NAME", "hi")
    assert a2a_bridge._session_agent_name() == "hi"


def test_session_agent_name_uses_the_controlling_tty(monkeypatch):
    monkeypatch.delenv("A2A_AGENT_NAME", raising=False)
    monkeypatch.setattr(a2a_bridge.os, "ttyname", lambda fd: "/dev/pts/42")
    assert a2a_bridge._session_agent_name() == "anon@pts/42"


def test_session_agent_name_stays_unique_without_a_tty(monkeypatch):
    monkeypatch.delenv("A2A_AGENT_NAME", raising=False)

    def _no_tty(fd: int) -> str:
        raise OSError("no tty")

    monkeypatch.setattr(a2a_bridge.os, "ttyname", _no_tty)
    name = a2a_bridge._session_agent_name()
    assert name.endswith(str(os.getpid()))
