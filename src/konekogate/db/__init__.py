from typing import TYPE_CHECKING

import asyncpg
from asyncpg.pool import PoolConnectionProxy

# asyncpg's classes are generic only in the type stubs, not at runtime.
if TYPE_CHECKING:
    DbConn = PoolConnectionProxy[asyncpg.Record]
    DbPool = asyncpg.Pool[asyncpg.Record]
else:
    DbConn = PoolConnectionProxy
    DbPool = asyncpg.Pool
