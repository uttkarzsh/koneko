"""Elasticsearch log indexing and search, against a real single-node ES."""

import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from elasticsearch import AsyncElasticsearch
from testcontainers.community.elasticsearch import ElasticSearchContainer

from konekogate.db.repositories.usage import UsageEvent
from konekogate.services import logs

pytestmark = pytest.mark.anyio


@pytest.fixture(scope="module")
def es_url() -> Iterator[str]:
    image = "docker.elastic.co/elasticsearch/elasticsearch:9.5.1"
    with ElasticSearchContainer(image, mem_limit="1g") as es:
        yield f"http://{es.get_container_host_ip()}:{es.get_exposed_port(9200)}"


@pytest.fixture
async def es(es_url: str) -> AsyncIterator[AsyncElasticsearch]:
    client = AsyncElasticsearch(es_url)
    await logs.ensure_template(client)
    yield client
    await client.close()


def event(org: uuid.UUID, key: uuid.UUID, status: int, minutes_ago: int) -> UsageEvent:
    created = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    code = "rate_limit_exceeded" if status == 429 else None
    return UsageEvent(uuid.uuid4(), key, org, "mock-echo", 5, 5, status, code, 3, 9, created)


async def test_index_is_idempotent_and_search_filters(es: AsyncElasticsearch) -> None:
    org, other_org, key_x, key_y = (uuid.uuid4() for _ in range(4))
    events = [
        event(org, key_x, 429, 5),
        event(org, key_x, 429, 10),
        event(org, key_x, 200, 15),
        event(org, key_y, 429, 20),
        event(org, key_x, 429, 120),  # older than an hour
        event(other_org, key_x, 429, 5),  # another org: must never show up
    ]
    await logs.index_events(es, events)
    await logs.index_events(es, events)  # redelivered batch: same _ids, no duplicates
    await es.indices.refresh(index="kg-logs-*")

    total = await es.count(index="kg-logs-*", query={"term": {"org_id": str(org)}})
    assert total["count"] == 5

    # "429s for key X in the last hour"
    hour_ago = datetime.now(UTC) - timedelta(hours=1)
    found, cursor = await logs.search(es, org, status=429, key_id=key_x, since=hour_ago)
    assert [f["request_id"] for f in found] == [
        str(events[0].request_id),
        str(events[1].request_id),
    ]
    assert cursor is None


async def test_search_after_pages_through_everything(es: AsyncElasticsearch) -> None:
    org, key = uuid.uuid4(), uuid.uuid4()
    events = [event(org, key, 200, minutes_ago=i) for i in range(7)]
    await logs.index_events(es, events)
    await es.indices.refresh(index="kg-logs-*")

    seen: list[str] = []
    page, cursor = await logs.search(es, org, size=3)
    seen += [p["request_id"] for p in page]
    while cursor:
        page, cursor = await logs.search(es, org, size=3, after=cursor)
        seen += [p["request_id"] for p in page]
    assert seen == [str(e.request_id) for e in events]  # newest first, none missed or repeated
