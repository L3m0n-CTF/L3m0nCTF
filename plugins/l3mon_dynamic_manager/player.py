from flask import Blueprint, abort, g, request, send_file
from CTFd.models import Challenges, db
from CTFd.plugins.challenges import CTFdStandardChallenge, ChallengeResponse
from CTFd.plugins.l3mon_board import viewer
from CTFd.plugins.l3mon_core.visibility import is_visible
from CTFd.utils.dates import ctf_paused
from CTFd.utils.decorators import during_ctf_time_only, require_complete_profile, require_verified_emails
from CTFd.utils.decorators.visibility import check_challenge_visibility
from .models import Artifact, Batch, Download, Incident, PersonalizedChallenge, TYPE, active_id
from .pool import assign
from .storage import digest, root

files = Blueprint("ltf_files", __name__)


def eligible(challenge):
    who = viewer.current()
    if (who.team is None or who.team.banned or who.user.banned or challenge is None
            or challenge.type != TYPE or ctf_paused() or not is_visible(challenge, solved_ids=who.solved)):
        return None
    return who.team


def protect_submission():
    # CTFd 3.8.8 logs the request's submission even on throttling and duplicate
    # solves. Replace it before the stock handler and keep only its keyed digest.
    if request.endpoint != "api.challenges_challenge_attempt" or request.method != "POST":
        return
    data = request.get_json(silent=True) if request.is_json else request.form
    if not data or not hasattr(data, "get"):
        return
    cid = data.get("challenge_id")
    if not isinstance(cid, (int, str)):
        return
    row = Challenges.query.with_entities(Challenges.type).filter_by(id=cid).first()
    if not row or row[0] != TYPE:
        return
    value = data.get("submission")
    if not isinstance(value, str) or len(value) > 512:
        abort(400)
    try:
        g.ltf_submission = digest(value.strip())
    except UnicodeEncodeError:
        abort(400)
    if not request.is_json:
        data = data.copy()
        request.form = data
    data["submission"] = "[team file submission]"


class TeamStatic(CTFdStandardChallenge):
    id = TYPE
    name = "Team Personalized Static"
    challenge_model = PersonalizedChallenge
    templates = dict(CTFdStandardChallenge.templates,
                     create="/plugins/l3mon_dynamic_manager/assets/create.html",
                     view="/plugins/l3mon_dynamic_manager/assets/view.html")

    @classmethod
    def attempt(cls, challenge, request):
        team = eligible(challenge)
        token = getattr(g, "ltf_submission", None)
        batch_id = active_id(challenge.id)
        if team and token and batch_id:
            row = Artifact.query.filter_by(batch_id=batch_id, flag_digest=token).first()
            if row and row.team_id == team.id:
                return ChallengeResponse("correct", "Correct")
            if row and row.team_id is not None and not request.args.get("preview"):
                db.session.add(Incident(artifact_id=row.id, submitting_team_id=team.id))
                db.session.commit()
        return ChallengeResponse("incorrect", "Incorrect")


@files.get("/dynamic-files/<int:challenge_id>/download")
@viewer.player
@require_complete_profile
@during_ctf_time_only
@require_verified_emails
@check_challenge_visibility
def download(challenge_id):
    team = eligible(Challenges.query.get(challenge_id))
    if not team:
        abort(404)
    batch_id = active_id(challenge_id)
    batch = Batch.query.get(batch_id) if batch_id else None
    if not batch:
        abort(404)
    row = Artifact.query.filter_by(batch_id=batch.id, team_id=team.id).first()
    if row is None and batch.pooled:
        try:
            row = assign(batch.id, [team.id])[team.id]
        except ValueError:
            abort(409, description="All variants have been assigned. Contact an organizer.")
    if row is None:
        abort(404)
    path = root() / batch.directory / f"{row.code}.zip"
    if not path.is_file():
        abort(404)
    response = send_file(path, as_attachment=True, download_name=f"{row.code}.zip",
                         mimetype="application/zip", conditional=False, etag=False)
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    db.session.add(Download(artifact_id=row.id))
    db.session.commit()
    return response
