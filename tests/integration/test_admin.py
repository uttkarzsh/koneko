import hashlib

import httpx

from tests.conftest import sql
from tests.integration.helpers import chat, login, setup


def test_key_plaintext_is_shown_once_and_only_its_hash_is_stored(
    client: httpx.Client, db_url: str
) -> None:
    s = setup(client)
    listed = client.get(f"/admin/projects/{s.project_id}/keys", headers=s.admin).json()
    assert "key" not in listed[0]
    stored = sql(db_url, "select key_hash from api_keys")[0]["key_hash"]
    assert stored == hashlib.sha256(s.key.encode()).digest()


def test_member_cannot_create_keys_and_outsiders_see_nothing(client: httpx.Client) -> None:
    s = setup(client)
    member = login(client, "member@example.com")
    client.post(
        f"/admin/orgs/{s.org_id}/members",
        json={"email": "member@example.com", "role": "member"},
        headers=s.admin,
    )
    keys_url = f"/admin/projects/{s.project_id}/keys"
    assert client.post(keys_url, json={"name": "x"}, headers=member).status_code == 403
    outsider = login(client, "outsider@example.com")
    assert client.post(keys_url, json={"name": "x"}, headers=outsider).status_code == 404


def test_revoked_key_is_rejected_at_once(client: httpx.Client) -> None:
    s = setup(client)
    assert chat(client, s, "mock-echo").status_code == 200  # now cached in Redis
    assert client.delete(f"/admin/keys/{s.key_id}", headers=s.admin).status_code == 200
    r = chat(client, s, "mock-echo")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_api_key"


def test_v1_needs_an_api_key(client: httpx.Client) -> None:
    s = setup(client)
    assert client.get("/v1/models").status_code == 401
    assert client.get("/v1/models", headers=s.admin).status_code == 401  # a JWT is not a key
