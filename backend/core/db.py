from contextlib import contextmanager

from sqlalchemy import MetaData, create_engine, inspect
from sqlalchemy.schema import CreateColumn

from core.config import DATABASE_URL

metadata = MetaData()
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

@contextmanager
def transaction():
    with engine.begin() as conn:
        yield conn


def ensure_added_columns():
    """给旧命名卷补加可空/带默认值的新列；新库由 create_all 直接建全。"""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    dialect = engine.dialect
    with engine.begin() as conn:
        for table in metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            present = {column['name'] for column in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in present or column.primary_key:
                    continue
                column_ddl = str(CreateColumn(column.copy()).compile(dialect=dialect))
                conn.exec_driver_sql(f'ALTER TABLE {table.name} ADD COLUMN {column_ddl}')
