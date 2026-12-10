import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import crud
from app.core.config import settings
from app.core.security import create_access_token, verify_password
from app.models import (
    File,
    Run,
    RunStatus,
    Tool,
    ToolStatus,
    User,
    UserCreate,
)
from app.utils import generate_change_email_email
from tests.utils.user import create_random_user, user_authentication_headers
from tests.utils.utils import random_email, random_lower_string


def _create_owned_run_and_file(
    db: Session,
    user: User,
    tmp_path: Path,
    *,
    status: RunStatus = RunStatus.completed,
) -> tuple[Run, File, Path]:
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)

    run = Run(
        name=f"run-{random_lower_string()}",
        status=status,
        created_at=datetime.now(UTC).replace(tzinfo=None),
        params={},
        tool_id=tool.id,
        owner_id=user.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    location = tmp_path / f"{uuid.uuid4()}.txt"
    location.write_text("owned data")
    file = File(
        name=location.name,
        file_type="text",
        size=location.stat().st_size,
        saved=True,
        location=str(location),
        owner_id=user.id,
        run_id=run.id,
    )
    db.add(file)
    db.commit()
    db.refresh(file)
    return run, file, location


def test_get_users_superuser_me(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    r = client.get(f"{settings.API_V1_STR}/users/me", headers=superuser_token_headers)
    current_user = r.json()
    assert current_user
    assert current_user["is_active"] is True
    assert current_user["is_superuser"]
    assert current_user["email"] == settings.FIRST_SUPERUSER


def test_get_users_normal_user_me(
    client: TestClient, normal_user_token_headers: dict[str, str]
) -> None:
    r = client.get(f"{settings.API_V1_STR}/users/me", headers=normal_user_token_headers)
    current_user = r.json()
    assert current_user
    assert current_user["is_active"] is True
    assert current_user["is_superuser"] is False
    assert current_user["email"] == settings.EMAIL_TEST_USER


def test_stale_user_token_is_rejected_but_allows_anonymous_routes(
    client: TestClient,
) -> None:
    token = create_access_token(
        subject=uuid.uuid4(), expires_delta=timedelta(minutes=5)
    )
    headers = {"Authorization": f"Bearer {token}"}

    current_user = client.get(
        f"{settings.API_V1_STR}/users/me",
        headers=headers,
    )
    assert current_user.status_code == 401
    assert current_user.json() == {"detail": "Could not validate credentials"}

    tools = client.get(f"{settings.API_V1_STR}/tools/", headers=headers)
    assert tools.status_code == 200


def test_create_user_new_email(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    with (
        patch("app.utils.send_email", return_value=None),
        patch("app.core.config.settings.SMTP_HOST", "smtp.example.com"),
        patch("app.core.config.settings.SMTP_USER", "admin@example.com"),
    ):
        username = random_email()
        password = random_lower_string()
        data = {"email": username, "password": password}
        r = client.post(
            f"{settings.API_V1_STR}/users/",
            headers=superuser_token_headers,
            json=data,
        )
        assert 200 <= r.status_code < 300
        created_user = r.json()
        user = crud.get_user_by_email(session=db, email=username)
        assert user
        assert user.email == created_user["email"]


def test_get_existing_user_as_superuser(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = crud.create_user(session=db, user_create=user_in)
    user_id = user.id
    r = client.get(
        f"{settings.API_V1_STR}/users/{user_id}",
        headers=superuser_token_headers,
    )
    assert 200 <= r.status_code < 300
    api_user = r.json()
    existing_user = crud.get_user_by_email(session=db, email=username)
    assert existing_user
    assert existing_user.email == api_user["email"]


def test_get_non_existing_user_as_superuser(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    r = client.get(
        f"{settings.API_V1_STR}/users/{uuid.uuid4()}",
        headers=superuser_token_headers,
    )
    assert r.status_code == 404
    assert r.json() == {"detail": "User not found"}


def test_get_existing_user_current_user(client: TestClient, db: Session) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = crud.create_user(session=db, user_create=user_in)
    user_id = user.id

    login_data = {
        "username": username,
        "password": password,
    }
    r = client.post(f"{settings.API_V1_STR}/login/access-token", data=login_data)
    tokens = r.json()
    a_token = tokens["access_token"]
    headers = {"Authorization": f"Bearer {a_token}"}

    r = client.get(
        f"{settings.API_V1_STR}/users/{user_id}",
        headers=headers,
    )
    assert 200 <= r.status_code < 300
    api_user = r.json()
    existing_user = crud.get_user_by_email(session=db, email=username)
    assert existing_user
    assert existing_user.email == api_user["email"]


def test_get_existing_user_permissions_error(
    db: Session,
    client: TestClient,
    normal_user_token_headers: dict[str, str],
) -> None:
    user = create_random_user(db)

    r = client.get(
        f"{settings.API_V1_STR}/users/{user.id}",
        headers=normal_user_token_headers,
    )
    assert r.status_code == 403
    assert r.json() == {"detail": "The user doesn't have enough privileges"}


def test_get_non_existing_user_permissions_error(
    client: TestClient,
    normal_user_token_headers: dict[str, str],
) -> None:
    user_id = uuid.uuid4()

    r = client.get(
        f"{settings.API_V1_STR}/users/{user_id}",
        headers=normal_user_token_headers,
    )
    assert r.status_code == 403
    assert r.json() == {"detail": "The user doesn't have enough privileges"}


def test_create_user_existing_username(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    username = random_email()
    # username = email
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    crud.create_user(session=db, user_create=user_in)
    data = {"email": username, "password": password}
    r = client.post(
        f"{settings.API_V1_STR}/users/",
        headers=superuser_token_headers,
        json=data,
    )
    created_user = r.json()
    assert r.status_code == 400
    assert "_id" not in created_user


def test_create_user_by_normal_user(
    client: TestClient, normal_user_token_headers: dict[str, str]
) -> None:
    username = random_email()
    password = random_lower_string()
    data = {"email": username, "password": password}
    r = client.post(
        f"{settings.API_V1_STR}/users/",
        headers=normal_user_token_headers,
        json=data,
    )
    assert r.status_code == 403


def test_create_user_cannot_promote_to_superuser(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    """The create schema carries no is_superuser: a promoted-looking payload
    still yields an ordinary account."""
    username = random_email()
    password = random_lower_string()
    data = {"email": username, "password": password, "is_superuser": True}
    r = client.post(
        f"{settings.API_V1_STR}/users/",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 200
    created = r.json()
    assert created["is_superuser"] is False


def test_update_superuser_forbidden(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    """The superuser row is server-managed: users:update cannot modify it,
    not even its email, password or quotas, and not by the superuser itself."""
    me = client.get(f"{settings.API_V1_STR}/users/me", headers=superuser_token_headers)
    superuser_id = me.json()["id"]
    r = client.patch(
        f"{settings.API_V1_STR}/users/{superuser_id}",
        headers=superuser_token_headers,
        json={"email": random_email()},
    )
    assert r.status_code == 403
    assert r.json() == {"detail": "The superuser account is managed by the server"}


def test_delete_superuser_forbidden(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    """The superuser cannot be deleted through the API."""
    me = client.get(f"{settings.API_V1_STR}/users/me", headers=superuser_token_headers)
    superuser_id = me.json()["id"]
    r = client.delete(
        f"{settings.API_V1_STR}/users/{superuser_id}",
        headers=superuser_token_headers,
    )
    assert r.status_code == 403


def test_user_cannot_promote_self(
    client: TestClient, normal_user_token_headers: dict[str, str]
) -> None:
    """A normal account holds no users:update and cannot promote itself."""
    me = client.get(
        f"{settings.API_V1_STR}/users/me", headers=normal_user_token_headers
    )
    my_id = me.json()["id"]
    r = client.patch(
        f"{settings.API_V1_STR}/users/{my_id}",
        headers=normal_user_token_headers,
        json={"is_superuser": True},
    )
    assert r.status_code == 403


def test_retrieve_users(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    crud.create_user(session=db, user_create=user_in)

    username2 = random_email()
    password2 = random_lower_string()
    user_in2 = UserCreate(email=username2, password=password2)
    crud.create_user(session=db, user_create=user_in2)

    r = client.get(f"{settings.API_V1_STR}/users/", headers=superuser_token_headers)
    all_users = r.json()

    assert len(all_users["data"]) > 1
    assert "count" in all_users
    for item in all_users["data"]:
        assert "email" in item


def _email_enabled() -> Any:
    return patch("app.core.config.settings.SMTP_HOST", "smtp.example.com")


def _make_user_with_headers(
    client: TestClient, db: Session
) -> tuple[User, str, dict[str, str]]:
    password = random_lower_string()
    user = crud.create_user(
        session=db, user_create=UserCreate(email=random_email(), password=password)
    )
    headers = user_authentication_headers(
        client=client, email=user.email, password=password
    )
    return user, password, headers


def test_update_user_me_email_waits_for_confirmation(
    client: TestClient, db: Session
) -> None:
    user, _, headers = _make_user_with_headers(client, db)
    old_email = user.email
    new_email = random_email()
    with (
        _email_enabled(),
        patch("app.api.routes.users.send_email") as send,
        patch(
            "app.api.routes.users.generate_change_email_email",
            wraps=generate_change_email_email,
        ) as generate,
    ):
        r = client.patch(
            f"{settings.API_V1_STR}/users/me",
            headers=headers,
            json={"full_name": "Updated Name", "email": new_email},
        )
    assert r.status_code == 200
    # the name applies at once, the email only after confirmation
    assert r.json()["full_name"] == "Updated Name"
    assert r.json()["email"] == old_email
    db.refresh(user)
    assert user.email == old_email
    assert {call.kwargs["email_to"] for call in send.call_args_list} == {
        new_email,
        old_email,
    }
    token = generate.call_args.kwargs["token"]

    r = client.post(f"{settings.API_V1_STR}/users/confirm-email", json={"token": token})
    assert r.status_code == 200
    db.refresh(user)
    assert user.email == new_email
    assert user.email_verified is True
    # the session from before the change is signed out
    r = client.post(f"{settings.API_V1_STR}/login/test-token", headers=headers)
    assert r.status_code == 401
    # the link is single-use
    r = client.post(f"{settings.API_V1_STR}/users/confirm-email", json={"token": token})
    assert r.status_code == 400


def test_update_user_me_email_rejected_when_emails_disabled(
    client: TestClient, db: Session
) -> None:
    user, _, headers = _make_user_with_headers(client, db)
    old_email = user.email
    with patch("app.core.config.settings.SMTP_HOST", None):
        r = client.patch(
            f"{settings.API_V1_STR}/users/me",
            headers=headers,
            json={"email": random_email()},
        )
    assert r.status_code == 400
    db.refresh(user)
    assert user.email == old_email


def test_confirm_email_rejects_address_taken_since_the_request(
    client: TestClient, db: Session
) -> None:
    user, _, _ = _make_user_with_headers(client, db)
    old_email = user.email
    new_email = random_email()
    token = crud.create_email_change_token(session=db, user=user, new_email=new_email)
    crud.create_user(
        session=db,
        user_create=UserCreate(email=new_email, password=random_lower_string()),
    )

    r = client.post(f"{settings.API_V1_STR}/users/confirm-email", json={"token": token})
    assert r.status_code == 409
    db.refresh(user)
    assert user.email == old_email


def test_update_password_me_revokes_existing_sessions(
    client: TestClient, db: Session
) -> None:
    user, password, headers = _make_user_with_headers(client, db)
    new_password = random_lower_string()
    r = client.patch(
        f"{settings.API_V1_STR}/users/me/password",
        headers=headers,
        json={"current_password": password, "new_password": new_password},
    )
    assert r.status_code == 200
    assert r.json()["message"] == "Password updated successfully"
    db.refresh(user)
    verified, _ = verify_password(new_password, user.hashed_password)
    assert verified

    # the token used for the change is dead, a fresh login works
    r = client.post(f"{settings.API_V1_STR}/login/test-token", headers=headers)
    assert r.status_code == 401
    new_headers = user_authentication_headers(
        client=client, email=user.email, password=new_password
    )
    r = client.post(f"{settings.API_V1_STR}/login/test-token", headers=new_headers)
    assert r.status_code == 200


def test_update_password_me_incorrect_password(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    new_password = random_lower_string()
    data = {"current_password": new_password, "new_password": new_password}
    r = client.patch(
        f"{settings.API_V1_STR}/users/me/password",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 400
    updated_user = r.json()
    assert updated_user["detail"] == "Incorrect password"


def test_update_user_me_email_exists(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = crud.create_user(session=db, user_create=user_in)

    data = {"email": user.email}
    with _email_enabled(), patch("app.api.routes.users.send_email") as send:
        r = client.patch(
            f"{settings.API_V1_STR}/users/me",
            headers=normal_user_token_headers,
            json=data,
        )
    assert r.status_code == 409
    assert r.json()["detail"] == "User with this email already exists"
    send.assert_not_called()


def test_update_password_me_same_password_error(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    data = {
        "current_password": settings.FIRST_SUPERUSER_PASSWORD,
        "new_password": settings.FIRST_SUPERUSER_PASSWORD,
    }
    r = client.patch(
        f"{settings.API_V1_STR}/users/me/password",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 400
    updated_user = r.json()
    assert (
        updated_user["detail"] == "New password cannot be the same as the current one"
    )


def test_register_user(client: TestClient, db: Session) -> None:
    username = random_email()
    password = random_lower_string()
    full_name = random_lower_string()
    data = {"email": username, "password": password, "full_name": full_name}
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json=data,
    )
    assert r.status_code == 200
    created_user = r.json()
    assert created_user["email"] == username
    assert created_user["full_name"] == full_name

    user_query = select(User).where(User.email == username)
    user_db = db.exec(user_query).first()
    assert user_db
    assert user_db.email == username
    assert user_db.full_name == full_name
    verified, _ = verify_password(password, user_db.hashed_password)
    assert verified


def test_register_user_already_exists_error(client: TestClient) -> None:
    password = random_lower_string()
    full_name = random_lower_string()
    data = {
        "email": settings.FIRST_SUPERUSER,
        "password": password,
        "full_name": full_name,
    }
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json=data,
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "The user with this email already exists in the system"


def test_register_user_rejected_when_registration_closed(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "USERS_OPEN_REGISTRATION", False)
    data = {
        "email": random_email(),
        "password": random_lower_string(),
        "full_name": random_lower_string(),
    }
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json=data,
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "Registration is closed"


def test_register_user_enforces_turnstile_action(
    client: TestClient, monkeypatch
) -> None:
    """The configured TURNSTILE_ACTION reaches the siteverify comparison."""
    monkeypatch.setattr(settings, "TURNSTILE_SECRET_KEY", "test-secret")
    monkeypatch.setattr(settings, "TURNSTILE_HOSTNAMES", "localhost")
    data = {
        "email": random_email(),
        "password": random_lower_string(),
        "full_name": random_lower_string(),
        "turnstile_token": "stub-token",
    }

    class FakeTurnstileResponse:
        def __init__(self, action: str) -> None:
            self.action = action

        def json(self) -> dict:
            return {
                "success": True,
                "action": self.action,
                "hostname": "localhost",
                "metadata": {},
            }

    def siteverify(action: str):
        def fake_post(_url: str, **_kwargs):
            return FakeTurnstileResponse(action)

        return fake_post

    # A token solved for a different widget is refused...
    with patch(
        "app.core.turnstile.httpx.post",
        side_effect=siteverify("another-widget"),
    ):
        r = client.post(
            f"{settings.API_V1_STR}/users/signup",
            json=data,
        )
        assert r.status_code == 403
        assert r.json()["detail"] == "Turnstile was solved for a different action"

    # ...a token solved for the configured action passes.
    with patch(
        "app.core.turnstile.httpx.post",
        side_effect=siteverify(settings.TURNSTILE_ACTION),
    ):
        r = client.post(
            f"{settings.API_V1_STR}/users/signup",
            json=data,
        )
        assert r.status_code == 200


def test_update_user(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = crud.create_user(session=db, user_create=user_in)

    data = {"full_name": "Updated_full_name"}
    r = client.patch(
        f"{settings.API_V1_STR}/users/{user.id}",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 200
    updated_user = r.json()

    assert updated_user["full_name"] == "Updated_full_name"

    user_query = select(User).where(User.email == username)
    user_db = db.exec(user_query).first()
    db.refresh(user_db)
    assert user_db
    assert user_db.full_name == "Updated_full_name"


def test_update_user_not_exists(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    data = {"full_name": "Updated_full_name"}
    r = client.patch(
        f"{settings.API_V1_STR}/users/{uuid.uuid4()}",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "The user with this id does not exist in the system"


def test_update_user_email_exists(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = crud.create_user(session=db, user_create=user_in)

    username2 = random_email()
    password2 = random_lower_string()
    user_in2 = UserCreate(email=username2, password=password2)
    user2 = crud.create_user(session=db, user_create=user_in2)

    data = {"email": user2.email}
    r = client.patch(
        f"{settings.API_V1_STR}/users/{user.id}",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "User with this email already exists"


def test_delete_user_me(client: TestClient, db: Session) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = crud.create_user(session=db, user_create=user_in)
    user_id = user.id

    login_data = {
        "username": username,
        "password": password,
    }
    r = client.post(f"{settings.API_V1_STR}/login/access-token", data=login_data)
    tokens = r.json()
    a_token = tokens["access_token"]
    headers = {"Authorization": f"Bearer {a_token}"}

    r = client.delete(
        f"{settings.API_V1_STR}/users/me",
        headers=headers,
    )
    assert r.status_code == 200
    deleted_user = r.json()
    assert deleted_user["message"] == "User deleted successfully"
    result = db.exec(select(User).where(User.id == user_id)).first()
    assert result is None

    user_query = select(User).where(User.id == user_id)
    user_db = db.execute(user_query).first()
    assert user_db is None


def test_delete_user_me_cascades_owned_runs_and_files(
    client: TestClient, db: Session, tmp_path: Path
) -> None:
    username = random_email()
    password = random_lower_string()
    user = crud.create_user(
        session=db, user_create=UserCreate(email=username, password=password)
    )
    run, file, location = _create_owned_run_and_file(db, user, tmp_path)
    user_id, run_id, file_id = user.id, run.id, file.id
    headers = user_authentication_headers(
        client=client, email=username, password=password
    )

    r = client.delete(f"{settings.API_V1_STR}/users/me", headers=headers)

    assert r.status_code == 200
    db.expire_all()
    assert db.exec(select(User).where(User.id == user_id)).first() is None
    assert db.exec(select(Run).where(Run.id == run_id)).first() is None
    assert db.exec(select(File).where(File.id == file_id)).first() is None
    assert not location.exists()


def test_delete_user_me_rejects_active_runs(
    client: TestClient, db: Session, tmp_path: Path
) -> None:
    username = random_email()
    password = random_lower_string()
    user = crud.create_user(
        session=db, user_create=UserCreate(email=username, password=password)
    )
    run, file, location = _create_owned_run_and_file(
        db, user, tmp_path, status=RunStatus.running
    )
    headers = user_authentication_headers(
        client=client, email=username, password=password
    )

    r = client.delete(f"{settings.API_V1_STR}/users/me", headers=headers)

    assert r.status_code == 409
    assert r.json()["detail"] == ("Cancel active runs before deleting this account.")
    assert db.exec(select(User).where(User.id == user.id)).first() is not None

    db.delete(file)
    db.delete(run)
    db.delete(user)
    db.commit()
    location.unlink(missing_ok=True)


def test_delete_user_me_as_superuser(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    r = client.delete(
        f"{settings.API_V1_STR}/users/me",
        headers=superuser_token_headers,
    )
    assert r.status_code == 403
    response = r.json()
    assert response["detail"] == "Super users are not allowed to delete themselves"


def test_delete_user_super_user(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = crud.create_user(session=db, user_create=user_in)
    user_id = user.id
    r = client.delete(
        f"{settings.API_V1_STR}/users/{user_id}",
        headers=superuser_token_headers,
    )
    assert r.status_code == 200
    deleted_user = r.json()
    assert deleted_user["message"] == "User deleted successfully"
    result = db.exec(select(User).where(User.id == user_id)).first()
    assert result is None


def test_delete_user_super_user_cascades_owned_runs_and_files(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
    tmp_path: Path,
) -> None:
    user = create_random_user(db)
    run, file, location = _create_owned_run_and_file(db, user, tmp_path)
    user_id, run_id, file_id = user.id, run.id, file.id

    r = client.delete(
        f"{settings.API_V1_STR}/users/{user_id}",
        headers=superuser_token_headers,
    )

    assert r.status_code == 200
    db.expire_all()
    assert db.exec(select(User).where(User.id == user_id)).first() is None
    assert db.exec(select(Run).where(Run.id == run_id)).first() is None
    assert db.exec(select(File).where(File.id == file_id)).first() is None
    assert not location.exists()


def test_delete_user_not_found(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    r = client.delete(
        f"{settings.API_V1_STR}/users/{uuid.uuid4()}",
        headers=superuser_token_headers,
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "User not found"


def test_delete_user_current_super_user_error(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    super_user = crud.get_user_by_email(session=db, email=settings.FIRST_SUPERUSER)
    assert super_user
    user_id = super_user.id

    r = client.delete(
        f"{settings.API_V1_STR}/users/{user_id}",
        headers=superuser_token_headers,
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "The superuser account is managed by the server"


def test_delete_user_without_privileges(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = crud.create_user(session=db, user_create=user_in)

    r = client.delete(
        f"{settings.API_V1_STR}/users/{user.id}",
        headers=normal_user_token_headers,
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "Missing permission: users:delete"
