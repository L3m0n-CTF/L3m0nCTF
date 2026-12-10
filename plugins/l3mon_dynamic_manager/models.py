from CTFd.models import Challenges, db
from .schema_v1 import tables

TYPE = "ltf_personalized"
CODES = tuple(f"LTF{i:03}" for i in range(1, 102))
roster, batches, artifacts, activations, incidents, downloads = tables(db.metadata)


class PersonalizedChallenge(Challenges):
    __mapper_args__ = {"polymorphic_identity": TYPE}


class Assignment(db.Model):
    __table__ = roster


class Batch(db.Model):
    __table__ = batches


class Artifact(db.Model):
    __table__ = artifacts


class Activation(db.Model):
    __table__ = activations


class Incident(db.Model):
    __table__ = incidents


class Download(db.Model):
    __table__ = downloads


def active_id(challenge_id):
    latest = Activation.query.filter_by(challenge_id=challenge_id).order_by(Activation.id.desc()).first()
    return latest.batch_id if latest else None
