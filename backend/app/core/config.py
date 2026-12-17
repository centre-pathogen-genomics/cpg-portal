import secrets
import warnings
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AnyUrl,
    BeforeValidator,
    EmailStr,
    HttpUrl,
    PostgresDsn,
    computed_field,
    model_validator,
)
from pydantic_core import MultiHostUrl
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def parse_cors(v: Any) -> list[str] | str:
    """Split a comma-separated .env value; JSON lists pass through."""
    if isinstance(v, str) and not v.startswith("["):
        return [i.strip() for i in v.split(",")]
    elif isinstance(v, list | str):
        return v
    raise ValueError(v)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Use top level .env file (one level above ./backend/)
        env_file="../.env",
        env_ignore_empty=True,
        extra="ignore",
    )
    API_V1_STR: str = "/api/v1"
    SECRET_KEY: str = secrets.token_urlsafe(32)
    # 60 minutes * 24 hours * 8 days = 8 days
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 8
    # Lifetime of the single-purpose token minted for websocket connections
    # (POST /api/v1/websockets/token). Kept short so a token leaked through a
    # socket URL, proxy log or history is useless quickly.
    WS_TOKEN_EXPIRE_SECONDS: int = 120
    FRONTEND_HOST: str = "http://localhost:5173"
    ENVIRONMENT: Literal["local", "staging", "production"] = "local"

    STORAGE_PATH: str = "/storage"
    CONDA_PATH: str = "/conda"
    # What a tool's conda environment may install from. Creating the
    # environment runs package install scripts and pip source builds as root on
    # the worker, so only these channels are accepted, PyPI packages must come
    # as wheels, and a `git+` pip requirement must start with one of these
    # sources (built from source, so only repositories trusted like the tool's
    # own code belong here).
    CONDA_ALLOWED_CHANNELS: list[str] = ["conda-forge", "bioconda", "defaults"]
    PIP_ALLOWED_GIT_SOURCES: list[str] = [
        "https://github.com/MDU-PHL/",
        "https://github.com/bloodhound-devs/",
        "https://github.com/jodyphelan/",
    ]
    # Immutable reference-data artifacts, installed once per recipe and shared
    # by every tool that references them.
    DATA_ARTIFACTS_PATH: str = "/data-artifacts"
    TMP_PATH: str = "/tmp/cpg-portal"
    MAX_FILE_UPLOAD_SIZE: int = 1024 * 1024 * 1024  # 1 GB
    # One "download all" ZIP may hold at most this many files and bytes
    # (counted before compression); the archive is streamed, not buffered.
    BULK_DOWNLOAD_MAX_FILES: int = 1000
    BULK_DOWNLOAD_MAX_BYTES: int = 20 * 1024 * 1024 * 1024  # 20 GB

    # Tool runs are executed inside an Apptainer container, see app/sandbox.py.
    # SANDBOX_NETWORK is one of "none" (own namespace, loopback only),
    # "internet" (own namespace with internet access, private networks blocked)
    # or "host" (the worker's network namespace).
    SANDBOX_ENABLED: bool = True
    SANDBOX_IMAGE: str = "/apptainer/runtime.sif"
    SANDBOX_NETWORK: Literal["none", "internet", "host"] = "none"
    SANDBOX_DNS: str = "1.1.1.1"
    # CPUs the worker hands out to runs; runs wait in the queue until the CPUs
    # they asked for are free. 0 detects the CPUs available to the worker.
    TOTAL_CPUS: int = 0
    # Reference data mounted read-only into every run, at the same path it has
    # on the worker (the ./DB directory of the httpOnly stack).
    SANDBOX_DATA_PATH: str = "/DB"

    # Built desktop apps and runtime archives handed out by the local
    # runner endpoints (see app/api/routes/runner.py). Empty until the release
    # artefacts are built, so the endpoints report them as not configured.
    RUNNER_ARTIFACTS_PATH: str = "/runner-artifacts"
    # Tag of the runtime image baked into the desktop app; a new image needs a
    # new tag so existing installs download it.
    RUNNER_RUNTIME_TAG: str = "cpg-runner-runtime:1"
    # Display tag for the root filesystem used by current runner apps.
    RUNNER_ROOTFS_TAG: str = "cpg-runner-rootfs:1"
    # Public origin of this backend, used for the runtime URLs embedded in
    # the app. Unset derives it from the proxy headers of the request.
    RUNNER_PUBLIC_BASE_URL: str = ""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def server_host(self) -> str:
        # Use HTTPS for anything other than local development
        if self.ENVIRONMENT == "local":
            return f"http://{self.DOMAIN}"
        return f"https://{self.DOMAIN}"

    BACKEND_CORS_ORIGINS: Annotated[
        list[AnyUrl] | str, BeforeValidator(parse_cors)
    ] = []

    @computed_field  # type: ignore[prop-decorator]
    @property
    def all_cors_origins(self) -> list[str]:
        return [str(origin).rstrip("/") for origin in self.BACKEND_CORS_ORIGINS] + [
            self.FRONTEND_HOST
        ]

    PROJECT_NAME: str
    SENTRY_DSN: HttpUrl | None = None
    # Cloudflare Turnstile keeps automated signups out. Verification only
    # happens when a secret key is set, so a deployment without one leaves
    # signups as they were.
    TURNSTILE_SECRET_KEY: str | None = None
    # The frontend hostnames a token may come from. Required once a
    # secret key is set: the verified hostname is checked against it.
    TURNSTILE_HOSTNAMES: str | None = None
    # The action the check expects back from Cloudflare.
    TURNSTILE_ACTION: str = "signup"
    # Whether new accounts may register themselves through POST /users/signup.
    # When False the route answers 403 and accounts can only be created by an
    # administrator.
    USERS_OPEN_REGISTRATION: bool = True
    # Who is told when a self-signup outside the allowlist confirms its email
    # and waits for approval. Comma-separated in .env; empty sends nothing.
    SIGNUP_APPROVAL_NOTIFY_EMAILS: Annotated[
        list[EmailStr], NoDecode, BeforeValidator(parse_cors)
    ] = []
    # Rate limits for public auth endpoints, enforced through a Redis-backed
    # limiter shared across the uvicorn workers (see app/core/rate_limit.py).
    # Login and password recovery are keyed per account (the submitted email,
    # never the client IP); signup is keyed globally - an email can enroll at
    # most once anyway, so a per-account signup bucket would be a no-op, and
    # a shared bucket bounds the whole deployment's account-creation rate
    # instead. RATE_LIMIT_ENABLED defaults to "on outside local development";
    # an explicit value overrides that. The limits themselves are the bucket
    # sizes per endpoint.
    RATE_LIMIT_ENABLED: bool | None = None
    RATE_LIMIT_LOGIN: str = "20/minute"
    RATE_LIMIT_PASSWORD_RECOVERY: str = "5/minute"
    # New accounts per hour across the whole deployment (all workers share the
    # bucket). Mass signup means "many distinct emails", so only a global
    # cap constrains it: per-account would count only doomed re-submissions.
    RATE_LIMIT_SIGNUP: str = "60/hour"
    # Confirmation emails one account may trigger by changing its own email.
    RATE_LIMIT_EMAIL_CHANGE: str = "5/hour"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def rate_limiting_enabled(self) -> bool:
        if self.RATE_LIMIT_ENABLED is not None:
            return self.RATE_LIMIT_ENABLED
        # Local development (and the test suite) logs in and signs up freely.
        return self.ENVIRONMENT != "local"

    # Runs are sampled for CPU, memory, threads and I/O while they
    # execute. The series is halved whenever it passes the cap.
    RUN_METRICS_INTERVAL: float = 5.0
    RUN_METRICS_MAX_SAMPLES: int = 720
    POSTGRES_SERVER: str
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str
    POSTGRES_PASSWORD: str = ""
    POSTGRES_DB: str = ""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def SQLALCHEMY_DATABASE_URI(self) -> PostgresDsn:
        return MultiHostUrl.build(
            scheme="postgresql+psycopg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_SERVER,
            port=self.POSTGRES_PORT,
            path=self.POSTGRES_DB,
        )

    NATS_URIS: str = "nats://nats:4222/"
    REDIS_URI: str = "redis://redis/"

    SMTP_TLS: bool = True
    SMTP_SSL: bool = False
    SMTP_PORT: int = 587
    SMTP_HOST: str | None = None
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    # TODO: update type to EmailStr when sqlmodel supports it
    EMAILS_FROM_EMAIL: str | None = None
    EMAILS_FROM_NAME: str | None = None

    @model_validator(mode="after")
    def _set_default_emails_from(self) -> Self:
        if not self.EMAILS_FROM_NAME:
            self.EMAILS_FROM_NAME = self.PROJECT_NAME
        return self

    EMAIL_RESET_TOKEN_EXPIRE_HOURS: int = 48

    @computed_field  # type: ignore[prop-decorator]
    @property
    def emails_enabled(self) -> bool:
        return bool(self.SMTP_HOST and self.EMAILS_FROM_EMAIL)

    # TODO: update type to EmailStr when sqlmodel supports it
    EMAIL_TEST_USER: str = "test@example.com"
    # TODO: update type to EmailStr when sqlmodel supports it
    FIRST_SUPERUSER: str
    FIRST_SUPERUSER_PASSWORD: str

    # External services
    GEMINI_API_KEY: str | None = None

    MAX_FILES_IN_GROUP: int = 1000

    def _check_default_secret(self, var_name: str, value: str | None) -> None:
        if value == "changethis":
            message = (
                f'The value of {var_name} is "changethis", '
                "for security, please change it, at least for deployments."
            )
            if self.ENVIRONMENT == "local":
                warnings.warn(message, stacklevel=1)
            else:
                raise ValueError(message)

    @model_validator(mode="after")
    def _enforce_non_default_secrets(self) -> Self:
        self._check_default_secret("SECRET_KEY", self.SECRET_KEY)
        self._check_default_secret("POSTGRES_PASSWORD", self.POSTGRES_PASSWORD)
        self._check_default_secret(
            "FIRST_SUPERUSER_PASSWORD", self.FIRST_SUPERUSER_PASSWORD
        )

        return self


settings = Settings()  # type: ignore
