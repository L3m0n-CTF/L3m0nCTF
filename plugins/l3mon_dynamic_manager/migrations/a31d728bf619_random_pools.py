import sqlalchemy as sa

revision = "a31d728bf619"
down_revision = "9e4a12d87b06"


def upgrade(op):
    inspector = sa.inspect(op.get_bind())
    if "pooled" not in {c["name"] for c in inspector.get_columns("ltf_batch")}:
        op.add_column("ltf_batch", sa.Column("pooled", sa.Boolean, nullable=False, server_default="0"))
    columns = {c["name"]: c for c in inspector.get_columns("ltf_artifact")}
    if not columns["team_id"]["nullable"]:
        op.alter_column("ltf_artifact", "team_id", existing_type=sa.Integer(), nullable=True)
