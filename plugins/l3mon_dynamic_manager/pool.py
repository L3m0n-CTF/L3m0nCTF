"""Serialize assignments per batch across all web workers."""
import secrets

from CTFd.models import Teams
from .models import Artifact, Batch


def assign(batch_id, team_ids):
    Batch.query.filter_by(id=batch_id).with_for_update().one()
    rows = Artifact.query.filter_by(batch_id=batch_id).with_for_update().all()
    owners = {row.team_id: row for row in rows if row.team_id is not None}
    available = [row for row in rows if row.team_id is None]
    missing = set(team_ids) - owners.keys()
    if len(missing) > len(available):
        raise ValueError("This batch has no available variant for every requested team.")
    secrets.SystemRandom().shuffle(available)
    for team_id in sorted(missing):
        row = available.pop()
        row.team_id = team_id
        owners[team_id] = row
    return owners


def assign_registered(batch):
    team_ids = [team_id for (team_id,) in Teams.query.with_entities(Teams.id).filter_by(banned=False).all()]
    assign(batch.id, team_ids)
