from datetime import timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm

from app import crud
from app.api.deps import CurrentUser, SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.core import security
from app.core.config import settings
from app.core.rate_limit import check_rate_limit, effective_limit
from app.core.security import get_password_hash
from app.models import AuthTokenPurpose, Message, NewPassword, Token, UserPublic
from app.utils import (
    generate_reset_password_email,
    send_email,
)

router = PermissionAPIRouter(resource="login")


@router.post("/login/access-token", public=True)
def login_access_token(
    session: SessionDep,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
) -> Token:
    """
    OAuth2 compatible token login, get an access token for future requests
    """
    check_rate_limit(
        effective_limit(settings.RATE_LIMIT_LOGIN),
        str(form_data.username).strip().lower(),
        "login",
    )
    user = crud.authenticate(
        session=session, email=form_data.username, password=form_data.password
    )
    if not user:
        raise HTTPException(status_code=400, detail="Incorrect email or password")
    elif not user.is_active:
        # Only someone who knows the password learns this, so it does not
        # reveal which emails are registered.
        detail = (
            "Account awaiting administrator approval"
            if user.email_verified
            else "Inactive user"
        )
        raise HTTPException(status_code=400, detail=detail)
    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    return Token(
        access_token=security.create_access_token(
            user.id,
            expires_delta=access_token_expires,
            token_version=user.token_version,
        )
    )


@router.post("/login/test-token", public=True, response_model=UserPublic)
def test_token(current_user: CurrentUser) -> Any:
    """
    Test access token
    """
    return current_user


@router.post("/password-recovery/{email}", public=True)
def recover_password(email: str, session: SessionDep) -> Message:
    """
    Password Recovery
    """
    check_rate_limit(
        effective_limit(settings.RATE_LIMIT_PASSWORD_RECOVERY),
        email.strip().lower(),
        "password-recovery",
    )
    user = crud.get_user_by_email(session=session, email=email)

    # inactive accounts cannot reset (activation comes first), so no link for them
    if user and user.is_active:
        password_reset_token = crud.create_auth_token(
            session=session, user=user, purpose=AuthTokenPurpose.RESET
        )
        email_data = generate_reset_password_email(
            email_to=user.email, email=email, token=password_reset_token
        )
        send_email(
            email_to=user.email,
            subject=email_data.subject,
            html_content=email_data.html_content,
        )
    return Message(
        message="If that email is registered, we sent a password recovery link"
    )


@router.post("/reset-password/", public=True)
def reset_password(session: SessionDep, body: NewPassword) -> Message:
    """
    Reset password.

    The token is random, single-use and stored server-side (hashed): it cannot be
    forged from the signing key, replayed, or swapped in from another flow.
    Resetting also revokes every existing session and outstanding link.
    """
    user = crud.consume_auth_token(
        session=session, token=body.token, purpose=AuthTokenPurpose.RESET
    )
    # same response for unknown / expired / replayed / wrong-purpose / inactive
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="Invalid token")
    crud.revoke_user_access(session=session, user=user)
    user.hashed_password = get_password_hash(password=body.new_password)
    session.add(user)
    session.commit()
    return Message(message="Password updated successfully")
