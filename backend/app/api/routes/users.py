import logging
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, func, select

from app import crud
from app.api.deps import CurrentUser, SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.core.config import settings
from app.core.rate_limit import check_rate_limit, effective_limit
from app.core.rbac import (
    effective_permission_names,
    has_permission,
)
from app.core.security import get_password_hash, verify_password
from app.core.turnstile import verify_turnstile
from app.models import (
    AccountActivation,
    AuthTokenPurpose,
    EmailChangeConfirm,
    File,
    Message,
    Run,
    UpdatePassword,
    User,
    UserCreate,
    UserFavouriteToolsLink,
    UserMe,
    UserPermission,
    UserPublic,
    UserRegister,
    UserRole,
    UsersPublic,
    UserUpdate,
    UserUpdateMe,
)
from app.utils import (
    generate_account_activation_email,
    generate_account_approved_email,
    generate_change_email_email,
    generate_email_change_notice_email,
    generate_new_account_email,
    generate_signup_pending_approval_email,
    send_email,
)

PENDING_APPROVAL_MESSAGE = (
    "Email confirmed. Your account is awaiting administrator approval."
)

router = PermissionAPIRouter(resource="users")

logger = logging.getLogger(__name__)


def _delete_user_with_owned_data(*, session: SessionDep, user: User) -> None:
    """
    Delete a user together with the runs and files they own.

    Runs and files keep a hard reference to their owner, so they cannot be left
    behind or set to NULL. Stored file contents are removed after the rows are
    committed. Files owned by someone else are detached rather than deleted.
    """
    active_runs = session.exec(
        select(func.count())
        .select_from(Run)
        .where(
            Run.owner_id == user.id,
            Run.status.in_(["pending", "running"]),
        )
    ).one()
    if active_runs:
        raise HTTPException(
            status_code=409,
            detail="Cancel active runs before deleting this account.",
        )

    run_ids = session.exec(select(Run.id).where(Run.owner_id == user.id)).all()
    file_ids = session.exec(select(File.id).where(File.owner_id == user.id)).all()
    locations = session.exec(
        select(File.location).where(
            File.owner_id == user.id, File.location.is_not(None)
        )
    ).all()

    # A shared run may be given another user's saved input file; only output
    # files belong to the run. Detach anything foreign that still points at a
    # row about to disappear, so the foreign row survives.
    if run_ids:
        session.exec(
            update(File)
            .where(col(File.run_id).in_(run_ids), col(File.owner_id) != user.id)
            .values(run_id=None)
        )
    if file_ids:
        session.exec(
            update(File)
            .where(File.parent_id.in_(file_ids), File.owner_id != user.id)
            .values(parent_id=None)
        )

    session.exec(delete(File).where(File.owner_id == user.id))
    session.exec(delete(Run).where(Run.owner_id == user.id))
    session.exec(
        delete(UserFavouriteToolsLink).where(UserFavouriteToolsLink.user_id == user.id)
    )
    session.exec(delete(UserRole).where(UserRole.user_id == user.id))
    session.exec(delete(UserPermission).where(UserPermission.user_id == user.id))
    user_id = user.id
    session.delete(user)
    session.commit()

    for location in locations:
        try:
            Path(location).unlink(missing_ok=True)
        except OSError:
            logger.warning(
                "Could not remove stored file %s of deleted user %s",
                location,
                user_id,
            )


@router.get("/", action="list", response_model=UsersPublic)
def read_users(
    session: SessionDep, skip: int = 0, limit: int = 100, pending: bool = False
) -> Any:
    """
    Retrieve users, newest first.

    The order matters to the admin table: it asks for a page of users and
    filters them in the browser, so without it a new account can fall outside
    the page and be impossible to find. `pending` keeps only accounts that
    confirmed their email and await admin approval.
    """

    count_statement = select(func.count()).select_from(User)
    statement = select(User)
    if pending:
        is_pending = (
            col(User.email_verified).is_(True),
            col(User.is_active).is_(False),
        )
        count_statement = count_statement.where(*is_pending)
        statement = statement.where(*is_pending)
    count = session.exec(count_statement).one()

    statement = statement.order_by(User.created_at.desc()).offset(skip).limit(limit)
    users = session.exec(statement).all()

    return UsersPublic(data=users, count=count)


@router.post("/", response_model=UserPublic)
def create_user(*, session: SessionDep, user_in: UserCreate) -> Any:
    """
    Create new user.
    """
    user = crud.get_user_by_mailbox(session=session, email=user_in.email)
    if user:
        raise HTTPException(
            status_code=400,
            detail="The user with this email already exists in the system.",
        )

    user = crud.create_user(session=session, user_create=user_in)
    if settings.emails_enabled and user_in.email:
        password_reset_token = crud.create_auth_token(
            session=session, user=user, purpose=AuthTokenPurpose.RESET
        )
        email_data = generate_new_account_email(
            email_to=user_in.email, username=user_in.email, token=password_reset_token
        )
        send_email(
            email_to=user_in.email,
            subject=email_data.subject,
            html_content=email_data.html_content,
        )
    return user


@router.patch("/me", action="update_self", response_model=UserPublic)
def update_user_me(
    *, session: SessionDep, user_in: UserUpdateMe, current_user: CurrentUser
) -> Any:
    """
    Update own user.

    A new email is not applied here: a single-use confirmation link goes to
    the new address (and a notice to the current one), and the change takes
    effect through POST /users/confirm-email. The response still carries the
    current email until then.
    """
    user_data = user_in.model_dump(exclude_unset=True)
    new_email = user_data.pop("email", None)
    if new_email == current_user.email:
        new_email = None
    if new_email is not None:
        if not settings.emails_enabled:
            raise HTTPException(
                status_code=400,
                detail="Changing your email needs a confirmation email, but "
                "email is not configured on this server. Ask an administrator "
                "to change it.",
            )
        existing_user = crud.get_user_by_mailbox(session=session, email=new_email)
        if existing_user and existing_user.id != current_user.id:
            raise HTTPException(
                status_code=409, detail="User with this email already exists"
            )
        check_rate_limit(
            effective_limit(settings.RATE_LIMIT_EMAIL_CHANGE),
            str(current_user.id),
            "email-change",
        )
    current_user.sqlmodel_update(user_data)
    session.add(current_user)
    if new_email is None:
        session.commit()
    else:
        # Commits the profile update together with the token.
        token = crud.create_email_change_token(
            session=session, user=current_user, new_email=new_email
        )
        confirmation = generate_change_email_email(
            email_to=new_email, username=current_user.email, token=token
        )
        send_email(
            email_to=new_email,
            subject=confirmation.subject,
            html_content=confirmation.html_content,
        )
        notice = generate_email_change_notice_email(
            email_to=current_user.email, new_email=new_email
        )
        send_email(
            email_to=current_user.email,
            subject=notice.subject,
            html_content=notice.html_content,
        )
    session.refresh(current_user)
    return current_user


@router.post("/confirm-email", public=True, response_model=Message)
def confirm_email(session: SessionDep, body: EmailChangeConfirm) -> Any:
    """
    Apply a pending email change from the link sent to the new address.

    The token is random, single-use and stored server-side (hashed). Applying
    the change signs the account out everywhere and voids its other emailed
    links, which were addressed to the old email.
    """
    consumed = crud.consume_email_change_token(session=session, token=body.token)
    # same response for unknown / expired / replayed / wrong-purpose / inactive
    if consumed is None or not consumed[0].is_active:
        raise HTTPException(status_code=400, detail="Invalid or expired token")
    user, new_email = consumed
    existing_user = crud.get_user_by_mailbox(session=session, email=new_email)
    if existing_user and existing_user.id != user.id:
        raise HTTPException(
            status_code=409, detail="User with this email already exists"
        )
    crud.revoke_user_access(session=session, user=user)
    user.email = new_email
    user.email_verified = True
    session.add(user)
    try:
        session.commit()
    except IntegrityError as exc:
        # Another account took the mailbox after the check above.
        session.rollback()
        raise HTTPException(
            status_code=409, detail="User with this email already exists"
        ) from exc
    return Message(message="Email updated. Please log in with your new email.")


@router.patch("/me/password", action="update_self", response_model=Message)
def update_password_me(
    *, session: SessionDep, body: UpdatePassword, current_user: CurrentUser
) -> Any:
    """
    Update own password.

    Signs the account out everywhere, including the session making this
    request, and voids its outstanding emailed links.
    """
    password_verified, _ = verify_password(
        body.current_password, current_user.hashed_password
    )
    if not password_verified:
        raise HTTPException(status_code=400, detail="Incorrect password")
    if body.current_password == body.new_password:
        raise HTTPException(
            status_code=400, detail="New password cannot be the same as the current one"
        )
    crud.revoke_user_access(session=session, user=current_user)
    current_user.hashed_password = get_password_hash(body.new_password)
    session.add(current_user)
    session.commit()
    return Message(message="Password updated successfully")


@router.get("/me", response_model=UserMe, public=True)
def read_user_me(current_user: CurrentUser, session: SessionDep) -> Any:
    """
    Get current user, with the permissions they hold.

    The permissions are read from the database, not the token, so a change
    takes effect on the next request.
    """
    return UserMe(
        **UserPublic.model_validate(current_user).model_dump(),
        permissions=sorted(effective_permission_names(session, current_user)),
    )


@router.delete("/me", action="delete_self", response_model=Message)
def delete_user_me(session: SessionDep, current_user: CurrentUser) -> Any:
    """
    Delete own user.
    """
    if current_user.is_superuser:
        raise HTTPException(
            status_code=403, detail="Super users are not allowed to delete themselves"
        )
    _delete_user_with_owned_data(session=session, user=current_user)
    return Message(message="User deleted successfully")


@router.post("/signup", public=True, response_model=UserPublic)
def register_user(session: SessionDep, user_in: UserRegister, request: Request) -> Any:
    """
    Register a new inactive user and send them an account activation email.

    Two addresses on one mailbox (user+tag@, Gmail dot variants) count as the
    same account.
    """
    if not settings.USERS_OPEN_REGISTRATION:
        raise HTTPException(status_code=403, detail="Registration is closed")
    # The signup bucket is a single global counter shared by every account: an
    # email can enroll at most once, so keying by email would only count doomed
    # re-submissions. This bounds the deployment-wide account-creation rate.
    check_rate_limit(
        effective_limit(settings.RATE_LIMIT_SIGNUP),
        "all",
        "signup",
    )
    # Only asks for anything when a Turnstile secret key is configured. The
    # expected action is enforced so a token solved for another widget cannot
    # be reused here.
    verify_turnstile(
        user_in.turnstile_token,
        request.client.host if request.client else None,
        action=settings.TURNSTILE_ACTION,
    )
    existing_user = crud.get_user_by_mailbox(session=session, email=user_in.email)
    if existing_user:
        raise HTTPException(
            status_code=400,
            detail="The user with this email already exists in the system",
        )

    user_create = UserCreate.model_validate(user_in)
    user_create.is_active = False
    user_create.email_verified = False
    try:
        user = crud.create_user(session=session, user_create=user_create)
    except IntegrityError:
        # The existence check above is not atomic: two concurrent signups for
        # the same new email can both pass it, and one loses the unique-index
        # insert here. Surface that as the same clean 400 as a plain duplicate.
        session.rollback()
        raise HTTPException(
            status_code=400,
            detail="The user with this email already exists in the system",
        )

    if settings.emails_enabled and user.email:
        activation_token = crud.create_auth_token(
            session=session, user=user, purpose=AuthTokenPurpose.ACTIVATE
        )
        email_data = generate_account_activation_email(
            email_to=user.email,
            username=user.email,
            token=activation_token,
        )
        send_email(
            email_to=user.email,
            subject=email_data.subject,
            html_content=email_data.html_content,
        )

    return user


@router.get("/activate", public=True)
def activate_account(token: str, session: SessionDep) -> AccountActivation:
    """
    Confirm a user's email from the activation link.

    The token is random, single-use and stored server-side (hashed), so it
    cannot be forged and a replay (or a token from the password-reset flow)
    is rejected. Addresses on the signup allowlist are activated at once, even
    when the blocklist also matches. Every other address activates on
    confirmation too, unless the blocklist holds it for admin approval; the
    addresses in SIGNUP_APPROVAL_NOTIFY_EMAILS are told about those.
    """
    user = crud.consume_auth_token(
        session=session, token=token, purpose=AuthTokenPurpose.ACTIVATE
    )
    if not user:
        raise HTTPException(status_code=400, detail="Invalid or expired token")

    user.email_verified = True
    if not user.is_active and (
        crud.is_signup_allowlisted(session=session, email=user.email)
        or not crud.is_signup_blocklisted(session=session, email=user.email)
    ):
        user.is_active = True
    session.add(user)
    session.commit()
    if user.is_active:
        return AccountActivation(message="User activated successfully.", is_active=True)

    if settings.emails_enabled:
        email_data = generate_signup_pending_approval_email(user.email)
        for admin_email in settings.SIGNUP_APPROVAL_NOTIFY_EMAILS:
            send_email(
                email_to=admin_email,
                subject=email_data.subject,
                html_content=email_data.html_content,
            )
    return AccountActivation(message=PENDING_APPROVAL_MESSAGE, is_active=False)


@router.get("/{user_id}", response_model=UserPublic)
def read_user_by_id(
    user_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> Any:
    """
    Get a specific user by id.
    """
    user = session.get(User, user_id)
    if user == current_user:
        return user
    if not has_permission(session, current_user, "users:list"):
        raise HTTPException(
            status_code=403,
            detail="The user doesn't have enough privileges",
        )
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.patch("/{user_id}", response_model=UserPublic)
def update_user(
    *,
    session: SessionDep,
    user_id: uuid.UUID,
    user_in: UserUpdate,
) -> Any:
    """
    Update a user.
    """

    db_user = session.get(User, user_id)
    if not db_user:
        raise HTTPException(
            status_code=404,
            detail="The user with this id does not exist in the system",
        )
    # The superuser row is server-managed: no API may change its password,
    # email, activity or quotas, so a `users:update` holder cannot take the
    # account over, lock it out, or silently demote it.
    if db_user.is_superuser:
        raise HTTPException(
            status_code=403,
            detail="The superuser account is managed by the server",
        )
    if user_in.email:
        existing_user = crud.get_user_by_mailbox(session=session, email=user_in.email)
        if existing_user and existing_user.id != user_id:
            raise HTTPException(
                status_code=409, detail="User with this email already exists"
            )

    was_active = db_user.is_active
    db_user = crud.update_user(session=session, db_user=db_user, user_in=user_in)
    if (
        not was_active
        and db_user.is_active
        and settings.emails_enabled
        and db_user.email
    ):
        email_data = generate_account_approved_email(
            email_to=db_user.email, username=db_user.email
        )
        send_email(
            email_to=db_user.email,
            subject=email_data.subject,
            html_content=email_data.html_content,
        )
    return db_user


@router.delete("/{user_id}")
def delete_user(
    session: SessionDep, current_user: CurrentUser, user_id: uuid.UUID
) -> Message:
    """
    Delete a user.
    """
    user = session.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    # The superuser account is bootstrap-managed and cannot be deleted through
    # the API: deleting it would leave the portal without an administrator.
    if user.is_superuser:
        raise HTTPException(
            status_code=403,
            detail="The superuser account is managed by the server",
        )
    if user == current_user:
        raise HTTPException(
            status_code=403, detail="Super users are not allowed to delete themselves"
        )
    _delete_user_with_owned_data(session=session, user=user)
    return Message(message="User deleted successfully")
