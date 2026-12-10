import csv
import io
import json
import re

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError
from CTFd.models import Challenges, Teams, db
from CTFd.plugins.l3mon_core import activity
from CTFd.utils.decorators import admins_only
from CTFd.utils.user import get_current_user
from .models import Activation, Artifact, Assignment, Batch, Incident, TYPE, active_id
from .pool import assign_registered
from .storage import BATCH_LIMIT, stage, verify

admin = Blueprint("ltf_admin", __name__, template_folder="templates", url_prefix="/admin/dynamic-challenges")


def signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="ltf-roster-preview-v1")


def parse_roster(upload):
    data = upload.read(131073)
    if len(data) > 131072:
        raise ValueError("Roster exceeds 128 KiB.")
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    result = {}
    for row in reader:
        code = (row.get("Team ID") or row.get("team_code") or "").strip()
        name = (row.get("Team Name") or row.get("team_name") or "").strip()
        team = Teams.query.filter_by(name=name).first()
        if not re.fullmatch(r"[A-Z0-9_-]{1,6}", code) or code in result or not team or team.name != name:
            raise ValueError(f"Roster row {reader.line_num} has an unknown team, duplicate code or missing field.")
        result[code] = (team.id, team.name)
    if not 1 <= len(result) <= 110 or len({item[0] for item in result.values()}) != len(result):
        raise ValueError("The roster must contain 1 to 110 unique codes and matching registered teams.")
    return [(code, *result[code]) for code in sorted(result)]


def home():
    return redirect(url_for("ltf_admin.dashboard"))


@admin.errorhandler(ValueError)
def invalid(exc):
    db.session.rollback()
    return render_template("ltf/error.html", message=str(exc)), 400


@admin.errorhandler(IntegrityError)
def conflict(exc):
    db.session.rollback()
    return render_template("ltf/error.html", message="Conflicting roster, release or flag. Refresh and review."), 409


@admin.get("")
@admins_only
def dashboard():
    challenges = Challenges.query.filter_by(type=TYPE).order_by(Challenges.name).all()
    page = max(1, request.args.get("page", 1, type=int))
    query = db.session.query(Incident, Artifact, Batch).join(Artifact, Incident.artifact_id == Artifact.id).join(
        Batch, Artifact.batch_id == Batch.id)
    state = request.args.get("state")
    if state:
        query = query.filter(Incident.state == state)
    return render_template("ltf/admin.html", challenges=challenges, mapped=Assignment.query.count(),
                           batches=Batch.query.order_by(Batch.id.desc()).all(),
                           active={c.id: active_id(c.id) for c in challenges},
                           alerts=query.order_by(Incident.id.desc()).offset((page-1)*50).limit(51).all(),
                           page=page, state=state or "")


@admin.post("/roster")
@admins_only
def roster():
    upload = request.files.get("roster")
    if not upload:
        raise ValueError("Select the roster CSV.")
    rows = parse_roster(upload)
    return render_template("ltf/preview.html", rows=rows, token=signer().dumps(rows))


@admin.post("/roster/confirm")
@admins_only
def confirm():
    try:
        rows = signer().loads(request.form.get("preview", ""), max_age=1800)
    except BadSignature:
        raise ValueError("Preview expired or invalid. Upload the roster again.")
    for code, team_id, name in rows:
        team = Teams.query.get(team_id)
        existing = Assignment.query.get(code)
        if not team or team.name != name or (existing and existing.team_id != team_id):
            raise ValueError("The roster changed or conflicts with a saved assignment. Review it again.")
        if not existing:
            db.session.add(Assignment(code=code, team_id=team_id))
    activity.queue("ltf.roster.confirmed", detail={"teams": len(rows)})
    db.session.commit()
    return home()


@admin.get("/roster.csv")
@admins_only
def export():
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(("team_code", "ctfd_team_id"))
    writer.writerows(Assignment.query.with_entities(Assignment.code, Assignment.team_id).order_by(Assignment.code))
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=teams.csv"})


@admin.post("/batches")
@admins_only
def upload():
    if not request.content_length or request.content_length > BATCH_LIMIT + 2**20:
        abort(413)
    cid = request.form.get("challenge_id", type=int)
    if not Challenges.query.filter_by(id=cid, type=TYPE).first():
        raise ValueError("Select a Team Personalized Static challenge.")
    bundle = request.files.get("batch")
    if not bundle:
        raise ValueError("Select a batch ZIP.")
    batch = stage(bundle.stream, cid)
    activity.record("ltf.batch.staged", target=str(batch.id))
    flash("All variants validated. Review the release before publishing.", "success")
    return home()


@admin.post("/batches/<int:batch_id>/<action>")
@admins_only
def activate(batch_id, action):
    if action not in {"publish", "withdraw"}:
        abort(404)
    batch = Batch.query.get_or_404(batch_id)
    Challenges.query.filter_by(id=batch.challenge_id, type=TYPE).with_for_update().one()
    latest = Activation.query.filter_by(challenge_id=batch.challenge_id).order_by(Activation.id.desc()).with_for_update().first()
    previous = latest.batch_id if latest else None
    if str(previous or 0) != request.form.get("expected"):
        raise ValueError("The active batch changed. Refresh before confirming.")
    target = batch.id if action == "publish" else None
    if target == previous:
        return home()
    if target:
        verify(batch)
        if batch.pooled:
            assign_registered(batch)
    elif previous != batch.id:
        raise ValueError("Only an active release can be withdrawn.")
    db.session.add(Activation(challenge_id=batch.challenge_id, batch_id=target, actor_id=get_current_user().id))
    activity.queue("ltf.batch." + action, target=str(batch.id))
    db.session.commit()
    return home()


@admin.get("/batches/<int:batch_id>/report")
@admins_only
def report(batch_id):
    batch = Batch.query.get_or_404(batch_id)
    rows = Artifact.query.filter_by(batch_id=batch.id).order_by(Artifact.code).all()
    return {"release": batch.release, "challenge_id": batch.challenge_id,
            "active": active_id(batch.challenge_id) == batch.id,
            "variants": [{"team_code": r.code, "ctfd_team_id": r.team_id,
                          "sha256": r.sha256, "size": r.size} for r in rows]}


@admin.post("/alerts/<int:incident_id>")
@admins_only
def review(incident_id):
    row = Incident.query.get_or_404(incident_id)
    state = request.form.get("state")
    if state not in {"new", "investigating", "dismissed", "confirmed"}:
        raise ValueError("Unknown review status.")
    row.state = state
    activity.queue("ltf.incident.review", target=str(row.id), detail={"state": state})
    db.session.commit()
    return home()


@admin.get("/alerts/<int:incident_id>.json")
@admins_only
def evidence(incident_id):
    incident = Incident.query.get_or_404(incident_id)
    row = Artifact.query.get_or_404(incident.artifact_id)
    batch = Batch.query.get_or_404(row.batch_id)
    return Response(json.dumps(dict(incident=incident.id, timestamp=incident.created.isoformat(),
                         challenge_id=batch.challenge_id, batch_id=batch.id, artifact_id=row.id,
                         team=incident.submitting_team_id, owner=row.team_id, status=incident.state)),
                    mimetype="application/json")
