"""Signup allowlist and blocklist: blocklist holds, allowlist overrides."""

from collections.abc import Generator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app import crud
from app.core.config import settings
from app.models import AuthTokenPurpose, User
from tests.utils.utils import random_email, random_lower_string

API = settings.API_V1_STR


@pytest.fixture
def domain(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> Generator[str]:
    """A fresh domain on the allowlist, removed afterwards."""
    name = f"{random_lower_string()}.com"
    r = client.post(
        f"{API}/signup-allowlist/",
        headers=superuser_token_headers,
        json={"pattern": f"@{name.upper()}", "note": "test"},
    )
    assert r.status_code == 200
    entry_id = r.json()["id"]
    yield name
    client.delete(f"{API}/signup-allowlist/{entry_id}", headers=superuser_token_headers)


@pytest.fixture
def blocklisted_domain(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> Generator[str]:
    """A fresh domain on the blocklist, removed afterwards."""
    name = f"{random_lower_string()}.com"
    r = client.post(
        f"{API}/signup-blocklist/",
        headers=superuser_token_headers,
        json={"pattern": f".{name.upper()}", "note": "test"},
    )
    assert r.status_code == 200
    entry_id = r.json()["id"]
    yield name
    client.delete(f"{API}/signup-blocklist/{entry_id}", headers=superuser_token_headers)


def _signup(client: TestClient, email: str, password: str) -> int:
    r = client.post(f"{API}/users/signup", json={"email": email, "password": password})
    return r.status_code


def _confirm(client: TestClient, db: Session, email: str) -> dict:
    user = crud.get_user_by_email(session=db, email=email)
    assert user is not None
    token = crud.create_auth_token(
        session=db, user=user, purpose=AuthTokenPurpose.ACTIVATE
    )
    r = client.get(f"{API}/users/activate", params={"token": token})
    assert r.status_code == 200
    return r.json()


def _login(client: TestClient, email: str, password: str):
    return client.post(
        f"{API}/login/access-token", data={"username": email, "password": password}
    )


def _user(db: Session, email: str) -> User:
    db.expire_all()
    user = crud.get_user_by_email(session=db, email=email)
    assert user is not None
    return user


def test_allowlisted_domain_activates_on_confirmation(
    client: TestClient, db: Session, domain: str
) -> None:
    email = f"alice+portal@{domain}"
    password = random_lower_string()
    assert _signup(client, email, password) == 200
    assert _login(client, email, password).json()["detail"] == "Inactive user"

    assert _confirm(client, db, email)["is_active"] is True
    user = _user(db, email)
    assert user.is_active and user.email_verified
    assert _login(client, email, password).status_code == 200


def test_unlisted_signup_activates_on_confirmation(
    client: TestClient, db: Session
) -> None:
    email = random_email()
    password = random_lower_string()
    assert _signup(client, email, password) == 200

    assert _confirm(client, db, email)["is_active"] is True
    user = _user(db, email)
    assert user.is_active and user.email_verified
    assert _login(client, email, password).status_code == 200


def test_blocklisted_signup_waits_for_admin_approval(
    client: TestClient,
    db: Session,
    superuser_token_headers: dict[str, str],
    blocklisted_domain: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = f"alice@{blocklisted_domain}"
    password = random_lower_string()
    assert _signup(client, email, password) == 200

    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(
        settings, "SIGNUP_APPROVAL_NOTIFY_EMAILS", ["a@example.com", "b@example.com"]
    )
    with patch("app.api.routes.users.send_email") as send:
        activation = _confirm(client, db, email)
    assert not activation["is_active"]
    assert "awaiting administrator approval" in activation["message"]
    assert sorted(c.kwargs["email_to"] for c in send.call_args_list) == [
        "a@example.com",
        "b@example.com",
    ]
    assert email in send.call_args.kwargs["subject"]

    user = _user(db, email)
    assert user.email_verified and not user.is_active
    r = _login(client, email, password)
    assert r.status_code == 400
    assert r.json()["detail"] == "Account awaiting administrator approval"

    r = client.get(
        f"{API}/users/",
        headers=superuser_token_headers,
        params={"pending": True, "limit": 1000},
    )
    pending = r.json()["data"]
    assert all(u["email_verified"] and not u["is_active"] for u in pending)
    assert email in {u["email"] for u in pending}

    r = client.patch(
        f"{API}/users/{user.id}",
        headers=superuser_token_headers,
        json={"is_active": True},
    )
    assert r.status_code == 200
    assert _login(client, email, password).status_code == 200


def test_allowlist_overrides_blocklist(
    client: TestClient,
    db: Session,
    superuser_token_headers: dict[str, str],
    blocklisted_domain: str,
) -> None:
    r = client.post(
        f"{API}/signup-allowlist/",
        headers=superuser_token_headers,
        json={"pattern": f"@{blocklisted_domain}"},
    )
    assert r.status_code == 200
    entry_id = r.json()["id"]
    try:
        email = f"alice@{blocklisted_domain}"
        password = random_lower_string()
        assert _signup(client, email, password) == 200
        assert _confirm(client, db, email)["is_active"] is True
        assert _login(client, email, password).status_code == 200
    finally:
        client.delete(
            f"{API}/signup-allowlist/{entry_id}", headers=superuser_token_headers
        )


def test_blocklisted_signup_sends_nothing_without_notify_list(
    client: TestClient,
    db: Session,
    blocklisted_domain: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = f"alice@{blocklisted_domain}"
    assert _signup(client, email, random_lower_string()) == 200
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(settings, "SIGNUP_APPROVAL_NOTIFY_EMAILS", [])
    with patch("app.api.routes.users.send_email") as send:
        assert _confirm(client, db, email)["is_active"] is False
    send.assert_not_called()


def test_admin_can_bypass_confirmation(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    email = random_email()
    password = random_lower_string()
    assert _signup(client, email, password) == 200
    user = _user(db, email)
    r = client.patch(
        f"{API}/users/{user.id}",
        headers=superuser_token_headers,
        json={"is_active": True, "email_verified": True},
    )
    assert r.status_code == 200
    assert r.json()["email_verified"] is True
    assert _login(client, email, password).status_code == 200


def test_signup_rejects_aliases_of_existing_mailbox(client: TestClient) -> None:
    local = random_lower_string()
    assert _signup(client, f"{local}@gmail.com", random_lower_string()) == 200
    dotted = f"{local[:3]}.{local[3:]}+again@googlemail.com"
    assert _signup(client, dotted, random_lower_string()) == 400

    other = f"{random_lower_string()}@example.org"
    assert _signup(client, other, random_lower_string()) == 200
    tagged = other.replace("@", "+second@")
    assert _signup(client, tagged.upper(), random_lower_string()) == 400


def test_allowlist_rejects_duplicates_and_malformed_patterns(
    client: TestClient, superuser_token_headers: dict[str, str], domain: str
) -> None:
    r = client.post(
        f"{API}/signup-allowlist/",
        headers=superuser_token_headers,
        json={"pattern": f"@{domain}"},
    )
    assert r.status_code == 400
    r = client.post(
        f"{API}/signup-allowlist/",
        headers=superuser_token_headers,
        json={"pattern": domain},
    )
    assert r.status_code == 400


def test_blocklist_rejects_duplicates_and_malformed_patterns(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    pattern = f"*.{random_lower_string()}.edu"
    r = client.post(
        f"{API}/signup-blocklist/",
        headers=superuser_token_headers,
        json={"pattern": pattern},
    )
    assert r.status_code == 200
    entry_id = r.json()["id"]
    try:
        duplicate = client.post(
            f"{API}/signup-blocklist/",
            headers=superuser_token_headers,
            json={"pattern": pattern},
        )
        assert duplicate.status_code == 400
        malformed = client.post(
            f"{API}/signup-blocklist/",
            headers=superuser_token_headers,
            json={"pattern": ".*"},
        )
        assert malformed.status_code == 400
    finally:
        client.delete(
            f"{API}/signup-blocklist/{entry_id}", headers=superuser_token_headers
        )


def test_allowlist_requires_permission(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    r = client.get(f"{API}/signup-allowlist/", headers=normal_user_token_headers)
    assert r.status_code == 403
    pattern = f"@{random_lower_string()}.com"
    r = client.post(
        f"{API}/signup-allowlist/",
        headers=normal_user_token_headers,
        json={"pattern": pattern},
    )
    assert r.status_code == 403
    assert crud.is_signup_allowlisted(session=db, email=f"x{pattern}") is False


def test_admin_approval_sends_email(
    client: TestClient,
    db: Session,
    superuser_token_headers: dict[str, str],
    blocklisted_domain: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = f"alice@{blocklisted_domain}"
    password = random_lower_string()
    assert _signup(client, email, password) == 200
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(settings, "SIGNUP_APPROVAL_NOTIFY_EMAILS", [])
    assert _confirm(client, db, email)["is_active"] is False
    user = _user(db, email)
    assert user.email_verified and not user.is_active

    with patch("app.api.routes.users.send_email") as send:
        r = client.patch(
            f"{API}/users/{user.id}",
            headers=superuser_token_headers,
            json={"is_active": True},
        )
    assert r.status_code == 200
    send.assert_called_once()
    assert send.call_args.kwargs["email_to"] == email
    assert "approved" in send.call_args.kwargs["subject"].lower()
    assert _login(client, email, password).status_code == 200


def test_blocklist_search_and_pagination(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    prefix = random_lower_string()
    ids: list[str] = []
    try:
        for index in range(3):
            r = client.post(
                f"{API}/signup-blocklist/",
                headers=superuser_token_headers,
                json={"pattern": f".{prefix}{index}.com"},
            )
            assert r.status_code == 200
            ids.append(r.json()["id"])

        r = client.get(
            f"{API}/signup-blocklist/",
            headers=superuser_token_headers,
            params={"q": prefix, "skip": 0, "limit": 2},
        )
        assert r.status_code == 200
        page = r.json()
        assert page["count"] == 3
        assert len(page["data"]) == 2

        r = client.get(
            f"{API}/signup-blocklist/",
            headers=superuser_token_headers,
            params={"q": prefix, "skip": 2, "limit": 2},
        )
        assert len(r.json()["data"]) == 1
    finally:
        for entry_id in ids:
            client.delete(
                f"{API}/signup-blocklist/{entry_id}", headers=superuser_token_headers
            )
