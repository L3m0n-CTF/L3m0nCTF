"""Initial plugin schema, shared with the immutable first migration."""
import sqlalchemy as sa


def tables(metadata):
    def integer(name, target, **kwargs):
        return sa.Column(name, sa.Integer, sa.ForeignKey(target, ondelete="CASCADE"), nullable=False, **kwargs)

    def pk():
        return sa.Column("id", sa.Integer, primary_key=True)

    def timestamp():
        return sa.Column("created", sa.DateTime, nullable=False, server_default=sa.func.now())

    roster = sa.Table("ltf_assignment", metadata,
        sa.Column("code", sa.String(6), primary_key=True),
        integer("team_id", "teams.id", unique=True))
    batch = sa.Table("ltf_batch", metadata, pk(), integer("challenge_id", "challenges.id"),
        sa.Column("release", sa.String(64), nullable=False),
        sa.Column("directory", sa.String(32), nullable=False, unique=True), timestamp(),
        sa.UniqueConstraint("challenge_id", "release"))
    artifact = sa.Table("ltf_artifact", metadata, pk(), integer("batch_id", "ltf_batch.id"),
        integer("team_id", "teams.id"), sa.Column("code", sa.String(6), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False), sa.Column("size", sa.Integer, nullable=False),
        sa.Column("flag_digest", sa.String(64), nullable=False, unique=True),
        sa.UniqueConstraint("batch_id", "team_id"), sa.UniqueConstraint("batch_id", "code"))
    activation = sa.Table("ltf_activation", metadata, pk(), integer("challenge_id", "challenges.id", index=True),
        sa.Column("batch_id", sa.Integer, sa.ForeignKey("ltf_batch.id", ondelete="CASCADE")),
        sa.Column("actor_id", sa.Integer, nullable=False), timestamp())
    incident = sa.Table("ltf_incident", metadata, pk(), integer("artifact_id", "ltf_artifact.id"),
        integer("submitting_team_id", "teams.id"), timestamp(),
        sa.Column("state", sa.String(20), nullable=False, server_default="new"))
    download = sa.Table("ltf_download", metadata, pk(), integer("artifact_id", "ltf_artifact.id"), timestamp())
    return roster, batch, artifact, activation, incident, download
