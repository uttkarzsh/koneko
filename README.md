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
- Prometheus metrics at `/metrics`: requests, latency, time to first token, tokens, 429s

## Stack

FastAPI, asyncpg (raw SQL), Alembic, Redis, Elasticsearch, Prometheus client, httpx, Ollama,
Docker, GitHub Actions, pytest + testcontainers, k6.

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

## Benchmarks

Streaming requests to `mock-echo`, which answers instantly, so the latency is the gateway's own
work: key auth, rate limiting, routing, SSE and usage publishing. One uvicorn worker in Docker
Desktop on an Apple M2; 30 s per run; every request succeeded.

| Concurrent users | Requests/s | p50 | p95 | p99 |
| --- | --- | --- | --- | --- |
| 1 | 748 | 1.2 ms | 1.9 ms | 2.9 ms |
| 10 | 1,070 | 8.8 ms | 12.3 ms | 15.8 ms |
| 50 | 1,023 | 45.6 ms | 68.9 ms | 96.8 ms |
| 200 | 1,005 | 189 ms | 338 ms | 456 ms |

One worker (a single Python process) tops out at about 1,000 requests/s. Beyond that, the
extra latency is requests waiting in line, so scale out with more containers. The usage worker
kept up throughout: no pending stream entries at the end.

Reproduce:

```bash
docker compose up -d --wait
docker run --rm -i --network konekogate_default -e VUS=10 \
  -v "$PWD/loadtest:/scripts" grafana/k6 run /scripts/chat.js
```
