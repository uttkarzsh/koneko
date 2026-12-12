"""Prometheus metrics, served at /metrics. Labels stay low-cardinality: model, status,
limit, provider. Never org or key ids: one time series per key would explode memory.
One uvicorn worker per container, so the default in-process registry is enough.
"""

from prometheus_client import Counter, Histogram

# Latency buckets in seconds: fine-grained at the low end, where gateway overhead lives.
_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)

REQUESTS = Counter("kg_requests_total", "Chat completion requests", ["model", "status"])
DURATION = Histogram(
    "kg_request_duration_seconds", "Total time per chat request", ["model"], buckets=_BUCKETS
)
TTFT = Histogram("kg_ttft_seconds", "Time to first token", ["model"], buckets=_BUCKETS)
TOKENS = Counter("kg_tokens_total", "Tokens processed", ["model", "kind"])
RATE_LIMITED = Counter("kg_ratelimit_rejections_total", "Requests rejected with 429", ["limit"])
UPSTREAM_ERRORS = Counter(
    "kg_upstream_errors_total", "Provider failures, including ones failed over", ["provider"]
)


def observe_request(
    model: str, status: int, seconds: float, ttft_ms: int | None, prompt: int, completion: int
) -> None:
    REQUESTS.labels(model, str(status)).inc()
    DURATION.labels(model).observe(seconds)
    if ttft_ms is not None:
        TTFT.labels(model).observe(ttft_ms / 1000)
    TOKENS.labels(model, "prompt").inc(prompt)
    TOKENS.labels(model, "completion").inc(completion)
