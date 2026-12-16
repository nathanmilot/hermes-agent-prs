"""Assistant messages carry the API call's total token count."""

from types import SimpleNamespace

from agent.chat_completion_helpers import build_assistant_message
from agent.message_sanitization import _sanitize_surrogates
from run_agent import AIAgent


def _make_agent(total=None):
    from unittest.mock import MagicMock

    agent = MagicMock(spec=AIAgent)
    agent._extract_reasoning = lambda msg: AIAgent._extract_reasoning(agent, msg)
    agent._extract_codex_interim_visible_text = lambda msg: AIAgent._extract_codex_interim_visible_text(agent, msg)
    agent._strip_think_blocks = lambda text: AIAgent._strip_think_blocks(agent, text)
    agent._sanitize_surrogates = lambda text: _sanitize_surrogates(text)
    agent.show_commentary = True
    agent.verbose_logging = False
    agent.reasoning_callback = None
    agent.stream_delta_callback = None
    agent._stream_callback = None
    if total is not None:
        agent._last_api_total_tokens = total
    return agent


def _sdk_message():
    return SimpleNamespace(
        content="done",
        tool_calls=None,
        reasoning_content=None,
        reasoning_details=None,
        codex_reasoning_items=None,
        codex_message_items=None,
    )


def test_assistant_message_stamps_the_last_api_total_tokens():
    msg = build_assistant_message(_make_agent(321), _sdk_message(), "stop")

    assert msg["token_count"] == 321


def test_assistant_message_omits_token_count_without_a_recorded_total():
    msg = build_assistant_message(_make_agent(), _sdk_message(), "stop")

    assert "token_count" not in msg
