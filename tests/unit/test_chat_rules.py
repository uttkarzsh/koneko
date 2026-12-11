from typing import Any

import pytest
from pydantic import ValidationError

from konekogate.domain.schemas import ChatRequest
from konekogate.errors import OpenAIError
from konekogate.services.chat import estimate_tokens, output_budget


def req(**kw: Any) -> ChatRequest:
    return ChatRequest.model_validate(
        {"model": "m", "messages": [{"role": "user", "content": "hi"}], **kw}
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"n": 2},
        {"temperature": 3},
        {"max_tokens": 0},
        {"stream_options": {"include_usage": True}},  # without stream=true
        {"messages": []},
    ],
)
def test_rejects_bad_requests(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        req(**bad)


def test_ignores_unknown_fields() -> None:
    assert req(user="abc", logit_bias={}).model == "m"


def test_budget_defaults_and_limits() -> None:
    assert output_budget(req(), 8192) == 1024
    assert output_budget(req(), 100) == 100 - estimate_tokens(req().messages)
    assert output_budget(req(max_tokens=50), 8192) == 50
    with pytest.raises(OpenAIError) as e:
        output_budget(req(max_tokens=9000), 8192)
    assert e.value.code == "context_length_exceeded"
