"""init

Revision ID: 0001
Revises:
Create Date: 2026-12-02 16:35:18.622961

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE: list[str] = [
    # --- tenancy ---
    """
    create table orgs (
      id uuid primary key default gen_random_uuid(),
      name text not null,
      monthly_token_quota bigint not null default 10000000,
      created_at timestamptz not null default now()
    )
    """,
    """
    create table users (
      id uuid primary key default gen_random_uuid(),
      email text not null,
      password_hash text not null,
      created_at timestamptz not null default now()
    )
    """,
    "create unique index users_email_lower on users (lower(email))",
    """
    create table memberships (
      org_id uuid not null references orgs(id) on delete cascade,
      user_id uuid not null references users(id) on delete cascade,
      role text not null check (role in ('owner', 'admin', 'member')),
      created_at timestamptz not null default now(),
      primary key (org_id, user_id)
    )
    """,
    "create index memberships_user on memberships (user_id)",
    """
    create table projects (
      id uuid primary key default gen_random_uuid(),
      org_id uuid not null references orgs(id) on delete cascade,
      name text not null,
      created_at timestamptz not null default now(),
      unique (org_id, name)
    )
    """,
    # --- models ---
    """
    create table models (
      id text primary key,
      provider text not null check (provider in ('ollama', 'mock')),
      context_window int not null check (context_window > 0),
      enabled boolean not null default true,
      created_at timestamptz not null default now()
    )
    """,
    """
    create table model_aliases (
      alias text primary key,
      model_id text not null references models(id)
    )
    """,
    # --- keys ---
    """
    create table api_keys (
      id uuid primary key default gen_random_uuid(),
      project_id uuid not null references projects(id) on delete cascade,
      name text not null,
      prefix text not null,
      key_hash bytea not null unique,
      rpm_limit int not null default 60,
      tpm_limit int not null default 40000,
      max_concurrency int not null default 4,
      revoked_at timestamptz,
      last_used_at timestamptz,
      created_at timestamptz not null default now()
    )
    """,
    "create index api_keys_project on api_keys (project_id)",
    # --- usage ---
    """
    create table usage_events (
      request_id uuid primary key,
      api_key_id uuid not null references api_keys(id),
      org_id uuid not null,
      model_id text not null,
      prompt_tokens int not null,
      completion_tokens int not null,
      status smallint not null,
      error_code text,
      cached boolean not null default false,
      ttft_ms int,
      latency_ms int not null,
      created_at timestamptz not null
    )
    """,
    "create index usage_org_time on usage_events (org_id, created_at)",
    "create index usage_key_time on usage_events (api_key_id, created_at)",
    """
    create table usage_daily (
      org_id uuid,
      day date,
      model_id text,
      requests bigint not null,
      prompt_tokens bigint not null,
      completion_tokens bigint not null,
      primary key (org_id, day, model_id)
    )
    """,
    # --- reference data (every environment needs it) ---
    """
    insert into models (id, provider, context_window) values
      ('qwen2.5:1.5b', 'ollama', 8192),
      ('tinyllama:latest', 'ollama', 2048),
      ('mock-echo', 'mock', 8192),
      ('mock-slow', 'mock', 8192),
      ('mock-fail-after-5', 'mock', 8192),
      ('mock-hang', 'mock', 8192),
      ('mock-500', 'mock', 8192)
    """,
    """
    insert into model_aliases (alias, model_id) values
      ('default', 'qwen2.5:1.5b'),
      ('smart', 'qwen2.5:1.5b'),
      ('fast', 'tinyllama:latest')
    """,
]


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute(
        "drop table usage_daily, usage_events, api_keys, model_aliases, models, "
        "projects, memberships, users, orgs"
    )
