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

## Design decisions

- **Reserve, then settle.** Before a request, one Lua script checks both limits and reserves
  the worst case (prompt estimate + `max_tokens`) atomically, so concurrent requests can't both
  take the last tokens. Afterwards the real token count refunds or charges the difference.
- **Lua checked against a reference.** A plain-Python token bucket is the spec; a test runs the
  same random traffic through both and requires identical decisions. It caught two float bugs.
- **Failover only before the first token.** The gateway waits for the model's first chunk
  before sending `200`, so an early failure becomes a real 502/504 and can fall back to another
  model. After that the client already has partial text: errors go inside the stream, with no
  `[DONE]`, and nothing is retried.
- **At-least-once usage, idempotent writes.** Events go to a Redis Stream and are acked only
  after they are saved; a crashed worker's entries are reclaimed with `XAUTOCLAIM`. Duplicates
  are harmless: `request_id` is the Postgres primary key and the Elasticsearch document id.
- **sha256 for API keys, argon2 for passwords.** Keys are 256 random bits, so a slow hash adds
  nothing but latency on every request. Lookups are cached in Redis for 60 s, keyed by the hash,
  and dropped on revoke.
- **Fail open on Redis.** If Redis is down, auth falls back to Postgres and rate limits are
  skipped (and logged) rather than taking the API down.
- **Raw SQL, short connections.** asyncpg with plain SQL. A request borrows a connection only
  for each query, never during a model call, so slow models can't exhaust the pool.
- **Usage survives client hang-ups.** The final usage write runs in a shielded cancel scope; a
  test that disconnects mid-stream failed 5 out of 5 times before this.

## Limitations

- The monthly token quota is stored per org and used in reports, but not enforced per request.
- No per-key concurrency limit.
- A key revoked at the same moment it is being looked up can keep working for up to 60 s.
- The token count before a request is an estimate (about 3 bytes per token).
- Elasticsearch runs as a single node with security off, for local use, and old log indices
  are not deleted automatically.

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
