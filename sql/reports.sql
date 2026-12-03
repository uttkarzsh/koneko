-- KonekoGate reports. Run against a seeded database:
--   docker compose exec -T postgres psql -U kg -d konekogate < sql/reports.sql
-- All days and hours are UTC, matching how usage_daily is bucketed.

-- 1. Tokens per day per model (last 14 days, from the rollup)
select day, model_id,
       sum(requests) as requests,
       sum(prompt_tokens) as prompt_tokens,
       sum(completion_tokens) as completion_tokens,
       sum(prompt_tokens + completion_tokens) as total_tokens
from usage_daily
where day >= (now() at time zone 'UTC')::date - 13
group by day, model_id
order by day desc, total_tokens desc;

-- 2. Top 5 keys by tokens in the last 7 days (rank keeps ties, so ties can return more than 5)
select rnk, prefix, key_name, project, org, requests, tokens
from (
  select k.prefix, k.name as key_name, p.name as project, o.name as org,
         count(*) as requests,
         sum(e.prompt_tokens + e.completion_tokens) as tokens,
         rank() over (order by sum(e.prompt_tokens + e.completion_tokens) desc) as rnk
  from usage_events e
  join api_keys k on k.id = e.api_key_id
  join projects p on p.id = k.project_id
  join orgs o on o.id = p.org_id
  where e.created_at >= now() - interval '7 days'
  group by k.id, p.name, o.name
) ranked
where rnk <= 5
order by rnk;

-- 3. Day-over-day growth in requests and tokens (today excluded: it is a partial day)
select day, requests,
       lag(requests) over w as prev_requests,
       round(100.0 * (requests - lag(requests) over w) / nullif(lag(requests) over w, 0), 1) as requests_pct,
       tokens,
       round(100.0 * (tokens - lag(tokens) over w) / nullif(lag(tokens) over w, 0), 1) as tokens_pct
from (
  select day, sum(requests) as requests, sum(prompt_tokens + completion_tokens) as tokens
  from usage_daily
  where day < (now() at time zone 'UTC')::date
  group by day
) d
window w as (order by day)
order by day desc;

-- 4. Error rate per model, split by error type (HAVING drops models with too few requests to judge)
select model_id,
       count(*) as requests,
       count(*) filter (where status = 429) as rate_limited,
       count(*) filter (where status = 500) as upstream_errors,
       count(*) filter (where status = 499) as client_disconnects,
       round(100.0 * count(*) filter (where status <> 200) / count(*), 2) as non_200_pct,
       round(100.0 * count(*) filter (where status >= 500) / count(*), 2) as server_error_pct
from usage_events
where created_at >= now() - interval '30 days'
group by model_id
having count(*) >= 100
order by server_error_pct desc;

-- 5. Latency percentiles per model (successful, uncached requests only: cache hits and 429s would drag them down)
select model_id,
       count(*) as requests,
       percentile_cont(0.50) within group (order by latency_ms)::int as p50_latency_ms,
       percentile_cont(0.95) within group (order by latency_ms)::int as p95_latency_ms,
       percentile_cont(0.99) within group (order by latency_ms)::int as p99_latency_ms,
       percentile_cont(0.95) within group (order by ttft_ms)::int as p95_ttft_ms
from usage_events
where status = 200 and not cached
  and created_at >= now() - interval '7 days'
group by model_id
order by p95_latency_ms desc;

-- 6. Orgs above 80% of their monthly token quota (month to date)
select o.name, o.monthly_token_quota,
       coalesce(sum(d.prompt_tokens + d.completion_tokens), 0) as tokens_mtd,
       round(100.0 * coalesce(sum(d.prompt_tokens + d.completion_tokens), 0) / o.monthly_token_quota, 1) as pct_used
from orgs o
left join usage_daily d
  on d.org_id = o.id
 and d.day >= date_trunc('month', now() at time zone 'UTC')::date
group by o.id
having coalesce(sum(d.prompt_tokens + d.completion_tokens), 0) > 0.8 * o.monthly_token_quota
order by pct_used desc;

-- 7. Keys that were never used (NOT EXISTS stops at the first matching row, via usage_key_time)
select k.prefix, k.name, p.name as project, o.name as org, k.created_at
from api_keys k
join projects p on p.id = k.project_id
join orgs o on o.id = p.org_id
where k.revoked_at is null
  and not exists (select 1 from usage_events e where e.api_key_id = k.id)
order by k.created_at;

-- 8. Busiest hours of the day (UTC, last 30 days)
select extract(hour from created_at at time zone 'UTC')::int as hour_utc,
       count(*) as requests,
       round(100.0 * count(*) / sum(count(*)) over (), 1) as pct_of_requests
from usage_events
where created_at >= now() - interval '30 days'
group by hour_utc
order by requests desc;

-- 9. Each project's share of its org's tokens (last 30 days)
select o.name as org, p.name as project, t.tokens,
       round(100.0 * t.tokens / nullif(sum(t.tokens) over (partition by t.org_id), 0), 1) as pct_of_org
from (
  select e.org_id, k.project_id, sum(e.prompt_tokens + e.completion_tokens) as tokens
  from usage_events e
  join api_keys k on k.id = e.api_key_id
  where e.created_at >= now() - interval '30 days'
  group by e.org_id, k.project_id
) t
join orgs o on o.id = t.org_id
join projects p on p.id = t.project_id
order by o.name, pct_of_org desc;

-- 10. First and last use per key (left join keeps unused keys, with nulls)
select k.prefix, k.name,
       min(e.created_at) as first_used,
       max(e.created_at) as last_used,
       count(e.request_id) as requests,
       max(e.created_at) is not distinct from k.last_used_at as last_used_matches
from api_keys k
left join usage_events e on e.api_key_id = k.id
group by k.id
order by last_used desc nulls last;

-- 11. 7-day rolling average of daily requests (smooths out weekday noise)
select day, requests,
       round(avg(requests) over (order by day rows between 6 preceding and current row), 0) as requests_7d_avg
from (select day, sum(requests) as requests from usage_daily group by day) d
order by day desc;

-- 12. Cache hit rate per model and the completion tokens it served without calling the model
select model_id,
       count(*) filter (where status = 200) as ok_requests,
       count(*) filter (where cached) as cache_hits,
       round(100.0 * count(*) filter (where cached) / nullif(count(*) filter (where status = 200), 0), 2) as hit_pct,
       coalesce(sum(completion_tokens) filter (where cached), 0) as tokens_served_from_cache
from usage_events
where created_at >= now() - interval '30 days'
group by model_id
order by hit_pct desc;

-- 13. Most used model per org (DISTINCT ON keeps the first row per org in ORDER BY order)
select distinct on (o.id)
       o.name as org, d.model_id,
       sum(d.prompt_tokens + d.completion_tokens) as tokens
from usage_daily d
join orgs o on o.id = d.org_id
where d.day >= (now() at time zone 'UTC')::date - 29
group by o.id, d.model_id
order by o.id, tokens desc;

-- 14. Members per org by role
select o.name as org,
       count(*) as members,
       count(*) filter (where m.role = 'owner') as owners,
       count(*) filter (where m.role = 'admin') as admins,
       count(*) filter (where m.role = 'member') as plain_members
from orgs o
join memberships m on m.org_id = o.id
group by o.id
order by members desc, org;

-- 15. Rollup check: usage_daily must match the raw events exactly (0 rows means consistent)
with raw as (
  select org_id, (created_at at time zone 'UTC')::date as day, model_id,
         count(*) as requests, sum(prompt_tokens) as prompt_tokens, sum(completion_tokens) as completion_tokens
  from usage_events
  group by 1, 2, 3
)
select coalesce(r.org_id, d.org_id) as org_id,
       coalesce(r.day, d.day) as day,
       coalesce(r.model_id, d.model_id) as model_id,
       r.requests as raw_requests, d.requests as rollup_requests
from raw r
full outer join usage_daily d using (org_id, day, model_id)
where (r.requests, r.prompt_tokens, r.completion_tokens)
      is distinct from (d.requests, d.prompt_tokens, d.completion_tokens);
