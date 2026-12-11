from dataclasses import dataclass

from konekogate.db import DbConn


@dataclass(slots=True, frozen=True)
class Model:
    id: str
    provider: str
    context_window: int


@dataclass(slots=True, frozen=True)
class ListedModel:
    id: str
    created: int
    owned_by: str


async def resolve(conn: DbConn, name: str) -> Model | None:
    """Accepts a real model id or an alias ('fast' -> tinyllama:latest)."""
    row = await conn.fetchrow(
        """
        select id, provider, context_window
        from models
        where enabled
          and id = coalesce((select model_id from model_aliases where alias = $1), $1)
        """,
        name,
    )
    return Model(**dict(row.items())) if row else None


async def list_enabled(conn: DbConn) -> list[ListedModel]:
    rows = await conn.fetch(
        """
        select id, extract(epoch from created_at)::bigint as created, provider as owned_by
        from models where enabled
        union all
        select a.alias, extract(epoch from m.created_at)::bigint, 'konekogate'
        from model_aliases a join models m on m.id = a.model_id
        where m.enabled
        order by 1
        """
    )
    return [ListedModel(**dict(r.items())) for r in rows]
