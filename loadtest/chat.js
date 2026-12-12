// Streaming chat against mock-echo. The mock answers instantly, so the latency measured
// here is the gateway's own overhead: auth, rate limit, routing, SSE, usage publishing.
//
//   docker compose up -d --wait
//   docker run --rm -i --network konekogate_default -e VUS=50 \
//     -v "$PWD/loadtest:/scripts" grafana/k6 run /scripts/chat.js
import http from "k6/http";
import { check } from "k6";

const BASE = __ENV.BASE || "http://api:8000";
const VUS = Number(__ENV.VUS || 50);
const JSON_HEADERS = { "content-type": "application/json" };

export const options = {
  vus: VUS,
  duration: __ENV.DURATION || "30s",
  summaryTrendStats: ["p(50)", "p(95)", "p(99)", "max"],
  thresholds: { checks: ["rate>0.99"] },
};

// One user, org and project per run, and 20 keys at the highest limits, so the test
// measures the gateway rather than hitting 429s.
export function setup() {
  const email = `load-${Date.now()}@example.com`;
  const creds = JSON.stringify({ email, password: "password-123" });
  http.post(`${BASE}/auth/register`, creds, { headers: JSON_HEADERS });
  const token = http.post(`${BASE}/auth/login`, creds, { headers: JSON_HEADERS }).json("access_token");
  const admin = { headers: { ...JSON_HEADERS, authorization: `Bearer ${token}` } };

  const org = http.post(`${BASE}/admin/orgs`, JSON.stringify({ name: "load" }), admin).json("id");
  const project = http
    .post(`${BASE}/admin/orgs/${org}/projects`, JSON.stringify({ name: "load" }), admin)
    .json("id");
  const limits = { rpm_limit: 10000, tpm_limit: 10000000, max_concurrency: 100 };
  const keys = [];
  for (let i = 0; i < 20; i++) {
    const body = JSON.stringify({ name: `load-${i}`, ...limits });
    keys.push(http.post(`${BASE}/admin/projects/${project}/keys`, body, admin).json("key"));
  }
  return { keys };
}

const BODY = JSON.stringify({
  model: "mock-echo",
  stream: true,
  max_tokens: 16,
  messages: [{ role: "user", content: "the quick brown fox jumps over the lazy dog" }],
});

export default function ({ keys }) {
  const key = keys[(__VU + __ITER) % keys.length]; // spread load so no key hits its limit
  const res = http.post(`${BASE}/v1/chat/completions`, BODY, {
    headers: { ...JSON_HEADERS, authorization: `Bearer ${key}` },
  });
  check(res, {
    "status 200": (r) => r.status === 200,
    "stream finished": (r) => r.body.includes("data: [DONE]"),
  });
}
