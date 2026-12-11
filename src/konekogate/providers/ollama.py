"""Ollama's native /api/chat: one JSON object per line, exact token counts at the end."""

from collections.abc import AsyncGenerator
from typing import Any

import httpx
import orjson

from konekogate.providers.base import (
    Chunk,
    Delta,
    Done,
    NormalizedChatRequest,
    ProviderError,
    UsageChunk,
)

# No read timeout here: open_stream's first-token and idle timeouts cover slow reads.
_TIMEOUT = httpx.Timeout(None, connect=2)


class OllamaProvider:
    name = "ollama"

    def __init__(self, http: httpx.AsyncClient, base_url: str) -> None:
        self.http = http
        self.url = f"{base_url.rstrip('/')}/api/chat"

    async def stream(self, req: NormalizedChatRequest) -> AsyncGenerator[Chunk]:
        options: dict[str, Any] = {
            "num_ctx": req.num_ctx,  # without it Ollama silently cuts long prompts
            "num_predict": req.max_tokens,
            "temperature": req.temperature,
            "top_p": req.top_p,
        }
        if req.stop:
            options["stop"] = list(req.stop)
        if req.seed is not None:
            options["seed"] = req.seed
        payload = {
            "model": req.model_id,
            "stream": True,
            "options": options,
            "messages": [
                {"role": "system" if m.role == "developer" else m.role, "content": m.content}
                for m in req.messages
            ],
        }
        try:
            async with self.http.stream("POST", self.url, json=payload, timeout=_TIMEOUT) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode(errors="replace")[:200]
                    raise ProviderError(f"ollama returned {resp.status_code}: {body}")
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    data = orjson.loads(line)
                    if "error" in data:
                        raise ProviderError(f"ollama: {data['error']}")
                    if text := data.get("message", {}).get("content"):
                        yield Delta(text)
                    if data.get("done"):
                        yield UsageChunk(
                            data.get("prompt_eval_count", 0), data.get("eval_count", 0)
                        )
                        yield Done("length" if data.get("done_reason") == "length" else "stop")
                        return
        except httpx.HTTPError as e:
            raise ProviderError(f"cannot reach ollama: {e!r}") from e
        raise ProviderError("ollama closed the stream before it was done")
