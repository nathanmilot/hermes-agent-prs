"""A2A bridge: makes this TUI session an A2A peer.

Platform adapters normally only ``connect()`` inside the messaging gateway
service (``hermes gateway run``); TUI sessions have no platform manager, so
inbound A2A never reaches them. This module starts the a2a adapter in-process
on a dedicated asyncio thread and routes inbound tasks into the ACTIVE
session's turn pipeline via the same ``prompt.submit`` handler the UI uses —
the reply streams into the user's window like any other turn, and the JSON-RPC
caller gets the final assistant text.

Activation gate: the ambient ``A2A_PORT`` (set by the ``hermes()`` shell
wrapper for every session) or an a2a entry under ``plugins.enabled``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_TURN_TIMEOUT_S = float(os.getenv("A2A_TURN_TIMEOUT", "600"))
_STATE_COMPLETED = "TASK_STATE_COMPLETED"
_STATE_FAILED = "TASK_STATE_FAILED"
_DEFAULT_PORT = 9900
_PORT_SCAN = 100

# What /status reports: the port actually bound here, not the one an ambient
# A2A_PORT asked for. Empty until start() runs.
_LISTENER: dict[str, Any] = {}


def _registry_path() -> Path:
    """The ``hermes()`` wrapper's port registry — the discovery source peers read."""
    from hermes_constants import get_hermes_home

    return get_hermes_home() / "a2a_ports"


def _port_free(port: int) -> bool:
    """True when loopback and the configured bind host can both take *port*."""
    for host in ("127.0.0.1", (os.getenv("A2A_HOST") or "").strip()):
        if not host:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((host, port))
            except socket.gaierror:
                continue
            except OSError:
                return False
    return True


def _pick_port() -> Optional[int]:
    """The ambient A2A_PORT when nothing holds it, else the next free port up.

    Two sessions can be handed the same port (a stale assignment, a hash
    collision, the gateway hub), and a session that loses that race used to
    come up with no listener at all while the registry still advertised it.
    """
    base = int(os.getenv("A2A_PORT") or _DEFAULT_PORT)
    for port in range(base, base + _PORT_SCAN):
        if _port_free(port):
            return port
    return None


def _session_agent_name() -> str:
    """The registry key for this session, distinct from other live sessions.

    The ``hermes()`` wrapper exports ``A2A_AGENT_NAME`` (the ``-c`` title, or
    ``anon@pts/N``). Without it the adapter falls back to a machine-wide
    ``hermes-<hostname>``: every wrapper-less session would register under that
    one key and each launch would erase the previous session's line.
    """
    name = (os.getenv("A2A_AGENT_NAME") or "").strip()
    if name:
        return name
    ttyname = getattr(os, "ttyname", None)
    if ttyname is not None:
        for fd in (0, 1, 2):
            try:
                return f"anon@{ttyname(fd).removeprefix('/dev/')}"
            except OSError:
                continue
    return f"hermes-{socket.gethostname()}-{os.getpid()}"


def _line_is_dead(line: str) -> bool:
    """A registry line whose port nobody listens on is a stale mapping: the
    wrapping session exited, or its bridge never bound. The wrapper's sweep only
    asks whether the tty still runs hermes, so a replaced terminal or a
    bridge-less session keeps pointing peers at a refused port."""
    parts = line.split("|")
    if len(parts) != 3 or not parts[1].isdigit():
        return False
    return _port_free(int(parts[1]))


def _register_port(key: str, port: int) -> None:
    """Rewrite *key*'s registry line with the port this session actually bound."""
    if not key:
        return
    path = _registry_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(path) + ".lock", "w", encoding="utf-8") as handle:
            try:
                import fcntl
            except ImportError:
                fcntl = None
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_EX)
            lines = path.read_text().splitlines() if path.exists() else []
            kept = [line for line in lines if line.split("|")[0] != key and not _line_is_dead(line)]
            tty = next((line.split("|")[2] for line in lines
                        if line.split("|")[0] == key and len(line.split("|")) == 3), "")
            if not tty and "@" in key:
                tty = key.split("@", 1)[1]
            path.write_text("\n".join([*kept, f"{key}|{port}|{tty}"]) + "\n")
            logger.info("A2A bridge: registry %s -> %s", key, port)
    except Exception:  # noqa: BLE001 — discovery is best-effort, never fatal
        logger.warning("A2A bridge: could not update %s", path, exc_info=True)


def status_line() -> Optional[str]:
    """One ``/status`` line describing this session's A2A listener, or None when off."""
    state = _LISTENER.get("state")
    if state == "listening":
        return f"A2A: listening on {_LISTENER['host']}:{_LISTENER['port']} as {_LISTENER['name']}"
    if state == "error":
        return f"A2A: not listening — {_LISTENER['error']}"
    return None


class _Cfg:
    extra: dict = {}


def _wanted() -> bool:
    """Only bridge when the user opted in: explicit per-session port (the
    hermes() wrapper) or the a2a plugin listed in plugins.enabled."""
    if os.getenv("A2A_PORT"):
        return True
    try:
        from hermes_cli.config import load_config
        raw = load_config() or {}
        enabled = (raw.get("plugins") or {}).get("enabled") or []
        if isinstance(enabled, list) and any("a2a" in str(e) for e in enabled):
            return True
    except Exception:
        pass
    return False


def _config() -> _Cfg:
    cfg = _Cfg()
    try:
        from hermes_cli.config import load_config
        raw = load_config() or {}
        # Same block the gateway reads: top-level `platforms` outranks the
        # legacy `gateway.platforms` copy of the same platform.
        platform = (raw.get("platforms") or {}).get("a2a") or {}
        legacy = ((raw.get("gateway") or {}).get("platforms") or {}).get("a2a") or {}
        cfg.extra = dict(platform.get("extra") or legacy.get("extra") or {})
    except Exception:
        pass
    return cfg


def _pick_session_id() -> Optional[str]:
    """Most recently active session in this TUI gateway (the one the user sees)."""
    try:
        from tui_gateway import server
        best, best_ts = None, -1.0
        for sid, s in server._sessions.items():
            ts = s.get("last_active") or 0
            if ts > best_ts:
                best, best_ts = sid, ts
        return best
    except Exception:
        return None


def _make_handler(adapter: Any):
    async def _handle_task(event: Any, chat_id: str) -> str:
        sid = _pick_session_id()
        if sid is None:
            return "No active session in this TUI window to take the task."
        text = (getattr(event, "text", "") or "")

        from tui_gateway import server

        logger.info("A2A bridge: submitting task to session %s (%d chars)", sid, len(text))
        # dispatch() rebinds method globals (_sess, transports) — calling the
        # raw prompt.submit function from here would NameError on _sess.
        req = {"jsonrpc": "2.0", "id": 0, "method": "prompt.submit",
               "params": {"session_id": sid, "text": text}}
        result = await asyncio.to_thread(server.dispatch, req)
        if isinstance(result, dict) and result.get("error"):
            msg = str(result["error"].get("message", "submit failed"))
            logger.warning("A2A bridge: prompt.submit rejected: %s", msg)
            adapter._resolve_oldest_for_context(chat_id, _STATE_FAILED, msg)
            return msg

        # Wait for the turn to finish; final assistant message is the reply.
        deadline = time.time() + _TURN_TIMEOUT_S
        reply = ""
        while time.time() < deadline:
            session = server._sessions.get(sid)
            if session is None:
                reply = "Session closed before the task finished."
                break
            if not session.get("running"):
                for m in reversed(session.get("history") or []):
                    if m.get("role") == "assistant" and m.get("content"):
                        reply = m["content"]
                        break
                break
            await asyncio.sleep(0.5)
        if not reply:
            reply = "Timed out waiting for the turn to finish."
        logger.info("A2A bridge: task done for session %s (%d chars)", sid, len(reply))
        # Fulfil the pending JSON-RPC future (mirrors adapter.send()).
        adapter._resolve_oldest_for_context(
            chat_id, _STATE_COMPLETED, reply
        )
        return reply

    async def handle_message(event: Any) -> str:
        chat_id = event.source.chat_id
        try:
            return await _handle_task(event, chat_id)
        except Exception as e:  # noqa: BLE001 — never strand a caller
            logger.warning("A2A bridge: task %s handler failed: %s",
                           getattr(event, "message_id", "?"), e, exc_info=True)
            try:
                adapter._resolve_oldest_for_context(chat_id, _STATE_FAILED, f"bridge error: {e}")
            except Exception:
                pass
            return f"bridge error: {e}"

    return handle_message


def start() -> Optional[Any]:
    """Start the a2a adapter on a dedicated loop thread.

    Returns the adapter on success, None when disabled or unavailable. The
    thread keeps the loop alive for inbound dispatch; the process exits when
    the TUI session ends either way.
    """
    if not _wanted():
        return None
    # Plugin discovery is lazy (first agent build); ensure the a2a platform
    # is registered before probing. Idempotent + exception-isolated.
    try:
        from hermes_cli.plugins import discover_plugins

        discover_plugins()
    except Exception:
        pass
    try:
        from gateway.platform_registry import platform_registry

        if not platform_registry.is_registered("a2a"):
            logger.info("A2A bridge: a2a platform not registered, skipping")
            return None
    except Exception:
        return None

    port = _pick_port()
    if port is None:
        _LISTENER.update({"state": "error",
                          "error": f"no free port in {os.getenv('A2A_PORT') or _DEFAULT_PORT}+{_PORT_SCAN}"})
        logger.warning("A2A bridge: %s", _LISTENER["error"])
        return None
    # The adapter reads A2A_PORT at construction, so the port bound here is also
    # the port this process advertises (and the one its children inherit).
    os.environ["A2A_PORT"] = str(port)
    # Same reason: a shared name would make two sessions fight over one registry
    # line, the later launch erasing the earlier one's entry.
    os.environ["A2A_AGENT_NAME"] = _session_agent_name()

    result: dict = {}

    def _bootstrap() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            adapter = platform_registry.create_adapter("a2a", _config())
            if adapter is None:
                result["error"] = "adapter creation failed"
                return
            adapter.handle_message = _make_handler(adapter)
            # Readiness gate checks _message_handler; dispatch uses the
            # instance override above to skip the gateway's session machinery.
            adapter.set_message_handler(adapter.handle_message)
            ok = loop.run_until_complete(adapter.connect())
            if not ok:
                result["error"] = f"connect failed: {adapter._fatal_error_message}"
                return
            result["adapter"] = adapter
        except Exception as e:  # noqa: BLE001
            logger.warning("A2A bridge: bootstrap failed: %s", e, exc_info=True)
            result["error"] = repr(e)
        finally:
            loop.run_forever()

    threading.Thread(target=_bootstrap, name="a2a-bridge", daemon=True).start()

    for _ in range(100):
        if "adapter" in result or "error" in result:
            break
        time.sleep(0.1)
    adapter = result.get("adapter")
    if adapter is not None:
        key = adapter.agent_name or ""
        _LISTENER.update({"state": "listening", "host": adapter.host,
                          "port": adapter.port, "name": key})
        _register_port(key, adapter.port)
        logger.info("A2A bridge: session is an A2A peer on %s (as %r)", adapter.port, key)
    else:
        _LISTENER.update({"state": "error", "error": result.get("error", "no result")})
        logger.warning("A2A bridge: %s", _LISTENER["error"])
    return adapter