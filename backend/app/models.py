import secrets
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Optional

from pydantic import EmailStr, field_validator, model_validator
from sqlalchemy import UniqueConstraint, event
from sqlalchemy.dialects.postgresql import JSONB as JSON
from sqlalchemy.orm import RelationshipProperty
from sqlmodel import (
    BigInteger,
    Column,
    Enum,
    Field,
    Relationship,
    SQLModel,
    String,
)

from app.core.email_policy import canonicalize_email


# Link tables for many-to-many relationships
class UserFavouriteToolsLink(SQLModel, table=True):
    user_id: uuid.UUID | None = Field(
        default=None, foreign_key="user.id", primary_key=True
    )
    tool_id: uuid.UUID | None = Field(
        default=None, foreign_key="tool.id", primary_key=True
    )


# RBAC link tables. The names are explicit so the generic `role` and
# `permission` identifiers stay free.
class UserRole(SQLModel, table=True):
    __tablename__ = "rbac_user_role"

    user_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="user.id",
        primary_key=True,
        ondelete="CASCADE",
    )
    role_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="rbac_role.id",
        primary_key=True,
        ondelete="CASCADE",
    )


class RolePermission(SQLModel, table=True):
    __tablename__ = "rbac_role_permission"

    role_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="rbac_role.id",
        primary_key=True,
        ondelete="CASCADE",
    )
    permission_name: str = Field(
        foreign_key="rbac_permission.name", primary_key=True, ondelete="CASCADE"
    )


class UserPermission(SQLModel, table=True):
    __tablename__ = "rbac_user_permission"

    user_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="user.id",
        primary_key=True,
        ondelete="CASCADE",
    )
    permission_name: str = Field(
        foreign_key="rbac_permission.name", primary_key=True, ondelete="CASCADE"
    )


def _utcnow_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def new_token_version() -> int:
    """Random (not sequential) so a forged access token cannot guess it."""
    return secrets.randbits(31)


class Role(SQLModel, table=True):
    __tablename__ = "rbac_role"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(unique=True, index=True, max_length=100)
    description: str | None = Field(default=None, max_length=255)
    is_default: bool = Field(default=False)
    created_at: datetime = Field(default_factory=_utcnow_naive)

    users: list[User] = Relationship(back_populates="roles", link_model=UserRole)
    permissions: list[Permission] = Relationship(
        back_populates="roles", link_model=RolePermission
    )


class Permission(SQLModel, table=True):
    __tablename__ = "rbac_permission"

    name: str = Field(primary_key=True, max_length=100)
    # Holds one "function: docstring" entry per enforcing endpoint; the size
    # matches MAX_PERMISSION_DESCRIPTION in app/core/rbac.py.
    description: str = Field(max_length=1000)

    roles: list[Role] = Relationship(
        back_populates="permissions", link_model=RolePermission
    )
    users: list[User] = Relationship(
        back_populates="direct_permissions", link_model=UserPermission
    )


# Shared properties
class UserBase(SQLModel):
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    is_active: bool = True
    # Set once the user follows the emailed activation link. Signups whose
    # address is not on the allowlist stay inactive until an admin approves.
    email_verified: bool = True
    is_superuser: bool = False
    full_name: str | None = Field(default=None, max_length=255)
    max_runs: int = 10
    # Highest number of CPUs (threads) a single run of this user may ask for,
    # capped further by the tool's own cpus_max.
    max_cpus: int = 4
    max_storage: int = Field(
        default=1024 * 1024 * 1024 * 25, sa_column=Column(BigInteger(), nullable=False)
    )  # 25 GB
    max_storage_files: int = 300


# Properties to receive via API on creation.
# Deliberately not a UserBase subclass: `is_superuser` and the resource quotas
# are server-managed. The single superuser is created only by the bootstrap
# (app/core/db.py), and no API can create or promote one. Quotas are managed
# per-user through the update schema instead, where the server refuses to touch
# the superuser row.
class UserCreate(SQLModel):
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    password: str = Field(min_length=8, max_length=40)
    full_name: str | None = Field(default=None, max_length=255)
    # The signup flow creates accounts inactive and unverified until the
    # emailed link is used; admin-created accounts are trusted.
    is_active: bool = True
    email_verified: bool = True


class UserRegister(SQLModel):
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=8, max_length=40)
    full_name: str | None = Field(default=None, max_length=255)
    # The Turnstile token from the signup form, checked when a secret key is
    # configured. Never stored.
    turnstile_token: str | None = None


# Properties to receive via API on update, all are optional.
# No `is_superuser` here either: superuser status is server-managed and cannot
# be granted or revoked through the API. `users:update` still manages emails,
# passwords, activity and quotas of ordinary accounts; the routes refuse to
# apply any of it to the superuser row.
class UserUpdate(SQLModel):
    email: EmailStr | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, min_length=8, max_length=40)
    full_name: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    email_verified: bool | None = None
    max_runs: int | None = None
    max_cpus: int | None = None
    max_storage: int | None = None
    max_storage_files: int | None = None


class UserUpdateMe(SQLModel):
    full_name: str | None = Field(default=None, max_length=255)
    # A new address is not applied here: PATCH /users/me emails a confirmation
    # link to it, and POST /users/confirm-email applies it.
    email: EmailStr | None = Field(default=None, max_length=255)


class EmailChangeConfirm(SQLModel):
    token: str


class UpdatePassword(SQLModel):
    current_password: str = Field(min_length=8, max_length=40)
    new_password: str = Field(min_length=8, max_length=40)


# Database model, database table inferred from class name
class User(UserBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    hashed_password: str
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)
    # The mailbox behind `email` (see app/core/email_policy.py), unique so
    # aliases like user+1@ cannot enroll twice. Kept in sync with `email` by
    # the mapper listeners below, for every insert and update path.
    email_canonical: str = Field(default="", unique=True, index=True, max_length=255)
    # Embedded in access tokens. Changing it revokes every outstanding session.
    token_version: int = Field(default_factory=new_token_version, nullable=False)
    favourite_tools: list[Tool] = Relationship(
        back_populates="favourited_by", link_model=UserFavouriteToolsLink
    )
    files: list[File] = Relationship(back_populates="owner")
    runs: list[Run] = Relationship(back_populates="owner")
    roles: list[Role] = Relationship(back_populates="users", link_model=UserRole)
    direct_permissions: list[Permission] = Relationship(
        back_populates="users", link_model=UserPermission
    )


@event.listens_for(User, "before_insert")
@event.listens_for(User, "before_update")
def _sync_email_canonical(_mapper: Any, _connection: Any, target: User) -> None:
    target.email_canonical = canonicalize_email(target.email)


class SignupAllowlistEntryBase(SQLModel):
    # An email address, @domain, or .domain (domain plus subdomains); see
    # app/core/email_policy.py. Stored normalised.
    pattern: str = Field(min_length=2, max_length=255)
    note: str | None = Field(default=None, max_length=255)


class SignupAllowlistEntryCreate(SignupAllowlistEntryBase):
    pass


class SignupAllowlistEntry(SignupAllowlistEntryBase, table=True):
    """Addresses whose self-signups activate without admin approval."""

    __tablename__ = "signup_allowlist_entry"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    pattern: str = Field(unique=True, index=True, max_length=255)
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)
    created_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="user.id", ondelete="SET NULL"
    )


class SignupAllowlistEntryPublic(SignupAllowlistEntryBase):
    id: uuid.UUID
    created_at: datetime
    created_by_id: uuid.UUID | None


class SignupAllowlistEntriesPublic(SQLModel):
    data: list[SignupAllowlistEntryPublic]
    count: int


class SignupBlocklistEntryBase(SQLModel):
    # Same pattern syntax as the allowlist; see app/core/email_policy.py.
    pattern: str = Field(min_length=2, max_length=255)
    note: str | None = Field(default=None, max_length=255)


class SignupBlocklistEntryCreate(SignupBlocklistEntryBase):
    pass


class SignupBlocklistEntry(SignupBlocklistEntryBase, table=True):
    """Addresses whose self-signups wait for admin approval.

    A blocklist match holds a signup inactive after email confirmation, unless
    an allowlist entry also matches; the allowlist wins.
    """

    __tablename__ = "signup_blocklist_entry"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    pattern: str = Field(unique=True, index=True, max_length=255)
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)
    created_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="user.id", ondelete="SET NULL"
    )


class SignupBlocklistEntryPublic(SignupBlocklistEntryBase):
    id: uuid.UUID
    created_at: datetime
    created_by_id: uuid.UUID | None


class SignupBlocklistEntriesPublic(SQLModel):
    data: list[SignupBlocklistEntryPublic]
    count: int


class AuthTokenPurpose(StrEnum):
    ACTIVATE = "activate"
    RESET = "reset"
    CHANGE_EMAIL = "change_email"


class AuthToken(SQLModel, table=True):
    """
    Single-use, server-side token for account activation, password reset and
    email change confirmation.

    The emailed token is random and only its SHA-256 is stored here, so there is
    no signature to forge: leaking SECRET_KEY (or reading this table) does not
    let anyone activate an account or reset a password.
    """

    __tablename__ = "auth_token"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, index=True, ondelete="CASCADE"
    )
    purpose: str = Field(max_length=32, nullable=False)
    token_hash: str = Field(max_length=64, nullable=False, unique=True, index=True)
    expires_at: datetime = Field(nullable=False)
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)
    # The address a CHANGE_EMAIL token applies once confirmed; unset otherwise.
    new_email: str | None = Field(default=None, max_length=255)


# Properties to return via API, id is always required
class UserPublic(UserBase):
    id: uuid.UUID
    created_at: datetime


class UsersPublic(SQLModel):
    data: list[UserPublic]
    count: int


class UserMe(UserPublic):
    permissions: list[str] = Field(default_factory=list)


class PermissionPublic(SQLModel):
    name: str
    description: str


class RoleBase(SQLModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)


class RoleCreate(RoleBase):
    permissions: list[str] = Field(default_factory=list)


class RoleUpdate(SQLModel):
    name: str | None = None
    description: str | None = None
    permissions: list[str] | None = None


class RolePublic(RoleBase):
    id: uuid.UUID
    is_default: bool
    permissions: list[str]


class RolesPublic(SQLModel):
    data: list[RolePublic]
    count: int


class RbacUserPublic(SQLModel):
    id: uuid.UUID
    email: str
    full_name: str | None


class RbacUsersPublic(SQLModel):
    data: list[RbacUserPublic]
    count: int


class UserAccessPublic(SQLModel):
    user_id: uuid.UUID
    role_ids: list[uuid.UUID]
    permissions: list[str]
    effective_permissions: list[str]


class UserAccessUpdate(SQLModel):
    role_ids: list[uuid.UUID]
    permissions: list[str]


# Generic message
class Message(SQLModel):
    message: str


class AccountActivation(Message):
    # False when the email is confirmed but an admin still has to approve.
    is_active: bool


DEFAULT_LLM_MODEL = "gemini-2.5-flash"


class AppSettingBase(SQLModel):
    llm_model: str = Field(
        default=DEFAULT_LLM_MODEL,
        min_length=1,
        max_length=255,
    )
    queue_paused: bool = False
    queue_paused_at: datetime | None = None
    queue_pause_reason: str | None = Field(default=None, max_length=500)


class AppSetting(AppSettingBase, table=True):
    id: int = Field(default=1, primary_key=True)


class AppSettingPublic(AppSettingBase):
    id: int


class AppSettingUpdate(SQLModel):
    llm_model: str = Field(min_length=1, max_length=255)


# JSON payload containing access token
class Token(SQLModel):
    access_token: str
    token_type: str = "bearer"


# Contents of JWT token
class TokenPayload(SQLModel):
    sub: str | None = None
    ver: int | None = None


class NewPassword(SQLModel):
    token: str
    new_password: str = Field(min_length=8, max_length=40)


class SetupFile(SQLModel):
    name: str
    content: str

    @field_validator("name")
    @classmethod
    def name_is_a_plain_file_name(cls, name: str) -> str:
        """A setup file is written into the run's working directory, never
        anywhere else, so its name cannot hold a directory part."""
        if name in ("", ".", "..") or any(char in name for char in "/\\\x00"):
            raise ValueError(
                "Setup file names must be plain file names, without directories"
            )
        return name


# This literal type is used in DB to prevent hardcoding file types in the DB
FileType = str  # Simplified for now - was: Literal[file_types.types]


class Target(SQLModel):
    path: str
    target_type: FileType
    required: bool = True
    group: bool = False
    name: str | None = None

    @model_validator(mode="after")
    def _group_requires_name(self) -> Target:
        if self.group:
            name = (self.name or "").strip()
            if not name:
                raise ValueError("A group target requires a name")
            self.name = name
        else:
            self.name = None
        return self


class ParamType(StrEnum):
    str = "str"
    int = "int"
    float = "float"
    bool = "bool"
    enum = "enum"
    file = "file"


class ParamVisibilityOperator(StrEnum):
    equals = "equals"
    not_equals = "not_equals"
    in_ = "in"
    not_in = "not_in"
    greater_than = "greater_than"
    greater_than_or_equal = "greater_than_or_equal"
    less_than = "less_than"
    less_than_or_equal = "less_than_or_equal"
    truthy = "truthy"
    falsy = "falsy"
    is_set = "is_set"
    is_empty = "is_empty"


class Param(SQLModel):
    name: str
    param_type: ParamType
    allowed_file_types: list[FileType] | None = None
    multiple: bool = False
    # CPUs one value of this parameter adds to a run's default, e.g. a file that
    # is processed with two threads. Zero - the default - does not scale with
    # this parameter at all, so only the parameters a tool names it for add up.
    cpus_per_file: int = 0
    description: str | None = None
    default: int | float | str | bool | None = None
    options: list[str] | None = None
    required: bool = False
    visible_if_param: str | None = None
    visible_if_operator: ParamVisibilityOperator = ParamVisibilityOperator.equals
    visible_if_value: int | float | str | bool | list[str] | None = None


class ToolStatus(StrEnum):
    uninstalled = "uninstalled"
    uninstalling = "uninstalling"
    installed = "installed"
    install_queued = "install_queued"
    installing = "installing"
    # Re-running the post-install command against an environment that stays in
    # place, e.g. to refresh a database it downloaded.
    update_queued = "update_queued"
    updating = "updating"
    failed = "failed"


class CondaEnvPipDependency(SQLModel):
    pip: list[str]


class CondaEnv(SQLModel):
    channels: list[str] = Field(default_factory=list)
    dependencies: list[str | CondaEnvPipDependency] = Field(default_factory=list)


class ToolBadge(SQLModel):
    badge: str | None = None
    url: str | None = None


class ToolNetwork(StrEnum):
    # Follows the portal's own setting; the tool neither asks for nor forbids
    # internet access.
    default = "default"
    # The tool's runs may reach the internet.
    internet = "internet"
    # The tool's runs are confined to loopback.
    none = "none"


class TimelineStep(SQLModel):
    """A named step detected by matching a pattern in a run's logs."""

    name: str
    pattern: str


class DatabaseStatus(StrEnum):
    uninstalled = "uninstalled"
    install_queued = "install_queued"
    installing = "installing"
    installed = "installed"
    failed = "failed"


class Versioning(StrEnum):
    """How a database gets new versions.

    ``rolling`` databases have no upstream version (a GISAID extract, an MLST
    snapshot): every build is a dated snapshot. ``pinned`` databases name a
    version upstream (a dated Kraken tarball): adding a version means supplying
    that label and, usually, a new install command.
    """

    rolling = "rolling"
    pinned = "pinned"


class InstallVar(SQLModel):
    """A value the install command receives in its environment.

    A secret default is stored with the version for the installer to use, but
    API responses replace it with ``default_set`` and never return the value.
    ``clear_default`` is input-only: it removes a stored secret default.
    """

    name: str
    description: str | None = None
    secret: bool = False
    required: bool = True
    default: str | None = None
    default_set: bool = False
    clear_default: bool = False


class DatabaseBase(SQLModel):
    """How a logical reference database is built.

    The definition is a template: each version snapshots the install command
    and variables when it is created, so editing the template only affects
    future versions.
    """

    name: str
    description: str | None = None
    install_command: str
    size_bytes: int | None = None
    install_vars: list[InstallVar] | None = None
    versioning: Versioning = Versioning.rolling
    # How long an installed snapshot stays current. Only an indicator: the
    # portal shows the database as stale, it does not reinstall it by itself.
    update_interval_days: int | None = None


class Database(DatabaseBase, table=True):
    """A named reference database; its versions hold the installed bytes."""

    __tablename__ = "database"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    size_bytes: int | None = Field(default=None, sa_column=Column(BigInteger))
    install_vars: list[InstallVar] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    versioning: Versioning = Field(
        default=Versioning.rolling,
        sa_column=Column(Enum(Versioning, name="databaseversioning"), nullable=False),
    )
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)

    __table_args__ = (UniqueConstraint("name", name="uq_database_name"),)


class DatabaseCreate(DatabaseBase):
    pass


class DatabaseUpdate(SQLModel):
    """Editable parts of a database's build template."""

    description: str | None = None
    install_command: str | None = None
    size_bytes: int | None = None
    install_vars: list[InstallVar] | None = None
    versioning: Versioning | None = None
    update_interval_days: int | None = None


class DatabaseVersionBase(SQLModel):
    version: str
    install_command: str
    size_bytes: int | None = None
    install_vars: list[InstallVar] | None = None


class DatabaseVersion(DatabaseVersionBase, table=True):
    """One immutable snapshot of a database and its install state."""

    __tablename__ = "database_version"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    database_id: uuid.UUID = Field(
        foreign_key="database.id", index=True, ondelete="CASCADE"
    )
    size_bytes: int | None = Field(default=None, sa_column=Column(BigInteger))
    install_vars: list[InstallVar] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    definition_hash: str = Field(default="", nullable=False)
    status: DatabaseStatus = Field(
        default=DatabaseStatus.uninstalled,
        sa_column=Column(Enum(DatabaseStatus), nullable=False),
    )
    installation_log: str | None = None
    path: str | None = None
    installed_at: datetime | None = None
    installed_size_bytes: int | None = Field(default=None, sa_column=Column(BigInteger))
    content_sha256: str | None = None
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "database_id", "version", name="uq_database_version_database_version"
        ),
    )


class DatabaseVersionCreate(SQLModel):
    """Add a version, snapshotting the database's template by default.

    A rolling database takes a timestamp label when ``version`` is blank. A
    pinned database requires the upstream label; ``install_command`` overrides
    the template for this version (the new tarball URL, for instance).
    """

    version: str | None = None
    install_command: str | None = None
    size_bytes: int | None = None
    install_vars: list[InstallVar] | None = None
    install: bool = True
    vars: dict[str, str] = Field(default_factory=dict)


class DatabaseVersionPublic(DatabaseVersionBase):
    id: uuid.UUID
    database_id: uuid.UUID
    definition_hash: str
    status: DatabaseStatus
    installation_log: str | None = None
    installed_at: datetime | None = None
    installed_size_bytes: int | None = None
    content_sha256: str | None = None
    created_at: datetime


class DatabaseTool(SQLModel):
    """One tool version that mounts a database, for the admin overview."""

    tool_id: uuid.UUID
    tool_name: str
    tool_version: str
    mount_name: str
    required: bool
    default_version_id: uuid.UUID | None = None


class DatabasePublic(DatabaseBase):
    id: uuid.UUID
    created_at: datetime
    versioning: Versioning
    versions: list[DatabaseVersionPublic]
    tools: list[DatabaseTool]
    # True when the newest installed version is older than update_interval_days.
    is_stale: bool


class DataInstallRequest(SQLModel):
    """Values the admin supplies for one install.

    They are written to a short-lived, owner-only file on the shared artifact
    volume and passed to the worker as a path, so the broker never carries the
    values themselves.
    """

    vars: dict[str, str] = Field(default_factory=dict)


class ToolDatabase(SQLModel, table=True):
    """A database mounted by a tool under a logical name.

    The attachment is to the database, not to one version: a new installed
    version is available to the tool immediately. ``default_version_id`` pins
    the version a run uses; when it is null the newest installed version wins.
    """

    __tablename__ = "tool_database"

    tool_id: uuid.UUID = Field(
        foreign_key="tool.id", primary_key=True, ondelete="CASCADE"
    )
    name: str = Field(primary_key=True)
    database_id: uuid.UUID = Field(foreign_key="database.id", index=True)
    required: bool = True
    default_version_id: uuid.UUID | None = Field(
        default=None, foreign_key="database_version.id", ondelete="SET NULL"
    )


class ToolDatabaseAttach(SQLModel):
    name: str
    database_id: uuid.UUID
    required: bool = True
    default_version_id: uuid.UUID | None = None


class ToolDatabaseUpdate(SQLModel):
    required: bool | None = None
    default_version_id: uuid.UUID | None = None


class ToolDatabasePublic(SQLModel):
    name: str
    database_id: uuid.UUID
    database_name: str
    description: str | None = None
    required: bool
    default_version_id: uuid.UUID | None = None
    # The version a run would use now: the pinned default, else the newest
    # installed version. Null when nothing is installed.
    resolved_version_id: uuid.UUID | None = None
    versions: list[DatabaseVersionPublic]
    # The database's build template, for a maintainer who transfers the tool
    # to another portal. Hidden from anonymous and ordinary callers.
    database: DatabaseCreate | None = None
    # The label of the pinned default, so the config can recreate it.
    default_version: str | None = None


class ToolDatabaseRef(SQLModel):
    """One database a tool attaches, by id or by full definition.

    ``database_id`` pins an existing database. ``database`` is the portable
    form: a tool config carries the definition needed to recreate the database
    on another portal. An existing database with the same name is reused.
    ``default_version`` names the version a run should use; when the definition
    is carried and that version does not exist, it is created uninstalled.
    """

    name: str
    required: bool = True
    default_version: str | None = None
    database_id: uuid.UUID | None = None
    database: DatabaseCreate | None = None


class RunDataSelection(SQLModel):
    """The exact database version a run mounted."""

    name: str
    version_id: uuid.UUID
    version: str
    path: str
    content_sha256: str | None = None


# Shared properties
class ToolBase(SQLModel):
    name: str
    version: str | None = None
    image: str | None = None
    description: str | None = None
    explanation_of_results_markdown: str | None = None
    url: str | None = None
    github_repo: str | None = None  # :name/:repo
    docs_url: str | None = None
    paper_doi: str | None = None
    license: str | None = None
    citation_markdown: str | None = None
    badges: list[ToolBadge] | None = None
    tags: list[str] | None = None
    command: str
    conda_env: CondaEnv | None = (
        None  # dependencies: [python=3.9, bokeh=2.4.2, conda-forge::numpy=1.21.*, nodejs=16.13.*, flask, pip, {pip: [Flask-Testing]}]
    )
    post_install: str | None = (
        None  # command -v hello-world >/dev/null 2>&1 || snk install wytamma/hello-world
    )
    setup_files: list[SetupFile] | None = None
    params: list[Param] | None = None
    targets: list[Target] | None = None
    # Ordered steps shown as a timeline while a run runs. A step starts
    # running when its pattern appears in the run's log (e.g. a line like
    # "starting X analysis" begins the X analysis step) and keeps running
    # until the next step's pattern appears or the run ends.
    timeline: list[TimelineStep] | None = None
    llm_summary_enabled: bool = False
    # CPUs (threads) a run of this tool may reserve: users pick
    # min_cpus..max_cpus, capped further by their own max_cpus, defaulting to
    # default_cpus. A missing maximum means the tool does not care and the
    # user's own limit is the maximum, a missing default means the tool's
    # minimum. A tool whose minimum equals its maximum needs a fixed number of
    # threads, so the run form does not offer the choice at all. The value is
    # handed to the container as `apptainer exec --cpus`.
    min_cpus: int = 1
    max_cpus: int | None = None
    default_cpus: int | None = None
    # What a run of this tool may reach on the network: "internet"/"none"
    # decide, "default" follows the portal's setting (the server sandbox's
    # mode, and the local runner's own per-run choice). Offline is the
    # default: internet access is granted per tool, never assumed.
    network: ToolNetwork = ToolNetwork.none


# Properties to receive on Tool creation
class ToolCreate(ToolBase):
    name: str
    version: str = ""
    # Order within a stack of tools sharing a name, and whether this version is
    # the one `/tools/<name>` loads.
    version_sort: int | None = None
    is_default: bool = False
    # Without these the table defaults win and a new tool comes out disabled.
    enabled: bool = False
    # Databases to attach. A ref may carry the database definition, which is
    # created unless that name already exists.
    data: list[ToolDatabaseRef] | None = None


# Properties to receive on Tool update
class ToolUpdate(ToolBase):
    favourited_count: int = 0
    run_count: int = 0
    enabled: bool = False
    name: str | None = None
    command: str | None = None
    status: ToolStatus | None = None
    installation_log: str | None = None
    # A version can be renamed, reordered and made the stack's default.
    version: str | None = None
    version_sort: int | None = None
    is_default: bool | None = None
    # When given, replaces the tool's whole attachment set; omitted leaves it
    # untouched, so a form save cannot drop databases attached elsewhere.
    data: list[ToolDatabaseRef] | None = None


# Database model, database table inferred from class name
class Tool(ToolBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    # Not unique any more: versions of one tool share a name, and the pair
    # (name, version) is what has to be unique.
    name: str = Field(index=True)
    # Always set, empty for a tool without versions: PostgreSQL treats NULLs as
    # distinct, so the unique pair below would not hold an empty version down.
    version: str = Field(default="", nullable=False, index=True)
    # Order within a stack of tools sharing a name, e.g. for a tool whose
    # versions are git commit hashes. Unset falls back to created_at.
    version_sort: int | None = None
    # Exactly one version of a name is the default, and `/tools/<name>` loads
    # it.
    is_default: bool = False
    badges: list[ToolBadge] | None = Field(default_factory=list, sa_column=Column(JSON))
    favourited_count: int = 0
    run_count: int = 0
    enabled: bool = False
    tags: list[str] | None = Field(default_factory=list, sa_column=Column(JSON))
    status: ToolStatus = Field(
        default=ToolStatus.uninstalled, sa_column=Column(Enum(ToolStatus))
    )
    installation_log: str | None = None
    conda_env: CondaEnv | None = Field(default=None, sa_column=Column(JSON))
    conda_env_pinned: str | None = None
    setup_files: list[SetupFile] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    params: list[Param] | None = Field(default_factory=list, sa_column=Column(JSON))
    targets: list[Target] | None = Field(default_factory=list, sa_column=Column(JSON))
    timeline: list[TimelineStep] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    runs: list[Run] = Relationship(
        back_populates="tool",
        sa_relationship=RelationshipProperty(
            "Run", cascade="all, delete, delete-orphan"
        ),
    )
    favourited_by: list[User] = Relationship(
        back_populates="favourite_tools", link_model=UserFavouriteToolsLink
    )
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)

    __table_args__ = (UniqueConstraint("name", "version", name="uq_tool_name_version"),)


# Properties to return via API, id is always required
class ToolPublic(ToolBase):
    # Always a string: empty for a tool without versions. Required, so the
    # clients see it as one.
    version: str
    favourited: bool = False
    status: ToolStatus
    installation_log: str | None = None
    favourited_count: int = 0
    run_count: int = 0
    enabled: bool = False
    conda_env_pinned: str | None = None
    version_sort: int | None = None
    is_default: bool = False
    id: uuid.UUID
    # The databases this version attaches, with their install state.
    data: list[ToolDatabasePublic] = Field(default_factory=list)


class ToolMinimalPublic(SQLModel):
    id: uuid.UUID
    name: str
    image: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    params: list[Param] | None = None
    favourited: bool = False
    favourited_count: int = 0
    run_count: int = 0
    enabled: bool = False
    # Runs cannot start while the tool is uninstalled, so the run form is
    # disabled for it.
    status: ToolStatus
    # A run page names the version it ran, and a rerun goes back to it.
    version: str
    timeline: list[TimelineStep] | None = None
    llm_summary_enabled: bool = False
    explanation_of_results_markdown: str | None = None
    # The run form needs the threads a tool allows, and it is opened from the
    # tool cards as well as the tool page.
    min_cpus: int = 1
    max_cpus: int | None = None
    default_cpus: int | None = None


class ToolsPublic(SQLModel):
    data: list[ToolMinimalPublic]
    count: int


class RunStatus(StrEnum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class RunBase(SQLModel):
    taskiq_id: str
    name: str | None = None
    # CPUs (threads) reserved for this run, 1 up to min(tool.max_cpus, the
    # owner's max_cpus), defaulting to the tool's default_cpus.
    cpus: int = 1
    status: RunStatus
    llm_summary: str | None = None
    email_on_completion: bool = False
    shared: bool = False
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class Run(RunBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    taskiq_id: str | None = None
    status: RunStatus = Field(sa_column=Column(Enum(RunStatus)))
    tags: list[str] | None = Field(default_factory=list, sa_column=Column(JSON))
    params: dict = Field(default_factory=dict, sa_column=Column(JSON))
    # The database artifacts this run mounted, so its command and provenance
    # name the exact versions it used. Plain dicts in `RunDataSelection` shape:
    # a JSON column holds no models.
    data: list[dict[str, Any]] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    # The files each file parameter was given, keyed by parameter name, so the
    # run can be repeated later (`{"input_file": ["<file id>"]}`).
    param_files: dict | None = Field(default_factory=dict, sa_column=Column(JSON))
    input_file_ids: list[uuid.UUID] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    files: list[File] = Relationship(
        back_populates="run",
        sa_relationship=RelationshipProperty(
            "File", cascade="all, delete, delete-orphan"
        ),
    )
    command: str | None = None
    conda_env_pinned: str | None = None
    # The version of the tool row this run used. A snapshot, like `command`
    # above: the tool row may be renamed or reordered afterwards, and that must
    # not rewrite what ran.
    tool_version: str = Field(default="", nullable=False)
    # What the tree of the command the run started used while it worked - the
    # sandbox's own runtime is left out - one reading per interval, each
    # `{t, cpu, rss, procs, threads, read, write}`. `threads` is that tree's OS
    # threads, so it need not match the threads the run reserved (`cpus`).
    metrics: list[dict] | None = Field(default_factory=list, sa_column=Column(JSON))
    stdout: str | None = None
    # Free-text notes the owner keeps about the run.
    notes: str | None = None
    tool_id: uuid.UUID = Field(foreign_key="tool.id", nullable=False)
    tool: Tool = Relationship(back_populates="runs")
    owner_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)
    owner: User = Relationship(back_populates="runs")
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)
    started_at: datetime | None = Field(default=None, nullable=True)
    finished_at: datetime | None = Field(default=None, nullable=True)


class RunRecord(SQLModel, table=True):
    """A copy of a run that finished, kept for the statistics.

    Runs are the owner's to delete, and the admin stats are built from them, so
    deleting runs used to erase that history. The terminal state of every run is
    copied here instead, keyed by the run's own id, and there is no foreign key
    back to `run`: the row has to outlive the run. The owner's id, the tool and
    the params the run was given are copied rather than joined, so deleting a
    user or a tool, or renaming one, does not rewrite what happened either.
    """

    id: uuid.UUID = Field(primary_key=True)
    # SQLModel would call this `runrecord`; the migration and the docs say
    # `run_record`, so the name is spelled out.
    __tablename__ = "run_record"
    # A plain copy of the owner's id, no foreign key: the row has to outlive
    # the user, and the stats label a deleted user by that id.
    owner_id: uuid.UUID = Field(nullable=False)
    tool_id: uuid.UUID | None = Field(
        default=None, foreign_key="tool.id", nullable=True, ondelete="SET NULL"
    )
    tool_name: str = Field(default="", nullable=False, index=True)
    # The version the run used, whatever the tool row says now.
    tool_version: str = Field(default="", nullable=False)
    status: RunStatus = Field(sa_column=Column(Enum(RunStatus)))
    cpus: int | None = Field(default=None, nullable=True)
    params: dict | None = Field(default_factory=dict, sa_column=Column(JSON))
    # Copied from the run so the analytics do not depend on the run still
    # existing: a user may delete their runs at any time.
    name: str | None = Field(default=None, nullable=True)
    tags: list[str] | None = Field(default_factory=list, sa_column=Column(JSON))
    # The database artifacts the run mounted. Copied so provenance survives the
    # run, the tool and the database version, like the facts above.
    data: list[dict[str, object]] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    # One entry per input file the run actually used: id, size, type. The file
    # rows (and the run) may be deleted later; this keeps the identity and
    # metadata of what was analysed.
    input_files: list[dict[str, object]] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    # The ids each file parameter was given, as picked (groups included), so a
    # rerun/provenance query does not have to reverse `params` filenames.
    param_files: dict[str, object] | None = Field(
        default_factory=dict, sa_column=Column(JSON)
    )
    n_input_files: int = Field(default=0, nullable=False)
    # BIGINT, like File.size: a plain int binds as INTEGER, and a run's inputs
    # pass 2 GiB.
    input_bytes: int | None = Field(
        default=None, sa_column=Column(BigInteger(), nullable=True)
    )
    input_file_types: list[str] | None = Field(
        default_factory=list, sa_column=Column(JSON)
    )
    # Wall clock from started_at to finished_at, in seconds. Written by
    # record_run rather than generated, so a later definition change does not
    # rewrite the table under a lock.
    duration_seconds: float | None = Field(default=None, nullable=True)
    # Which projection wrote the fact columns. A future extractor can re-run
    # over rows below its version without losing the raw params.
    facts_version: int = Field(default=0, nullable=False)
    created_at: datetime = Field(
        default_factory=_utcnow_naive, nullable=False, index=True
    )
    started_at: datetime | None = Field(default=None, nullable=True)
    finished_at: datetime | None = Field(default=None, nullable=True)


class RunPublicMinimal(SQLModel):
    id: uuid.UUID
    name: str | None = None
    tool: ToolMinimalPublic
    # The version the run used, whatever the tool row says now.
    tool_version: str = ""
    params: dict
    cpus: int = 1
    status: RunStatus
    shared: bool = False
    tags: list[str] | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    owner_id: uuid.UUID  # Who owns the run, so the UI can tell their own
    owner_name: str | None = (
        None  # Full name of the run owner, only shown for shared runs
    )


class FileBase(SQLModel):
    name: str
    file_type: FileType | None = None
    size: int | None = None
    saved: bool = False
    tags: list[str] | None = None
    is_group: bool = False


class File(FileBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    file_type: FileType = Field(sa_column=Column(String, nullable=False))
    size: int | None = Field(
        default=None, sa_column=Column(BigInteger(), nullable=True)
    )
    location: str | None = None
    tags: list[str] | None = Field(default_factory=list, sa_column=Column(JSON))
    is_group: bool = False

    parent_id: uuid.UUID | None = Field(
        foreign_key="file.id",  # notice the lowercase "n" to refer to the database table name
        default=None,
        nullable=True,
    )
    # SQLAlchemy resolves this self-reference by name; PEP 604 unions are not
    # accepted here by its relationship mapper.
    parent: Optional["File"] = Relationship(  # noqa: UP037, UP045
        back_populates="children",
        sa_relationship_kwargs={
            "remote_side": "File.id"  # notice the uppercase "F" to refer to this table class
        },
    )
    children: list[File] = Relationship(
        back_populates="parent",
        sa_relationship_kwargs={
            "order_by": "File.created_at"  # Orders the children by created_at
            # This ensure pairs are ordered correctly e.g. R1, R2
        },
    )
    owner_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)
    owner: User = Relationship(back_populates="files")
    run_id: uuid.UUID | None = Field(default=None, foreign_key="run.id")
    run: Run | None = Relationship(back_populates="files")
    created_at: datetime = Field(default_factory=_utcnow_naive, nullable=False)
    # Any change to the row, e.g. a rename, moves this.
    updated_at: datetime = Field(
        default_factory=_utcnow_naive,
        nullable=False,
        sa_column_kwargs={"onupdate": _utcnow_naive},
    )


class FilePublicChild(FileBase):
    id: uuid.UUID
    run_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class FilePublic(FileBase):
    id: uuid.UUID
    # Whether the reader owns the file decides which actions are offered: a
    # file reached through a shared run is readable but not theirs to change.
    owner_id: uuid.UUID
    children: list[FilePublicChild] | None = None
    updated_at: datetime
    parent_id: uuid.UUID | None = None
    created_at: datetime


class FileSourceRunPublic(SQLModel):
    id: uuid.UUID
    name: str | None


class FileDetailPublic(FilePublic):
    source_run: FileSourceRunPublic | None = None


class FilesPublic(SQLModel):
    data: list[FileDetailPublic]
    count: int


class FilesStatistics(SQLModel):
    count: int
    total_size: int


class RunNotesUpdate(SQLModel):
    notes: str


class RunPublic(RunPublicMinimal):
    stdout: str | None = None
    notes: str | None = None
    command: str | None = None
    data: list[RunDataSelection] | None = None
    # The profiler series, kept out of the list payload.
    metrics: list[dict] | None = None
    conda_env_pinned: str | None = None
    llm_summary: str | None = None
    params: dict
    # The files each file parameter was given, so the run can be repeated.
    param_files: dict | None = None
    files: list[FilePublic]


class RunsPublicMinimal(SQLModel):
    data: list[RunPublicMinimal]
    count: int
