"""The slash worker feeds desktop chat bubbles, which render plain text — so
any ANSI a worker-routed command emits (e.g. /journey's own Rich Console) must
be stripped from the worker's return value."""

from __future__ import annotations


class _FakeCLI:
    console = None

    def process_command(self, cmd: str) -> None:
        import sys

        sys.stdout.write("\x1b[38;2;1;2;3mcolored\x1b[0m plain")


def test_run_strips_ansi_from_output():
    from tui_gateway import slash_worker

    out = slash_worker._run(_FakeCLI(), "/anything")

    assert "\x1b[" not in out
    assert out == "colored plain"


class _AnsiPayloadCLI:
    """A command whose SGR is the payload (/leaf-inline) opts out for that one run."""

    console = None
    _output_has_ansi = False

    def process_command(self, cmd: str) -> None:
        import sys

        sys.stdout.write("\x1b[38;2;1;2;3mcolored\x1b[0m")
        self._output_has_ansi = True


def test_run_keeps_ansi_that_a_command_declares_as_its_payload():
    from tui_gateway import slash_worker

    out = slash_worker._run(_AnsiPayloadCLI(), "/leaf-inline")

    assert out == "\x1b[38;2;1;2;3mcolored\x1b[0m"
