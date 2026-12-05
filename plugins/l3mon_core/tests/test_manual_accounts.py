"""Manual accounts: the organisers make every team and every participant in CTFd's admin pages, and nothing is sent by e-mail.

Switched on with the environment name L3MON_MANUAL_ACCOUNTS (the quick-start image sets it). Switched off, which is the default, the platform behaves exactly as
before: registration, e-mail checks, password reset by mail and studio set-up all work as they did.

Switched on:
  * the pages and forms that make accounts or send mail (register, reset, confirm, team set-up, outside sign-in) answer the sign-in page with a plain
    sentence and the status 403, and make nothing;
  * the sign-in page shows no "Forgot your password?" link and no "Run the setup" link (the generated page still carries both; the platform removes them);
  * a signed-in participant who is in no team is signed out with a sentence that says to ask an organiser (CTFd would show a studio set-up page that cannot work);
  * the crew is never held up, the API and the static files are untouched, and the studio rename lock has no date in it.

Run through tools/run-ctfd-tests.sh:
    L3MON_MOUNT_PLUGINS=1 tools/run-ctfd-tests.sh l3mon/ctfd:dev -- -q -p no:randomly -p no:cacheprovider /l3mon_tests/l3mon_core/test_manual_accounts.py
"""
import pytest

from CTFd.models import Teams, Users, db
from CTFd.plugins.l3mon_core import studio_rules
from tests.helpers import create_ctfd, destroy_ctfd, gen_team, gen_user, login_as_user

CLOSED_PAGES = ("/register", "/register/studio", "/register/account", "/register/verify", "/reset", "/reset/abc", "/reset_password", "/reset_password/abc", "/confirm", "/confirm/abc", "/teams/new", "/teams/join", "/teams/invite", "/oauth", "/auth/ctftime", "/auth/google")
SENTENCE = "organisers"


def make_world(monkeypatch, manual):
    if manual:
        monkeypatch.setenv("L3MON_MANUAL_ACCOUNTS", "1")
    else:
        monkeypatch.delenv("L3MON_MANUAL_ACCOUNTS", raising=False)
    app = create_ctfd(enable_plugins=True, user_mode="teams", ctf_theme="l3mon")
    with app.app_context():
        team = gen_team(db, name="Alpha", email="alpha@event.local", member_count=2)
        alice, ben = sorted(team.members, key=lambda u: u.id)  # alice is the captain (gen_team makes the first member the captain), ben is not
        alice.name, alice.email, alice.password = "alice", "alice@event.local", "alice-pass-12345"
        ben.name, ben.email, ben.password = "ben", "ben@event.local", "ben-pass-12345"
        loner = gen_user(db, name="loner", email="loner@event.local", password="loner-pass-12345", verified=True)
        db.session.commit()
    return app


@pytest.fixture()
def manual(monkeypatch):
    app = make_world(monkeypatch, manual=True)
    yield app
    destroy_ctfd(app)


@pytest.fixture()
def normal(monkeypatch):
    app = make_world(monkeypatch, manual=False)
    yield app
    destroy_ctfd(app)


# ------------------------------------------------------------------ switched off: nothing changes

def test_switched_off_registration_and_reset_still_work_as_before(normal):
    with normal.app_context(), normal.test_client() as client:
        assert client.get("/register").status_code == 200
        assert client.get("/reset_password").status_code == 200
        page = client.get("/login").get_data(as_text=True)
        assert "Forgot your password?" in page, "the sign-in page is the generated one, untouched"
        assert 'href="/register"' in page


def test_switched_off_the_rename_lock_keeps_the_real_start_date(normal):
    with normal.app_context():
        assert studio_rules.rename_locked_from() == studio_rules.DEFAULT_RENAME_LOCKED_FROM


# ------------------------------------------------------------------ switched on: the doors are closed

@pytest.mark.parametrize("path", CLOSED_PAGES)
def test_a_visitor_asking_for_a_door_that_makes_accounts_gets_the_sign_in_page_and_a_sentence(manual, path):
    with manual.app_context(), manual.test_client() as client:
        r = client.get(path)
        assert r.status_code == 403, path
        body = r.get_data(as_text=True)
        assert SENTENCE in body, path
        assert 'name="password"' in body, f"{path} must end on the sign-in form"


def test_a_registration_posted_by_hand_makes_nothing(manual):
    with manual.app_context(), manual.test_client() as client:
        before = Users.query.count()
        client.get("/register")
        with client.session_transaction() as sess:
            nonce = sess.get("nonce")
        r = client.post("/register", data={"name": "mallory", "email": "m@event.local", "password": "mallory-pass-1234", "nonce": nonce})
        assert r.status_code == 403
        assert Users.query.count() == before
        assert Users.query.filter_by(name="mallory").first() is None


def test_a_team_made_by_a_signed_in_participant_through_the_form_makes_nothing(manual):
    client = login_as_user(manual, name="alice", password="alice-pass-12345")
    with manual.app_context():
        before = Teams.query.count()
        r = client.post("/teams/new", data={"name": "Mine", "password": "abcdefgh12345"})
        assert r.status_code == 403
        assert Teams.query.count() == before


def test_the_sign_in_page_carries_no_forgot_link_and_no_setup_link(manual):
    with manual.app_context(), manual.test_client() as client:
        r = client.get("/login")
        assert r.status_code == 200
        page = r.get_data(as_text=True)
        assert "Forgot your password?" not in page
        assert 'href="/reset"' not in page
        assert 'href="/register"' not in page
        assert "Run the setup" not in page
        assert "Email and password are the way in" not in page
        assert "organisers" in page


def test_the_message_page_does_not_carry_the_links_either(manual):
    with manual.app_context(), manual.test_client() as client:
        page = client.get("/register").get_data(as_text=True)
        assert "Forgot your password?" not in page and "Run the setup" not in page


# ------------------------------------------------------------------ switched on: play still works

def test_a_participant_the_organiser_made_signs_in_and_reaches_the_board(manual):
    client = login_as_user(manual, name="alice", password="alice-pass-12345")
    with manual.app_context():
        for path in ("/board", "/scoreboard", "/team", "/settings"):
            r = client.get(path)
            assert r.status_code in (200, 302), path
            assert "/register" not in (r.headers.get("Location") or ""), path
            assert r.status_code != 403, path


def test_the_api_is_untouched_for_a_participant(manual):
    client = login_as_user(manual, name="alice", password="alice-pass-12345")
    with manual.app_context():
        assert client.get("/api/v1/users/me").status_code == 200


def test_a_participant_in_no_team_is_signed_out_with_a_sentence_about_the_organisers(manual):
    client = login_as_user(manual, name="loner", password="loner-pass-12345")
    with manual.app_context():
        for path in ("/board", "/team", "/challenges", "/guide", "/scoreboard"):
            client2 = login_as_user(manual, name="loner", password="loner-pass-12345")
            r = client2.get(path, follow_redirects=True)  # /challenges is sent on to /board by the board plugin; the participant is signed out where they land
            assert r.status_code == 403, path
            body = r.get_data(as_text=True)
            assert "team" in body and SENTENCE in body, path
            with client2.session_transaction() as sess:
                assert not sess.get("id"), f"{path}: the participant must be signed out"
    del client


def test_the_crew_is_never_held_up(manual):
    client = login_as_user(manual, name="admin", password="password")
    with manual.app_context():
        assert client.get("/admin/config").status_code == 200
        assert client.get("/admin/teams").status_code == 200
        assert client.get("/admin/reset").status_code == 200, "the crew's own reset page is not the player's reset"
        assert client.get("/api/v1/teams").status_code == 200


def test_the_crew_can_still_make_participants_and_teams_by_the_api_with_a_placeholder_address(manual):
    client = login_as_user(manual, name="admin", password="password")
    with manual.app_context():
        r = client.post("/api/v1/teams", json={"name": "Beta", "email": "beta@event.local", "password": "beta-team-pass-1"})
        assert r.status_code == 200, r.get_data(as_text=True)
        r = client.post("/api/v1/users", json={"name": "bob", "email": "bob@event.local", "password": "bob-pass-12345", "type": "user", "verified": True, "hidden": False, "banned": False})
        assert r.status_code == 200, r.get_data(as_text=True)


# ------------------------------------------------------------------ no date in the bare platform

def test_switched_on_the_rename_lock_has_no_date_in_it(manual):
    with manual.app_context():
        assert studio_rules.rename_locked_from() == studio_rules._MAX_EPOCH


def test_switched_on_a_crew_setting_still_moves_the_rename_lock(manual):
    from CTFd.utils import set_config

    with manual.app_context():
        set_config("l3mon_rename_locked_from", "1800000000")
        assert studio_rules.rename_locked_from() == 1800000000


# ------------------------------------------------------------------ the studio page of a team the organiser made

def test_the_first_person_the_organiser_adds_to_a_captainless_team_becomes_its_captain(manual):
    admin = login_as_user(manual, name="admin", password="password")
    with manual.app_context():
        r = admin.post("/api/v1/teams", json={"name": "Gamma", "email": "gamma@event.local", "password": "gamma-team-pass-1"})
        team_id = r.get_json()["data"]["id"]
        ids = []
        for name in ("first", "second"):
            r = admin.post("/api/v1/users", json={"name": name, "email": f"{name}@event.local", "password": f"{name}-pass-12345", "type": "user", "verified": True, "hidden": False, "banned": False})
            ids.append(r.get_json()["data"]["id"])
        assert Teams.query.get(team_id).captain_id is None
        assert admin.post(f"/api/v1/teams/{team_id}/members", json={"user_id": ids[0]}).status_code == 200
        assert Teams.query.get(team_id).captain_id == ids[0]
        assert admin.post(f"/api/v1/teams/{team_id}/members", json={"user_id": ids[1]}).status_code == 200
        assert Teams.query.get(team_id).captain_id == ids[0], "the second member never takes the chair"


def test_a_captain_the_organiser_chose_is_never_replaced(manual):
    admin = login_as_user(manual, name="admin", password="password")
    with manual.app_context():
        team = Teams.query.filter_by(name="Alpha").first()
        chosen = team.captain_id
        newcomer = gen_user(db, name="newcomer", email="newcomer@event.local", password="newcomer-pass-12345", verified=True)
        assert admin.post(f"/api/v1/teams/{team.id}/members", json={"user_id": newcomer.id}).status_code == 200
        assert Teams.query.get(team.id).captain_id == chosen


def test_switched_off_the_organiser_adding_a_member_does_not_choose_a_captain(normal):
    admin = login_as_user(normal, name="admin", password="password")
    with normal.app_context():
        r = admin.post("/api/v1/teams", json={"name": "Gamma", "email": "gamma@event.local", "password": "gamma-team-pass-1"})
        team_id = r.get_json()["data"]["id"]
        user = gen_user(db, name="solo", email="solo@event.local", password="solo-pass-12345", verified=True)
        assert admin.post(f"/api/v1/teams/{team_id}/members", json={"user_id": user.id}).status_code == 200
        assert Teams.query.get(team_id).captain_id is None


def test_the_captains_studio_page_has_no_invite_box_and_no_seat_count_when_the_organisers_make_the_teams(manual):
    client = login_as_user(manual, name="alice", password="alice-pass-12345")
    with manual.app_context():
        page = client.get("/team").get_data(as_text=True)
        assert "Invite people" not in page
        assert "The crew, 2 of" not in page and "The crew, 2" in page


def test_a_members_studio_page_does_not_say_how_many_people_a_studio_holds(manual):
    client = login_as_user(manual, name="ben", password="ben-pass-12345")
    with manual.app_context():
        page = client.get("/team").get_data(as_text=True)
        assert "holds up to" not in page
        assert "Your captain" in page


def test_switched_off_the_captains_studio_page_has_the_invite_box(normal):
    client = login_as_user(normal, name="alice", password="alice-pass-12345")
    with normal.app_context():
        assert "Invite people" in client.get("/team").get_data(as_text=True)


def test_switched_off_a_members_studio_page_says_how_many_people_a_studio_holds(normal):
    client = login_as_user(normal, name="ben", password="ben-pass-12345")
    with normal.app_context():
        assert "holds up to" in client.get("/team").get_data(as_text=True)


def test_the_crew_is_not_turned_away_from_the_closed_doors(manual):
    """An organiser who is signed in and opens one of the pages that make accounts gets CTFd's own answer, not the sentence for visitors."""
    admin = login_as_user(manual, name="admin", password="password")
    with manual.app_context():
        for path in ("/teams/new", "/teams/join", "/register/studio"):
            r = admin.get(path)
            assert b"Accounts are made by the organisers" not in r.get_data(), path


def test_after_a_participant_is_signed_out_for_having_no_team_the_sign_in_form_on_that_page_works(manual):
    """The sign-out clears the session, and CTFd refuses a sign-in whose form carries no matching token: the page must come with a fresh one."""
    client = login_as_user(manual, name="loner", password="loner-pass-12345")
    with manual.app_context():
        r = client.get("/board")
        assert r.status_code == 403
        with client.session_transaction() as sess:
            nonce = sess.get("nonce")
        assert nonce and nonce in r.get_data(as_text=True), "the form on the page must carry the token the session now holds"
        r = client.post("/login", data={"name": "alice", "password": "alice-pass-12345", "nonce": nonce})
        assert r.status_code == 302, "the participant can sign in again, as somebody who is in a team"
        with client.session_transaction() as sess:
            assert sess.get("id")
