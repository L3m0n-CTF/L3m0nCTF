"""Manual accounts: the organisers make every team and every participant in CTFd's admin pages, and nothing is sent by e-mail.

The quick-start image switches this on (environment name L3MON_MANUAL_ACCOUNTS). Switched off, which is the default, nothing here runs and the
platform behaves as before.

Switched on:
  * the pages and forms that make accounts or send mail (register, reset, confirm, studio set-up, outside sign-in) answer the sign-in page with a
    plain sentence and the status 403, and make nothing. CTFd's own `registration_visibility: private` would answer these with a bare 404;
  * the sign-in page (a generated file this repository does not edit) carries a "Forgot your password?" link and a "Run the setup" link that lead to
    those closed doors: the platform takes them out of the page it sends, and the test of this module fails if the generated markup changes so that
    they come back;
  * a signed-in participant who is in no team is signed out with a sentence that says to ask an organiser. CTFd would send them to a studio set-up
    page, which cannot work here. A team-less account is a slip of the organiser, never a state the participant can repair;
  * the first person the organiser adds to a team that has no captain becomes its captain (CTFd's admin page does not ask, and the studio page reads
    "Your captain, , looks after the studio" without one). The organiser can still pick another captain on the team's edit page;
  * the studio page (also generated) loses its invite box, its "holds up to N people" sentence and the "of N" in the crew heading: nobody joins a
    studio by a link here, and the organisers set no size;
  * the crew is never held up, the API and the static files are never touched, and the studio rename lock has no date (see studio_rules).

CTFd still wants one unique e-mail value per account. The organiser types a placeholder (alice@event.local); nothing is ever sent to it.
"""
import os
import re

from flask import render_template, request, session

SWITCH = "L3MON_MANUAL_ACCOUNTS"
CLOSED_DOOR = "Accounts are made by the organisers. If you do not have a name and a password yet, ask the organisers."
NO_TEAM = "Your account is not in a team yet. Ask the organisers to add you to your team, then sign in again."
ORGANISERS_LINE = "Your organisers gave you a name and a password."

# A door is closed when the path is the prefix, or the prefix followed by "/" or "_" (so /reset also closes /reset/<data> and /reset_password/<data>).
CLOSED_PREFIXES = ("/register", "/reset", "/confirm", "/oauth", "/redirect", "/auth")
CLOSED_EXACT = ("/teams/new", "/teams/join", "/teams/invite")
# A team-less participant is signed out when they ask for a page; these are never pages.
PASS_THROUGH_PREFIXES = ("/api/", "/themes/", "/files/", "/plugins/", "/static/", "/l3mon/", "/login", "/logout", "/healthcheck", "/readyz", "/healthz", "/robots.txt")

# The generated sign-in page (ui/theme/l3mon/templates/_login.html, from the UI repository): the three pieces that belong to sign-up and mail.
_FORGOT_LINK = re.compile(r'<a\b[^>]*\bhref="/reset"[^>]*>[^<]*</a>\s*')
_SETUP_LINE = re.compile(r'<p\b[^>]*\bclass="alt-setup"[^>]*>.*?</p>\s*', re.S)
_NO_ALTERNATIVE = re.compile(r'(<p\b[^>]*\bclass="alt-none"[^>]*>)[^<]*(</p>)')
# The generated studio page (ui/theme/l3mon/templates/_team.html): the invite box, the size of a studio, and "of N" in the crew heading.
_INVITE_BOX = re.compile(r'<section\b[^>]*aria-labelledby="tm-inv-h"[^>]*>.*?</section>\s*', re.S)
_HOLDS_UP_TO = re.compile(r"\s*A studio holds up to \d+ people\.")
_CREW_SEATS = re.compile(r'(<h2\b[^>]*\bid="tm-crew-h"[^>]*>The crew, \d+)\s+of\s+\d+')


def switched_on(app=None) -> bool:
    if app is not None and app.config.get(SWITCH) is not None:
        return bool(app.config[SWITCH])
    return os.environ.get(SWITCH, "").strip().lower() in ("1", "true", "yes", "on")


def _is_closed_door(path: str) -> bool:
    if path in CLOSED_EXACT:
        return True
    return any(path == prefix or path.startswith((prefix + "/", prefix + "_")) for prefix in CLOSED_PREFIXES)


def _sign_in_page(message: str):
    return render_template("login.html", errors=[message]), 403


def _the_closed_doors_and_the_teamless():
    from CTFd.utils import get_config
    from CTFd.utils.security.csrf import generate_nonce
    from CTFd.utils.user import get_current_user, is_admin

    if is_admin():
        return None
    path = request.path
    if _is_closed_door(path):
        return _sign_in_page(CLOSED_DOOR)
    if request.method not in ("GET", "HEAD") or path.startswith(PASS_THROUGH_PREFIXES) or get_config("user_mode") != "teams":
        return None
    user = get_current_user()
    if user is not None and user.type != "admin" and user.team_id is None:
        session.clear()
        session["nonce"] = generate_nonce()  # the sign-in form on the page below needs one (CTFd sets it earlier in the request, before the clear)
        return _sign_in_page(NO_TEAM)
    return None


def _tidy_the_generated_pages(response):
    if response.mimetype != "text/html" or response.direct_passthrough:
        return response
    path = request.path
    if path == "/team" and request.method == "GET":
        page = response.get_data(as_text=True)
        cleaned = _CREW_SEATS.sub(lambda m: m.group(1), _HOLDS_UP_TO.sub("", _INVITE_BOX.sub("", page)))
    elif path == "/login" or _is_closed_door(path):
        page = response.get_data(as_text=True)
        cleaned = _NO_ALTERNATIVE.sub(lambda m: m.group(1) + ORGANISERS_LINE + m.group(2), _SETUP_LINE.sub("", _FORGOT_LINK.sub("", page)))
    else:
        return response
    if cleaned != page:
        response.set_data(cleaned)
    return response


def _make_the_first_member_the_captain(response):
    """After the organiser adds a member to a team that has no captain: that member sits in the captain's chair."""
    if request.endpoint != "api.teams_team_members" or request.method != "POST" or response.status_code != 200:
        return response
    from CTFd.models import Teams, db

    team = Teams.query.filter_by(id=(request.view_args or {}).get("team_id")).first()
    body = request.get_json(silent=True) or {}
    user_id = body.get("user_id")
    if team is not None and team.captain_id is None and isinstance(user_id, int) and any(member.id == user_id for member in team.members):
        team.captain_id = user_id
        db.session.commit()
    return response


def install(app) -> None:
    """Register the hooks when the switch is on. Does nothing otherwise (so the tests of every other behaviour run as before)."""
    if not switched_on(app) or "l3mon_manual_accounts" in app.extensions:
        return
    app.extensions["l3mon_manual_accounts"] = True
    app.before_request(_the_closed_doors_and_the_teamless)
    app.after_request(_tidy_the_generated_pages)
    app.after_request(_make_the_first_member_the_captain)
