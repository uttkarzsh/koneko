from dataclasses import dataclass

import httpx


@dataclass
class Setup:
    admin: dict[str, str]  # JWT headers for the org owner
    org_id: str
    project_id: str
    key_id: str
    key: str

    @property
    def auth(self) -> dict[str, str]:
        return {"authorization": f"Bearer {self.key}"}


def login(c: httpx.Client, email: str) -> dict[str, str]:
    body = {"email": email, "password": "password-123"}
    assert c.post("/auth/register", json=body).status_code == 201
    token = c.post("/auth/login", json=body).json()["access_token"]
    return {"authorization": f"Bearer {token}"}


def setup(c: httpx.Client) -> Setup:
    admin = login(c, "owner@example.com")
    org = c.post("/admin/orgs", json={"name": "acme"}, headers=admin).json()
    project = c.post(f"/admin/orgs/{org['id']}/projects", json={"name": "p"}, headers=admin)
    key = c.post(f"/admin/projects/{project.json()['id']}/keys", json={"name": "k"}, headers=admin)
    assert key.status_code == 201
    return Setup(admin, org["id"], project.json()["id"], key.json()["id"], key.json()["key"])


def chat(
    c: httpx.Client, s: Setup, model: str, text: str = "a b c", **kw: object
) -> httpx.Response:
    body = {"model": model, "messages": [{"role": "user", "content": text}], **kw}
    return c.post("/v1/chat/completions", json=body, headers=s.auth)
