import sentry_sdk
from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.middleware.cors import CORSMiddleware

from app.api.main import api_router
from app.core.body_limit import UploadBodyLimitMiddleware, upload_body_limit
from app.core.config import settings
from app.lifetime import lifespan


def custom_generate_unique_id(route: APIRoute) -> str:
    return f"{route.tags[0]}-{route.name}"


if settings.SENTRY_DSN and settings.ENVIRONMENT != "local":
    sentry_sdk.init(dsn=str(settings.SENTRY_DSN), enable_tracing=True)

app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    generate_unique_id_function=custom_generate_unique_id,
    redirect_slashes=False,
    lifespan=lifespan,
)

# Added before CORS, so CORS wraps it and its 413 carries the CORS headers.
app.add_middleware(
    UploadBodyLimitMiddleware,
    paths=frozenset({f"{settings.API_V1_STR}/files/"}),
    limit=upload_body_limit,
)

# Set all CORS enabled origins
if settings.all_cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.all_cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # The app archive names its build in ETag; a frontend on another origin
        # needs this to read it, and pins the download link to that build.
        expose_headers=["ETag"],
    )

app.include_router(api_router, prefix=settings.API_V1_STR)
