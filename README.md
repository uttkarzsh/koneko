# Koneko

[![ci](https://github.com/uttkarzsh/koneko/actions/workflows/ci.yml/badge.svg)](https://github.com/uttkarzsh/koneko/actions/workflows/ci.yml)

A small, fast gateway for LLM traffic.

Apps call Koneko with the standard OpenAI API. It checks the API key, applies rate limits,
routes the request to a model (Ollama or a mock), streams the answer back, and records usage.

## Features

- OpenAI-compatible `/v1/chat/completions` (streaming and non-streaming) and `/v1/models`
- API keys (stored as sha256 hashes) with a 60 s Redis cache
- Requests-per-minute and tokens-per-minute limits in Redis Lua, with reserve and settle
- Model aliases (`smart`, `fast`) and failover before the first token
- Usage pipeline on Redis Streams: a worker writes Postgres (with daily rollups) and
  Elasticsearch, with no lost or double-counted events across worker crashes
- Request log search per org (`/admin/orgs/{id}/logs`), with filters and cursor pagination
- Admin API with JWT auth and org roles: orgs, members, projects, keys

## Stack

FastAPI, asyncpg (raw SQL), Alembic, Redis, Elasticsearch, httpx, Ollama, Docker, pytest + testcontainers.

## Run it

Needs Docker and, for real models, [Ollama](https://ollama.com) with `qwen2.5:1.5b` and `tinyllama`.

```bash
docker compose up -d --wait        # api on :8080, worker, postgres, redis, elasticsearch
```

Create a user, org, project and key through the admin API (`http://localhost:8080/docs`), then:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8080/v1", api_key="kg_live_...")
stream = client.chat.completions.create(
    model="smart", stream=True, messages=[{"role": "user", "content": "Hello"}]
)
for chunk in stream:
    print(chunk.choices[0].delta.content or "", end="")
```

## Develop

```bash
cp .env.example .env               # set JWT_SECRET
docker compose up -d --wait postgres redis elasticsearch
uv sync
uv run alembic upgrade head
uv run konekogate                  # http://localhost:8000
uv run konekogate-worker           # usage worker, in a second terminal
uv run pytest                      # needs Docker
```
