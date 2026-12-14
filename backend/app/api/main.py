from fastapi import APIRouter

from app.api.routes import (
    admin,
    admin_runs,
    databases,
    files,
    llm,
    login,
    rbac,
    runner,
    runs,
    settings,
    signup_allowlist,
    signup_blocklist,
    stats,
    tools,
    users,
    utils,
    websockets,
)

api_router = APIRouter()
api_router.include_router(login.router, tags=["login"])
api_router.include_router(users.router, prefix="/users", tags=["users"])
api_router.include_router(utils.router, prefix="/utils", tags=["utils"])
api_router.include_router(tools.router, prefix="/tools", tags=["tools"])
api_router.include_router(databases.router, prefix="/databases", tags=["databases"])
api_router.include_router(files.router, prefix="/files", tags=["files"])
api_router.include_router(runs.router, prefix="/runs", tags=["runs"])
api_router.include_router(runner.router, prefix="/runner", tags=["runner"])
api_router.include_router(websockets.router, prefix="/websockets", tags=["websockets"])
api_router.include_router(llm.router, prefix="/llm", tags=["llm"])
api_router.include_router(settings.router, prefix="/settings", tags=["settings"])
api_router.include_router(stats.router, prefix="/stats", tags=["stats"])
api_router.include_router(admin.router, prefix="/admin", tags=["admin"])
api_router.include_router(admin_runs.router, prefix="/admin/runs", tags=["admin"])
api_router.include_router(rbac.router, prefix="/rbac", tags=["rbac"])
api_router.include_router(
    signup_allowlist.router, prefix="/signup-allowlist", tags=["allowlist"]
)
api_router.include_router(
    signup_blocklist.router, prefix="/signup-blocklist", tags=["blocklist"]
)
