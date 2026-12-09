import uuid

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.core.email_policy import normalize_pattern
from app.models import (
    Message,
    SignupAllowlistEntriesPublic,
    SignupAllowlistEntry,
    SignupAllowlistEntryCreate,
    SignupAllowlistEntryPublic,
)

router = PermissionAPIRouter(resource="signup_allowlist")


@router.get("/", response_model=SignupAllowlistEntriesPublic)
def read_signup_allowlist(session: SessionDep) -> SignupAllowlistEntriesPublic:
    """
    List the signup allowlist: addresses and domains whose self-signups
    activate without admin approval.
    """
    entries = session.exec(
        select(SignupAllowlistEntry).order_by(col(SignupAllowlistEntry.pattern))
    ).all()
    count = session.exec(select(func.count()).select_from(SignupAllowlistEntry)).one()
    return SignupAllowlistEntriesPublic(
        data=[SignupAllowlistEntryPublic.model_validate(e) for e in entries],
        count=count,
    )


@router.post("/", response_model=SignupAllowlistEntryPublic)
def create_signup_allowlist_entry(
    session: SessionDep,
    current_user: CurrentUser,
    entry_in: SignupAllowlistEntryCreate,
) -> SignupAllowlistEntry:
    """
    Add an address, @domain, .domain (with subdomains) or a * wildcard domain
    pattern to the signup allowlist.
    """
    try:
        pattern = normalize_pattern(entry_in.pattern)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    entry = SignupAllowlistEntry(
        pattern=pattern, note=entry_in.note, created_by_id=current_user.id
    )
    session.add(entry)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=400, detail=f"{pattern} is already on the allowlist"
        )
    session.refresh(entry)
    return entry


@router.delete("/{entry_id}", response_model=Message)
def delete_signup_allowlist_entry(session: SessionDep, entry_id: uuid.UUID) -> Message:
    """
    Remove an entry from the signup allowlist.
    """
    entry = session.get(SignupAllowlistEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Allowlist entry not found")
    session.delete(entry)
    session.commit()
    return Message(message="Allowlist entry deleted")
