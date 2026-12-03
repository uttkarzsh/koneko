-- EXPLAIN experiments for the hot report query: "one org's usage over the last 7 days".
-- Run against a seeded database, three times, and read the third run (warm cache):
--   docker compose exec -T postgres psql -U kg -d konekogate < sql/explain.sql
--
-- Cases 2 and 3 change indexes inside a transaction and roll back.
-- Postgres DDL is transactional, so the schema is left exactly as it was.

select id as org_id from orgs order by name limit 1 \gset

\echo '=== 1. index (org_id, created_at): the one in 0001_init ==='
explain (analyze, buffers)
select model_id, sum(prompt_tokens + completion_tokens) as tokens
from usage_events
where org_id = :'org_id' and created_at >= now() - interval '7 days'
group by model_id;

\echo '=== 2. no index on org_id ==='
begin;
drop index usage_org_time;
explain (analyze, buffers)
select model_id, sum(prompt_tokens + completion_tokens) as tokens
from usage_events
where org_id = :'org_id' and created_at >= now() - interval '7 days'
group by model_id;
rollback;

\echo '=== 3. index (created_at, org_id): columns reversed ==='
begin;
drop index usage_org_time;
create index usage_time_org on usage_events (created_at, org_id);
analyze usage_events;
explain (analyze, buffers)
select model_id, sum(prompt_tokens + completion_tokens) as tokens
from usage_events
where org_id = :'org_id' and created_at >= now() - interval '7 days'
group by model_id;
rollback;

\echo '=== 4. same answer from the usage_daily rollup ==='
explain (analyze, buffers)
select model_id, sum(prompt_tokens + completion_tokens) as tokens
from usage_daily
where org_id = :'org_id' and day >= (now() at time zone 'UTC')::date - 7
group by model_id;

