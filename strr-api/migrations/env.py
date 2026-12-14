import logging
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, event, pool, text

# 1. Passive Detection: Don't create an app, just look for one
try:
    from flask import current_app
    from strr_api import db
    # If we are in a Flask context (like your Flask tests or running the web app)
    if current_app:
        use_flask = True
        target_metadata = db.metadata
    else:
        raise ImportError
except (ImportError, RuntimeError):
    # 2. Standalone Fallback: For your Jobs and Job-tests
    use_flask = False
    from strr_api.models.base_model import SimpleBaseModel
    target_metadata = SimpleBaseModel.metadata

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)
    # strr_api's logging setup disables the loggers created before it, alembic's included, so turn them back on
    for name, existing_logger in logging.root.manager.loggerDict.items():
        if name.startswith("alembic") and isinstance(existing_logger, logging.Logger):
            existing_logger.disabled = False
logger = logging.getLogger('alembic.env')

def get_engine():
    if use_flask:
        return current_app.extensions['migrate'].db.engine
    # Standalone: use the env var you set in conftest or your job environment
    url = os.getenv("DATABASE_URL")
    return create_engine(url, poolclass=pool.NullPool)

def get_engine_url():
    if use_flask:
        return str(get_engine().url).replace('%', '%%')
    return os.getenv("DATABASE_URL").replace('%', '%%')

def get_metadata():
    return target_metadata


# Tables that a data migration creates for its own records, which no model defines, so autogenerate leaves them alone
UNMANAGED_TABLES = {"regbacklog_512_expiry_corrections"}


def include_object(obj, name, type_, reflected, compare_to):
    return not (type_ == "table" and name in UNMANAGED_TABLES)


config.set_main_option('sqlalchemy.url', get_engine_url())


def prepare_pg8000_autocommit(connection, options):
    # Alembic commits its transaction, then reads the isolation level. With
    # pg8000 that SHOW starts a DBAPI transaction invisible to SQLAlchemy.
    # End only that probe before entering an explicit autocommit block.
    if options.get("isolation_level") == "AUTOCOMMIT" and not connection.in_transaction():
        connection.connection.dbapi_connection.rollback()


def run_migrations_online():
    connectable = get_engine()
    with connectable.connect() as connection:
        if connection.dialect.driver == "pg8000":
            event.listen(connection, "set_connection_execution_options", prepare_pg8000_autocommit)
        owner_role = os.getenv("DATABASE_OWNER_ROLE")
        if owner_role:
            safe_role = owner_role.replace('"', '""')  # Escape any quotes for SQL safety
            connection.execute(text(f'SET ROLE "{safe_role}"'))
            connection.commit()

        # Only pull migrate args if Flask is actually present
        extra_args = current_app.extensions['migrate'].configure_args if use_flask else {}

        context.configure(
            connection=connection,
            target_metadata=get_metadata(),
            include_object=include_object,
            **extra_args
        )
        with context.begin_transaction():
            context.run_migrations()


def run_migrations_offline():
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url, 
        target_metadata=get_metadata(), 
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
