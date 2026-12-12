import httpx
import openai
import pytest

from tests.conftest import sql, wait_for
from tests.integration.helpers import chat, setup


def sdk(base_url: str, key: str) -> openai.OpenAI:
    return openai.OpenAI(base_url=f"{base_url}/v1", api_key=key, max_retries=0)


def test_official_sdk_streams_and_lists_models(client: httpx.Client, base_url: str) -> None:
    s = setup(client)
    c = sdk(base_url, s.key)
    assert "mock-echo" in [m.id for m in c.models.list()]
    stream = c.chat.completions.create(
        model="mock-echo",
        stream=True,
        stream_options={"include_usage": True},
        messages=[{"role": "user", "content": "hello there gateway"}],
    )
    parts = [ch.choices[0].delta.content or "" for ch in stream if ch.choices]
    assert "".join(parts) == "hello there gateway"


def test_sdk_non_streaming_matches_openai_shape(client: httpx.Client, base_url: str) -> None:
    s = setup(client)
    r = sdk(base_url, s.key).chat.completions.create(
        model="mock-echo", max_tokens=2, messages=[{"role": "user", "content": "a b c"}]
    )
    assert r.choices[0].message.content == "a b"
    assert r.choices[0].finish_reason == "length"
    assert r.usage is not None
    assert r.usage.total_tokens == 5


def test_sdk_raises_on_mid_stream_failure(client: httpx.Client, base_url: str) -> None:
    s = setup(client)
    with pytest.raises(openai.APIError):
        for _ in sdk(base_url, s.key).chat.completions.create(
            model="mock-fail-after-5",
            stream=True,
            messages=[{"role": "user", "content": "a b c d e f g"}],
        ):
            pass


def test_failover_and_upstream_errors(client: httpx.Client) -> None:
    s = setup(client)
    assert chat(client, s, "mock-500").json()["model"] == "mock-echo"  # the backup answered
    assert chat(client, s, "mock-hang").status_code == 504  # FIRST_TOKEN_TIMEOUT_S=1
    assert chat(client, s, "fast").status_code == 502  # Ollama is "down" in tests


def test_usage_rows_are_recorded(client: httpx.Client, db_url: str) -> None:
    s = setup(client)
    chat(client, s, "mock-echo", "a b c")
    chat(client, s, "mock-fail-after-5", "a b c d e f g", stream=True)
    query = (
        "select model_id, status, error_code, prompt_tokens, completion_tokens "
        "from usage_events order by created_at"
    )
    rows = wait_for(lambda: len(sql(db_url, query)) == 2 and sql(db_url, query))
    assert [tuple(r) for r in rows] == [
        ("mock-echo", 200, None, 3, 3),
        ("mock-fail-after-5", 502, "upstream_error", 40, 5),  # 40: the prompt estimate
    ]


def test_client_disconnect_is_recorded_as_499(client: httpx.Client, db_url: str) -> None:
    s = setup(client)
    body = {
        "model": "mock-slow",  # 50 ms per word: 100 words take 5 s
        "stream": True,
        "messages": [{"role": "user", "content": "word " * 100}],
    }
    with client.stream("POST", "/v1/chat/completions", json=body, headers=s.auth) as r:
        lines = r.iter_lines()
        for _ in range(3):
            next(lines)
    # leaving the block closes the connection mid-stream

    rows = wait_for(lambda: sql(db_url, "select status, error_code from usage_events"))
    assert [tuple(r) for r in rows] == [(499, "client_disconnected")]


def test_metrics_count_requests_and_tokens(client: httpx.Client) -> None:
    s = setup(client)
    chat(client, s, "mock-echo", "a b c")
    text = client.get("/metrics").text
    assert 'kg_requests_total{model="mock-echo",status="200"}' in text
    assert 'kg_tokens_total{kind="completion",model="mock-echo"}' in text
    assert "kg_ttft_seconds_bucket" in text
    assert "org_id" not in text  # no per-tenant labels
