from sqlmodel import Session, create_engine, select

from app.core.config import settings
from app.core.security import get_password_hash
from app.databases import definition_hash
from app.models import (
    Database,
    DatabaseStatus,
    DatabaseVersion,
    Tool,
    ToolDatabase,
    ToolStatus,
    User,
)

engine = create_engine(str(settings.SQLALCHEMY_DATABASE_URI))


# make sure all SQLModel models are imported (app.models) before initializing DB
# otherwise, SQLModel might fail to initialize relationships properly
# for more details: https://github.com/fastapi/full-stack-fastapi-template/issues/28


def init_db(session: Session) -> None:
    # Tables should be created with Alembic migrations
    # But if you don't want to use migrations, create
    # the tables un-commenting the next lines
    # from sqlmodel import SQLModel

    # This works because the models are already imported and registered from app.models
    # SQLModel.metadata.create_all(engine)

    user = session.exec(
        select(User).where(User.email == settings.FIRST_SUPERUSER)
    ).first()
    if not user:
        # The one and only superuser is bootstrapped here from the environment.
        # There is no API that creates or promotes superusers (the create and
        # update schemas carry no is_superuser), and the partial unique index
        # from the single-superuser migration makes "at most one" a database
        # invariant as well. The bootstrap account skips the default role: a
        # superuser bypasses the permission checks anyway.
        user = User(
            email=settings.FIRST_SUPERUSER,
            hashed_password=get_password_hash(settings.FIRST_SUPERUSER_PASSWORD),
            is_superuser=True,
            is_active=True,
        )
        session.add(user)
        session.commit()

    sleep_tool = session.exec(select(Tool).where(Tool.name == "Sleep")).first()
    if not sleep_tool:
        print("Creating example Sleep tool")
        sleep_tool = Tool(
            name="Sleep",
            description="This is an example tool to simulate a long run. The tool will sleep for the number of seconds requested.",
            image="https://images.unsplash.com/photo-1415604934674-561df9abf539?w=500&auto=format&fit=crop&q=60",
            command="sleep {{SECONDS}}",
            enabled=True,
            owner_id=user.id,
            params=[
                {
                    "name": "SECONDS",
                    "description": "Number of seconds to sleep for.",
                    "param_type": "int",
                    "default": 5,
                    "required": True,
                }
            ],
        )
        session.add(sleep_tool)
        session.commit()

    # A reference database small enough to install in a second: it exercises
    # the whole path (database, version, attach, mount) without a download.
    example_database = session.exec(
        select(Database).where(Database.name == "example-db")
    ).first()
    if example_database is None:
        print("Creating example example-db database")
        example_database = Database(
            name="example-db",
            description="A tiny local database for trying reference data: one text file, no downloads.",
            install_command=(
                "set -euo pipefail\n"
                'mkdir -p "$CPG_DATA_DIR"\n'
                'printf "example database %s %s\\n" '
                '"$CPG_DATA_NAME" "$CPG_DATA_VERSION" '
                '> "$CPG_DATA_DIR/README.txt"\n'
            ),
            install_vars=[],
        )
        session.add(example_database)
        session.commit()
        session.refresh(example_database)

    example_version = session.exec(
        select(DatabaseVersion).where(
            DatabaseVersion.database_id == example_database.id,
            DatabaseVersion.version == "1",
        )
    ).first()
    if example_version is None:
        print("Creating example-db version 1")
        example_version = DatabaseVersion(
            database_id=example_database.id,
            version="1",
            install_command=example_database.install_command,
            install_vars=[],
            status=DatabaseStatus.uninstalled,
        )
        example_version.definition_hash = definition_hash(example_version)
        session.add(example_version)
        session.commit()
        session.refresh(example_version)

    example_tool = session.exec(
        select(Tool).where(Tool.name == "Example Database")
    ).first()
    if example_tool is None:
        print("Creating example Example Database tool")
        example_tool = Tool(
            name="Example Database",
            description="Example tool that reads a small reference database mounted at /data/example-db.",
            command="cat {{ database.path }}/README.txt",
            enabled=True,
            is_default=True,
            owner_id=user.id,
            status=ToolStatus.uninstalled,
            params=[],
        )
        session.add(example_tool)
        session.commit()
        session.refresh(example_tool)

    attachment = session.exec(
        select(ToolDatabase).where(
            ToolDatabase.tool_id == example_tool.id,
            ToolDatabase.name == "example-db",
        )
    ).first()
    if attachment is None:
        print("Attaching example-db to the Example Database tool")
        session.add(
            ToolDatabase(
                tool_id=example_tool.id,
                name="example-db",
                database_id=example_database.id,
                required=True,
                default_version_id=example_version.id,
            )
        )
        session.commit()
