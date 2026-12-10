import sqlalchemy as sa
from CTFd.plugins.l3mon_dynamic_manager.schema_v1 import tables

revision = "9e4a12d87b06"
down_revision = None


def schema():
    metadata = sa.MetaData()
    for name in ("teams", "challenges"):
        sa.Table(name, metadata, sa.Column("id", sa.Integer, primary_key=True))
    return tables(metadata)


def upgrade(op):
    for table in schema():
        table.create(op.get_bind(), checkfirst=True)


def downgrade(op):
    for table in reversed(schema()):
        table.drop(op.get_bind(), checkfirst=True)
