import uuid

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.core.email_policy import normalize_pattern
from app.models import (
    Message,
    SignupBlocklistEntriesPublic,
    SignupBlocklistEntry,
    SignupBlocklistEntryCreate,
    SignupBlocklistEntryPublic,
)

router = PermissionAPIRouter(resource="signup_blocklist")


@router.get("/", response_model=SignupBlocklistEntriesPublic)
def read_signup_blocklist(
    session: SessionDep,
    skip: int = 0,
    limit: int = 100,
    q: str | None = None,
) -> SignupBlocklistEntriesPublic:
    """
    List the signup blocklist: addresses and domains whose self-signups wait
    for admin approval after confirming their email. `q` filters on the
    pattern.
    """
    statement = select(SignupBlocklistEntry)
    count_statement = select(func.count()).select_from(SignupBlocklistEntry)
    if q:
        pattern = f"%{q.lower()}%"
        statement = statement.where(col(SignupBlocklistEntry.pattern).ilike(pattern))
        count_statement = count_statement.where(
            col(SignupBlocklistEntry.pattern).ilike(pattern)
        )
    entries = session.exec(
        statement.order_by(col(SignupBlocklistEntry.pattern)).offset(skip).limit(limit)
    ).all()
    count = session.exec(count_statement).one()
    return SignupBlocklistEntriesPublic(
        data=[SignupBlocklistEntryPublic.model_validate(e) for e in entries],
        count=count,
    )


@router.post("/", response_model=SignupBlocklistEntryPublic)
def create_signup_blocklist_entry(
    session: SessionDep,
    current_user: CurrentUser,
    entry_in: SignupBlocklistEntryCreate,
) -> SignupBlocklistEntry:
    """
    Add an address, @domain, .domain or * wildcard domain pattern to the signup
    blocklist.
    """
    try:
        pattern = normalize_pattern(entry_in.pattern)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    entry = SignupBlocklistEntry(
        pattern=pattern, note=entry_in.note, created_by_id=current_user.id
    )
    session.add(entry)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=400, detail=f"{pattern} is already on the blocklist"
        )
    session.refresh(entry)
    return entry


@router.delete("/{entry_id}", response_model=Message)
def delete_signup_blocklist_entry(session: SessionDep, entry_id: uuid.UUID) -> Message:
    """
    Remove an entry from the signup blocklist.
    """
    entry = session.get(SignupBlocklistEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Blocklist entry not found")
    session.delete(entry)
    session.commit()
    return Message(message="Blocklist entry deleted")
