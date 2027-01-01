"""Unit tests for .github/scripts/cla_check.py (the CLA pull-request check)."""
from __future__ import annotations

import base64
import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "cla_check.py"
_spec = importlib.util.spec_from_file_location("cla_check", _SCRIPT)
cla = importlib.util.module_from_spec(_spec)
sys.modules["cla_check"] = cla  # dataclasses resolve their module by name
_spec.loader.exec_module(cla)

OPENER = cla.Person("alice", 1001)
MAINTAINER = cla.Person("debpalash", 4178343)


def actor(login=None, id=None, name="Someone", email="someone@example.com"):
    return {"name": name, "email": email, "login": login, "id": id}


# ── Signing comments ────────────────────────────────────────────────────


@pytest.mark.parametrize("body", [
    cla.SIGN_PHRASE,
    cla.SIGN_PHRASE + "\n",
    "  " + cla.SIGN_PHRASE.upper() + "  ",
    "Thanks!\n\n" + cla.SIGN_PHRASE + "\n\nCheers",
    cla.SIGN_PHRASE.replace(" ", "  "),
    cla.SIGN_PHRASE.removesuffix("."),  # a missing full stop changes nothing
])
def test_sign_phrase_is_recognised_on_its_own_line(body):
    assert cla.is_sign_comment(body)


@pytest.mark.parametrize("body", [
    "> " + cla.SIGN_PHRASE,  # quoting the bot is not signing
    "I will sign: " + cla.SIGN_PHRASE,
    cla.SIGN_PHRASE.replace("1.0", "0.9"),
    "",
    None,
])
def test_quotes_and_other_text_are_not_signatures(body):
    assert not cla.is_sign_comment(body)


# ── Who must sign ───────────────────────────────────────────────────────


def test_signed_opener_and_authors_pass():
    result = cla.evaluate(OPENER, False, [actor("alice", 1001), actor("bob", 1002)], {1001, 1002})
    assert result.passed


def test_unsigned_linked_author_is_listed_once():
    result = cla.evaluate(OPENER, False, [actor("bob", 1002), actor("bob", 1002)], {1001})
    assert result.unsigned == [cla.Person("bob", 1002)]


def test_opener_must_sign_even_without_commits():
    result = cla.evaluate(OPENER, False, [], set())
    assert result.unsigned == [OPENER]


def test_git_name_cannot_impersonate_the_maintainer():
    # Unlinked email with the maintainer's name: matched by account, not name.
    spoof = actor(name="debpalash", email="someone@gmail.com")
    result = cla.evaluate(OPENER, False, [spoof], {1001})
    assert result.unknown == ["debpalash <someone@gmail.com>"]


def test_maintainer_and_bots_are_exempt_by_id():
    actors = [actor("debpalash", 4178343), actor("dependabot[bot]", 49699333)]
    assert cla.evaluate(MAINTAINER, False, actors, set()).passed


def test_staff_are_exempt_by_id_but_are_not_maintainers():
    staff = cla.Person("riyaaa-04", 243995069)
    assert cla.evaluate(staff, False, [actor(staff.login, staff.id)], set()).passed
    # The same login on another account, and anyone else on the pull request, still sign.
    assert not cla.evaluate(cla.Person(staff.login, 1001), False, [], set()).passed
    assert cla.evaluate(staff, False, [actor("bob", 2002)], set()).unsigned == [cla.Person("bob", 2002)]
    assert not cla.STAFF_IDS & cla.MAINTAINER_IDS


def test_co_author_trailer_noreply_email_maps_to_account_id():
    actors = cla.co_authors("fix: x\n\nCo-authored-by: Carol <2002+carol@users.noreply.github.com>")
    result = cla.evaluate(OPENER, False, actors, {1001})
    assert result.unsigned == [cla.Person("carol", 2002)]


def test_unlinked_commit_author_noreply_email_is_not_trusted():
    # GitHub links real no-reply addresses itself; an unlinked one may name
    # someone else's account, so it must be reviewed rather than mapped.
    result = cla.evaluate(OPENER, False, [actor(name="Carol", email="2002+carol@users.noreply.github.com")],
                          {1001, 2002})
    assert not result.passed and result.unknown == ["Carol <2002+carol@users.noreply.github.com>"]


@pytest.mark.parametrize("email", ["someone@openai.com", "someone@anthropic.com", "dev@cursor.com"])
def test_people_with_work_emails_at_ai_companies_still_sign(email):
    assert cla.evaluate(OPENER, False, [actor(email=email)], {1001}).unknown == [f"Someone <{email}>"]
    assert cla.evaluate(OPENER, False, [actor("pat", 2020, email=email)], {1001}).unsigned == [cla.Person("pat", 2020)]


def test_ai_tool_co_authors_are_skipped_but_people_are_not():
    actors = cla.co_authors(
        "fix: thing\n\nCo-authored-by: Cursor Agent <cursoragent@cursor.com>\n"
        "Co-authored-by: Dave <3003+dave@users.noreply.github.com>\n"
    )
    result = cla.evaluate(OPENER, False, actors, {1001})
    assert result.unsigned == [cla.Person("dave", 3003)] and not result.unknown


def test_bot_opened_pr_skips_bot_commits_but_not_people():
    bot = cla.Person("dependabot[bot]", 49699333)
    actors = [actor(email="49699333+dependabot[bot]@users.noreply.github.com"), actor("erin", 4004)]
    result = cla.evaluate(bot, True, actors, set())
    assert result.unsigned == [cla.Person("erin", 4004)]


def test_unknown_identity_fails_the_check():
    result = cla.evaluate(OPENER, False, [actor(name="mergetest", email="test@local")], {1001})
    assert not result.passed and result.unknown == ["mergetest <test@local>"]


# ── Store and comment ───────────────────────────────────────────────────


def test_signatures_are_added_once_per_account():
    store = cla.empty_store()
    assert cla.add_signatures(store, [{"id": 1, "login": "a"}])
    assert not cla.add_signatures(store, [{"id": 1, "login": "a-renamed"}])
    assert [s["id"] for s in store["signatures"]] == [1]


def test_comment_renders_untrusted_identities_as_inert_code():
    evaluation = cla.Evaluation(unknown=["[click](https://evil.example) @everyone <a`b@x.test>"])
    body = cla.render_comment(evaluation, "https://example.test/cla")
    line = next(l for l in body.splitlines() if "evil" in l)
    assert line.startswith("- `") and line.count("`") == 2
    assert cla.SIGN_PHRASE not in body  # nobody listed as unsigned → no sign instructions


# ── End-to-end with a fake GitHub ───────────────────────────────────────


class FakeGitHub:
    repo = "debpalash/VoiceStudio"

    def __init__(self, comments, actors, store=None, pr=None, others=None, other_commits=None):
        """Hold the comments, commit authors, store and writes one test uses."""
        self.comments, self.actors = comments, actors
        self.other_commits = other_commits or {}  # PR number -> one actor per commit
        self.pr, self.others = pr or {}, others or {}
        self.files = {} if store is None else {cla.SIGNATURE_PATH: store}
        self.branch = store is not None
        self.open_prs = None
        self.statuses, self.posted, self.patched = [], [], []
        self.label_writes = []
        self.signature_commits = {}
        self.commits = [{"sha": "rec1", "commit": {"message": "chore(cla): record signature for @alice (#2586)"}}]
        self.mutations, self.runs, self.reruns = [], [], []
        self.first_attempts = {}  # run ID -> how its first attempt ended; None: GitHub fails

    def get(self, path):
        assert path.endswith(f"/pulls/{self.pr.get('number', 7)}")
        return {"number": 7, "state": "open", "user": {"login": "alice", "id": 1001, "type": "User"},
                "node_id": "PR_7", "draft": False,
                "head": {"sha": "abc"}, "base": {"repo": {"id": 99, "default_branch": "main"}}, **self.pr}

    def paginate(self, path, limit=None):
        """Return the open pull requests, signature commits or comments the path asks for."""
        if path.endswith('/pulls?state=open'):
            return self.open_prs if self.open_prs is not None else [self.get(f"/pulls/{self.pr.get('number', 7)}")]
        if "/commits?sha=" in path:
            return self.commits
        return self.comments

    def graphql(self, query, variables):
        if query.lstrip().startswith("mutation"):
            self.mutations.append(("draft" if "convertPullRequestToDraft" in query else "ready", variables["id"]))
            self.pr["draft"] = "convertPullRequestToDraft" in query
            return {}
        commits = self.actors if variables["number"] == 7 else self.other_commits.get(variables["number"], [])
        nodes = [{"commit": {"oid": "f" * 40, "authors": {
            "pageInfo": {"hasNextPage": bool(a.get("more"))},
            "nodes": [{"name": a["name"], "email": a["email"],
                       "user": {"login": a["login"], "databaseId": a["id"]} if a["id"] else None}]}}}
            for a in commits]
        return {"repository": {"pullRequest": {"commits": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}}

    def request(self, method, path, body=None):
        """Answer the REST calls the check makes and record its writes."""
        if "/commits?path=" in path:
            return 200, [{"sha": "d0c"}], {}
        if method == "GET" and "/actions/runs?" in path:
            return 200, {"workflow_runs": self.runs}, {}
        if method == "GET" and path.endswith("/attempts/1"):
            first = self.first_attempts.get(int(path.split("/")[-3]), "success")
            return (200, {"conclusion": first}, {}) if first else (502, None, {})
        if method == "POST" and path.endswith("/rerun"):
            self.reruns.append(int(path.split("/")[-2]))
            return 201, None, {}
        if method == "GET" and "/pulls/" in path:
            number = int(path.rsplit("/", 1)[1])
            return (200, {"user": self.others[number]}, {}) if number in self.others else (404, None, {})
        if "/contents/" in path and method == "GET" and "?ref=cla-signatures" not in path:
            raw = (json.dumps(self.files.get(cla.SIGNATURE_PATH, {}), indent=2) + "\n").encode()
            return 200, {"content": base64.b64encode(raw).decode()}, {}
        if "/contents/" in path and method == "GET":
            if cla.SIGNATURE_PATH not in self.files:
                return 404, None, {}
            raw = base64.b64encode(json.dumps(self.files[cla.SIGNATURE_PATH]).encode()).decode()
            return 200, {"content": raw, "sha": "s1"}, {}
        if "/contents/" in path and method == "PUT":
            self.files[cla.SIGNATURE_PATH] = json.loads(base64.b64decode(body["content"]))
            return 201, {}, {}
        if "/git/ref/heads/" in path:
            return (200 if self.branch else 404), {}, {}
        if path.endswith("/git/trees"):
            return 201, {"sha": "t"}, {}
        if path.endswith("/git/commits"):
            assert body["parents"] == []
            return 201, {"sha": "c"}, {}
        if path.endswith("/git/refs"):
            self.branch = True
            return 201, {}, {}
        if "/labels" in path and method in ("POST", "DELETE"):
            self.label_writes.append((method, path.rsplit("/issues/", 1)[1], body, len(self.statuses)))
            return 200, [], {}
        if "/statuses/" in path:
            self.statuses.append(body)
            return 201, {}, {}
        if method == "POST" and path.endswith("/comments"):
            self.posted.append(body["body"])
            return 201, {}, {}
        if method == "PATCH":
            self.patched.append(body["body"])
            return 200, {}, {}
        raise AssertionError(f"unexpected {method} {path}")


def test_first_signature_creates_the_store_and_turns_the_status_green():
    """The first signing comment creates the store, passes the check and links the record."""
    comments = [{"id": 5, "user": {"id": 1001, "login": "alice", "type": "User"},
                 "body": cla.SIGN_PHRASE, "created_at": "2026-10-02T00:00:00Z"}]
    gh = FakeGitHub(comments, [actor("alice", 1001)])
    result = cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    assert result.passed and gh.branch
    saved = gh.files[cla.SIGNATURE_PATH]["signatures"]
    assert len(saved) == 1 and len(saved[0].pop("body_sha256")) == 64
    assert saved == [{"login": "alice", "id": 1001, "pull_request": 7, "comment_id": 5,
                      "signed_at": "2026-10-02T00:00:00Z", "version": cla.CLA_VERSION, "repo_id": 99}]
    assert gh.statuses[-1]["state"] == "success" and gh.statuses[-1]["context"] == "CLA"
    assert len(gh.posted) == 1 and "/blob/rec1/signatures/v1.0/cla.json#L" in gh.posted[0]
    assert "issuecomment" not in gh.posted[0]


def test_unsigned_pr_fails_and_asks_once():
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store())
    result = cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert not result.passed and gh.statuses[-1]["state"] == "failure"
    assert len(gh.posted) == 1 and "@alice" in gh.posted[0]


def test_someone_elses_sign_comment_does_not_count():
    comments = [{"id": 5, "user": {"id": 2002, "login": "mallory", "type": "User"},
                 "body": cla.SIGN_PHRASE, "created_at": "2026-10-02T00:00:00Z"}]
    gh = FakeGitHub(comments, [actor("alice", 1001)], store=cla.empty_store())
    assert not cla.run(gh, "issue_comment", {"issue": {"number": 7}}).passed
    assert gh.files[cla.SIGNATURE_PATH]["signatures"] == []


def _comment(user_id=1001, login="alice", body=None, edited=False, user_type="User", cid=5):
    created = "2026-10-02T00:00:00Z"
    return {"id": cid, "user": {"id": user_id, "login": login, "type": user_type},
            "body": cla.SIGN_PHRASE if body is None else body,
            "created_at": created, "updated_at": "2026-10-03T00:00:00Z" if edited else created}


def test_edited_sign_comments_do_not_count():
    gh = FakeGitHub([_comment(edited=True)], [actor("alice", 1001)], store=cla.empty_store())
    assert not cla.run(gh, "issue_comment", {"issue": {"number": 7}}).passed
    assert gh.files[cla.SIGNATURE_PATH]["signatures"] == []


def test_stored_signature_records_a_hash_of_the_comment():
    gh = FakeGitHub([_comment()], [actor("alice", 1001)], store=cla.empty_store())
    cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    stored = gh.files[cla.SIGNATURE_PATH]["signatures"][0]
    assert len(stored["body_sha256"]) == 64 and stored["pull_request"] == 7


@pytest.mark.parametrize("email", [
    "noreply@openai.com", "codex@openai.com", "175728472+Copilot@users.noreply.github.com",
    "cursoragent@cursor.com", "41898282+github-actions[bot]@users.noreply.github.com",
])
def test_agent_co_author_trailers_never_need_to_sign(email):
    trailer = {**actor(email=email), "trailer": True}
    assert cla.evaluate(OPENER, False, [trailer], {1001}).passed


@pytest.mark.parametrize("email", ["claude@users.noreply.github.com", "noreply@openai.com"])
def test_unlinked_commit_author_with_a_tool_address_fails_closed(email):
    # Anyone can commit under a tool address; only GitHub's account link counts.
    result = cla.evaluate(OPENER, False, [actor(email=email)], {1001})
    assert not result.passed and result.unknown


def test_linked_bot_accounts_are_skipped_but_linked_people_are_not():
    bot = actor("renovate[bot]", 29139614, email="29139614+renovate[bot]@users.noreply.github.com")
    person = actor("claude", 5005, email="claude@users.noreply.github.com")
    result = cla.evaluate(OPENER, False, [bot, person], {1001})
    assert result.unsigned == [cla.Person("claude", 5005)]


def test_superseded_pull_request_authors_must_sign():
    assert cla.superseded_numbers("Consolidates fixes.\nSupersedes #12, #15 and #12.\nCloses #99") == [12, 15]


def _issue_event(labels):
    return {"issue": {"number": 42, "labels": [{"name": l} for l in labels]}, "repository": {"id": 99}}


def _with_reactions(gh):
    gh.reactions = []
    original = gh.request

    def request(method, path, body=None):
        if path.endswith("/reactions"):
            gh.reactions.append(path)
            return 201, {}, {}
        return original(method, path, body)

    gh.request = request
    return gh


def test_past_contributors_sign_on_a_labelled_issue_and_none_are_lost():
    comments = [_comment(270455167, "velixio", cid=1), _comment(2002, "carol", cid=2),
                _comment(3003, "dave", body="> " + cla.SIGN_PHRASE, cid=3),
                _comment(4004, "erin", edited=True, cid=4), _comment(5005, "bot", user_type="Bot", cid=5)]
    gh = _with_reactions(FakeGitHub(comments, [], store=cla.empty_store()))
    assert cla.sign_on_issue(gh, _issue_event(["cla"])) == 2
    stored = gh.files[cla.SIGNATURE_PATH]["signatures"]
    assert [s["id"] for s in stored] == [270455167, 2002] and stored[0]["issue"] == 42
    assert len(gh.reactions) == 2
    assert cla.sign_on_issue(gh, _issue_event(["cla"])) == 0  # idempotent


def test_unlabelled_issues_record_nothing():
    gh = FakeGitHub([_comment()], [], store=cla.empty_store())
    assert cla.sign_on_issue(gh, _issue_event([])) == 0
    assert gh.files[cla.SIGNATURE_PATH]["signatures"] == []


def test_superseding_pr_waits_for_the_original_authors():
    others = {12: {"login": "frank", "id": 6006, "type": "User"},
              13: {"login": "dependabot[bot]", "id": 49699333, "type": "Bot"}}
    commits = {12: [actor("frank", 6006), actor("gina", 7007), actor(name="hal", email="hal@example.com")],
               13: [actor("dependabot[bot]", 49699333, email="49699333+dependabot[bot]@users.noreply.github.com")]}
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store(),
                    pr={"body": "Supersedes #12 and #13"}, others=others, other_commits=commits)
    result = cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert result.unsigned == [cla.Person("alice", 1001), cla.Person("frank", 6006), cla.Person("gina", 7007)]
    assert result.unknown == ["hal <hal@example.com>"]


def test_superseded_pr_with_too_many_commits_fails_closed(monkeypatch):
    monkeypatch.setattr(cla, "MAX_COMMITS", 2)
    gh = FakeGitHub([], [actor("alice", 1001)], store={"version": "1.0", "signatures": [{"id": 1001}]},
                    pr={"body": "Supersedes #12"}, others={12: {"login": "alice", "id": 1001, "type": "User"}},
                    other_commits={12: [actor("alice", 1001)] * 2})
    result = cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert not result.passed and not result.unsigned
    assert len(result.unknown) == 1 and result.unknown[0].startswith("#12 has more than 2 commits")


def test_commit_with_more_authors_than_read_fails_closed():
    signed = {"version": "1.0", "signatures": [{"id": 1001}]}
    gh = FakeGitHub([], [{**actor("alice", 1001), "more": True}], store=signed)
    result = cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert not result.passed and result.unknown == [
        f"commit fffffff has more than {cla.MAX_AUTHORS} authors; a maintainer must review it by hand"]
    assert gh.statuses[-1]["state"] == "failure"
    assert f"authors(first: {cla.MAX_AUTHORS})" in cla.COMMITS_QUERY and "hasNextPage" in cla.COMMITS_QUERY


def _implicitly_concatenated_elements(source: str) -> list[int]:
    """Line numbers of list/tuple/set elements made of adjacent string literals."""
    import ast
    import io
    import tokenize

    starts = {"STRING", "FSTRING_START", "TSTRING_START"}
    found, lines = [], source.splitlines(keepends=True)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            for element in node.elts:
                if isinstance(element, (ast.Constant, ast.JoinedStr)) and isinstance(getattr(element, "value", ""), str):
                    segment = ast.get_source_segment(source, element) or ""
                    before = "".join(lines[: element.lineno - 1]) + lines[element.lineno - 1].encode()[: element.col_offset].decode()
                    if before.rstrip().endswith("("):
                        continue  # parenthesized, so the join is deliberate
                    tokens = tokenize.generate_tokens(io.StringIO(segment).readline)
                    if sum(tokenize.tok_name[t.type] in starts for t in tokens) > 1:
                        found.append(element.lineno)
    return found


def test_detector_flags_implicit_concatenation_in_lists():
    assert _implicitly_concatenated_elements('x = ["a" "b", "c"]\n') == [1]
    assert _implicitly_concatenated_elements('x = ["a", ("b" "c")]\ny = ("a" "b")\n') == []


@pytest.mark.parametrize("path", [_SCRIPT, _SCRIPT.parents[2] / "scripts" / "cla_audit.py",
                                  _SCRIPT.parents[2] / "scripts" / "check_commit_identities.py"])
def test_no_implicit_string_concatenation_in_lists(path):
    # Adjacent literals in a list read like a missing comma (CodeQL
    # py/implicit-string-concatenation-in-list): join them in parentheses.
    assert _implicitly_concatenated_elements(path.read_text(encoding="utf-8")) == []


def test_maintainer_override_label_passes_without_checking():
    gh = FakeGitHub([], [actor(email="you@example.com")], store=cla.empty_store(),
                    pr={"labels": [{"name": cla.OVERRIDE_LABEL}]})
    assert cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert gh.statuses[-1]["state"] == "success" and "maintainer" in gh.statuses[-1]["description"]


@pytest.mark.parametrize("failed_step", ["actors", "signatures", "comments", "superseded"])
def test_recheck_invalidates_old_approval_before_api_evaluation(monkeypatch, failed_step):
    gh = FakeGitHub([], [actor("alice", 1001)],
                    store={"version": "1.0", "signatures": [{"id": 1001}]},
                    pr={"body": "Supersedes #12"} if failed_step == "superseded" else None)
    gh.statuses.append({"state": "success", "context": "CLA"})
    original_request = gh.request

    def request(method, path, body=None):
        if (failed_step == "signatures" and "/contents/" in path
                or failed_step == "superseded" and path.endswith("/pulls/12")):
            return 503, {"message": "temporarily unavailable"}, {}
        return original_request(method, path, body)

    def fail(*args, **kwargs):
        raise RuntimeError("temporary API failure")

    monkeypatch.setattr(gh, "request", request)
    if failed_step == "actors":
        monkeypatch.setattr(gh, "graphql", fail)
    if failed_step == "comments":
        monkeypatch.setattr(gh, "paginate", fail)
    with pytest.raises(RuntimeError):
        cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    assert gh.statuses[-1]["state"] == "pending"


def test_event_head_is_invalidated_even_when_pr_fetch_fails(monkeypatch):
    gh = FakeGitHub([], [], store=cla.empty_store())
    gh.statuses.append({"state": "success", "context": "CLA"})

    def fail(path):
        raise RuntimeError("PR lookup failed")

    monkeypatch.setattr(gh, "get", fail)
    with pytest.raises(RuntimeError):
        cla.run(gh, "pull_request_target", {"pull_request": {"number": 7, "head": {"sha": "abc"}}})
    assert gh.statuses[-1]["state"] == "pending"


@pytest.mark.parametrize("rejected_state", ["pending", "success"])
def test_status_write_failures_are_not_reported_as_success(monkeypatch, rejected_state):
    gh = FakeGitHub([], [actor("alice", 1001)],
                    store={"version": "1.0", "signatures": [{"id": 1001}]})
    original = gh.request

    def request(method, path, body=None):
        if "/statuses/" in path and body["state"] == rejected_state:
            return 403, {"message": "not permitted"}, {}
        return original(method, path, body)

    monkeypatch.setattr(gh, "request", request)
    with pytest.raises(RuntimeError, match="status"):
        cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    if rejected_state == "success":
        assert gh.statuses[-1]["state"] == "pending"


@pytest.mark.parametrize('peer_metadata', [
    {'user': {'login': 'bob', 'id': 1002, 'type': 'User'}},
    {'body': 'Supersedes #12'},
    {'labels': [{'name': 'cla-override'}]},
])
def test_same_head_prs_cannot_overwrite_one_anothers_cla_result(peer_metadata):
    shared_statuses = []
    prs = [
        {'number': 7, 'state': 'open', 'head': {'sha': 'abc'}},
        {'number': 8, 'state': 'open', 'head': {'sha': 'abc'}, **peer_metadata},
    ]
    for pr in prs:
        gh = FakeGitHub([], [actor('alice', 1001)],
                        store={'signatures': [{'id': 1001}]}, pr=pr)
        gh.open_prs = prs
        gh.statuses = shared_statuses
        result = cla.run(gh, 'pull_request_target', {'pull_request': pr})
        assert not result.passed
        assert gh.statuses[-1]['state'] == 'failure'
        assert 'same head' in gh.posted[-1].lower()
    assert not any(status['state'] == 'success' for status in shared_statuses)


@pytest.mark.parametrize('failure', ['api', 'overflow', 'malformed'])
def test_duplicate_head_enumeration_fails_closed(monkeypatch, failure):
    gh = FakeGitHub([], [], store=cla.empty_store(), pr={'labels': [{'name': 'cla-override'}]})
    original = gh.paginate
    def paginate(path, limit=None):
        if path.endswith('/pulls?state=open'):
            if failure == 'api':
                raise RuntimeError('listing failed')
            if failure == 'malformed':
                return [{'number': 8}]
            return [dict(gh.get('/pulls/7'), number=i) for i in range(1000)]
        return original(path, limit)
    monkeypatch.setattr(gh, 'paginate', paginate)
    with pytest.raises(RuntimeError):
        cla.run(gh, 'pull_request_target', {'pull_request': {'number': 7, 'head': {'sha': 'abc'}}})
    assert gh.statuses[-1]['state'] == 'pending'


def test_duplicate_opened_during_evaluation_blocks_final_success(monkeypatch):
    gh = FakeGitHub([], [actor('alice', 1001)], store={'signatures': [{'id': 1001}]})
    original = gh.graphql
    def graphql(*args):
        gh.open_prs = [gh.get('/pulls/7'), dict(gh.get('/pulls/7'), number=8)]
        return original(*args)
    monkeypatch.setattr(gh, 'graphql', graphql)
    assert not cla.run(gh, 'pull_request_target', {'pull_request': {'number': 7}}).passed
    assert gh.statuses[-1]['state'] == 'failure'


def test_closing_duplicate_refreshes_the_remaining_pr(monkeypatch):
    gh = FakeGitHub([], [], store={'signatures': [{'id': 1001}]})
    closed = dict(gh.get('/pulls/7'), state='closed')
    remaining = dict(gh.get('/pulls/7'), number=8)
    gh.open_prs = [remaining]
    monkeypatch.setattr(gh, 'get', lambda path: closed if path.endswith('/7') else remaining)
    assert cla.run(gh, 'pull_request_target', {'pull_request': closed}).passed
    assert gh.statuses[-1]['state'] == 'success'


def test_metadata_change_during_cla_evaluation_stays_pending(monkeypatch):
    gh = FakeGitHub([], [actor('alice', 1001)], store={'signatures': [{'id': 1001}]})
    original = gh.graphql
    def changed(*args):
        gh.pr['body'] = 'Supersedes #12'
        return original(*args)
    monkeypatch.setattr(gh, 'graphql', changed)
    with pytest.raises(RuntimeError, match='metadata changed'):
        cla.run(gh, 'pull_request_target', {'pull_request': {'number': 7}})
    assert gh.statuses[-1]['state'] == 'pending'


# ── Near misses ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("comment,reason", [
    (_comment(edited=True), "edited after it was posted"),
    (_comment(body="I have read the VoiceStudio CLA and I hereby sign it"), "exact line"),
    (_comment(body="> " + cla.SIGN_PHRASE), "exact line"),
])
def test_near_misses_get_one_reply_saying_why(comment, reason):
    gh = _with_reactions(FakeGitHub([comment], [], store=cla.empty_store()))
    assert cla.sign_on_issue(gh, _issue_event(["cla"])) == 0
    assert len(gh.posted) == 1 and reason in gh.posted[0] and "@alice" in gh.posted[0]
    assert cla.SIGN_PHRASE in gh.posted[0]
    # The bot's reply is on the issue now, so the next scan does not repeat it.
    gh.comments.append({"id": 99, "user": {"id": 1, "login": "github-actions[bot]", "type": "Bot"},
                        "body": gh.posted[0]})
    cla.sign_on_issue(gh, _issue_event(["cla"]))
    assert len(gh.posted) == 1


@pytest.mark.parametrize("comment", [
    _comment(body="Thanks for the CLA, happy to sign once I read it."),
    _comment(body="Thanks everyone"),
    _comment(user_type="Bot", edited=True),
    _comment(),  # a valid signature
])
def test_no_reply_to_ordinary_comments_bots_or_valid_signatures(comment):
    gh = _with_reactions(FakeGitHub([comment], [], store=cla.empty_store()))
    cla.sign_on_issue(gh, _issue_event(["cla"]))
    assert gh.posted == []


@pytest.mark.parametrize("comment", [
    {**_comment(body="To sign, post: `" + cla.SIGN_PHRASE + "`"), "author_association": "COLLABORATOR"},
    {**_comment(body="Post this line: " + cla.SIGN_PHRASE), "author_association": "MEMBER"},
    _comment(user_id=4178343, login="debpalash", body="Please post exactly: " + cla.SIGN_PHRASE),
])
def test_maintainers_explaining_how_to_sign_get_no_reply(comment):
    gh = _with_reactions(FakeGitHub([comment], [], store=cla.empty_store()))
    cla.sign_on_issue(gh, _issue_event(["cla"]))
    assert gh.posted == []


def test_signed_people_get_no_reply_for_a_later_near_miss():
    gh = _with_reactions(FakeGitHub([_comment(edited=True)], [],
                                    store={**cla.empty_store(), "signatures": [{"id": 1001}]}))
    cla.sign_on_issue(gh, _issue_event(["cla"]))
    assert gh.posted == []


# ── The cla-signed label ────────────────────────────────────────────────

SIGNED = {"signatures": [{"id": 1001}]}
HAS_LABEL = {"labels": [{"name": "cla-signed"}]}
ADD = ("POST", "7/labels", {"labels": ["cla-signed"]})
REMOVE = ("DELETE", "7/labels/cla-signed", None)


def writes(gh):
    return [entry[:3] for entry in gh.label_writes]


def test_signed_pr_gets_the_label_after_its_status():
    gh = FakeGitHub([], [actor("alice", 1001)], store=SIGNED)
    assert cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert writes(gh) == [ADD]
    assert gh.label_writes[0][3] == len(gh.statuses) and gh.statuses[-1]["state"] == "success"


def test_signing_by_comment_earns_the_label_in_the_same_run():
    comments = [{"id": 5, "user": {"id": 1001, "login": "alice", "type": "User"},
                 "body": cla.SIGN_PHRASE, "created_at": "2026-10-02T00:00:00Z"}]
    gh = FakeGitHub(comments, [actor("alice", 1001)], store=cla.empty_store())
    assert cla.run(gh, "issue_comment", {"issue": {"number": 7}}).passed
    assert writes(gh) == [ADD]


def test_labelled_signed_pr_writes_nothing():
    gh = FakeGitHub([], [actor("alice", 1001)], store=SIGNED, pr=HAS_LABEL)
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert writes(gh) == []


def test_label_is_removed_when_a_new_contributor_has_not_signed():
    gh = FakeGitHub([], [actor("bob", 1002)], store=SIGNED, pr=HAS_LABEL)
    assert not cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert writes(gh) == [REMOVE]


def test_unsigned_pr_without_the_label_writes_nothing():
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store())
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert writes(gh) == []


def test_exempt_only_pr_is_not_labelled_as_signed():
    # Maintainer and bot pull requests pass without anyone having signed.
    maintainer = {"user": {"login": "debpalash", "id": 4178343, "type": "User"}}
    gh = FakeGitHub([], [actor("debpalash", 4178343), actor("dependabot[bot]", 49699333)],
                    store=cla.empty_store(), pr=maintainer)
    assert cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert writes(gh) == []


def test_exempt_opener_with_signed_contributor_is_labelled():
    maintainer = {"user": {"login": "debpalash", "id": 4178343, "type": "User"}}
    gh = FakeGitHub([], [actor("alice", 1001)], store=SIGNED, pr=maintainer)
    assert cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert writes(gh) == [ADD]


@pytest.mark.parametrize("labels,expected", [
    ([{"name": "cla-override"}], []),
    ([{"name": "cla-override"}, {"name": "cla-signed"}], [REMOVE]),
])
def test_override_is_a_review_not_a_signature(labels, expected):
    gh = FakeGitHub([], [actor("bob", 1002)], store=cla.empty_store(), pr={"labels": labels})
    assert cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert gh.statuses[-1]["description"] == "CLA reviewed by a maintainer"
    assert writes(gh) == expected


def test_duplicate_head_clears_the_label():
    prs = [{"number": 7, "state": "open", "head": {"sha": "abc"}, **HAS_LABEL},
           {"number": 8, "state": "open", "head": {"sha": "abc"}}]
    gh = FakeGitHub([], [actor("alice", 1001)], store=SIGNED, pr=prs[0])
    gh.open_prs = prs
    assert not cla.run(gh, "pull_request_target", {"pull_request": prs[0]}).passed
    assert writes(gh) == [REMOVE]


def test_merged_pr_keeps_its_label():
    merged = {"state": "closed", **HAS_LABEL}
    gh = FakeGitHub([], [actor("alice", 1001)], store=SIGNED, pr=merged)
    gh.open_prs = []
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7, "head": {"sha": "abc"}}})
    assert writes(gh) == []


@pytest.mark.parametrize("failure", [(403, {"message": "denied"}, {}), OSError("network")])
def test_label_failure_never_changes_the_gate(monkeypatch, capsys, failure):
    gh = FakeGitHub([], [actor("alice", 1001)], store=SIGNED)
    original = gh.request

    def request(method, path, body=None):
        if "/labels" in path:
            if isinstance(failure, Exception):
                raise failure
            return failure
        return original(method, path, body)

    monkeypatch.setattr(gh, "request", request)
    assert cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert gh.statuses[-1]["state"] == "success"
    assert "cla-signed" in capsys.readouterr().out


def test_label_changing_mid_run_does_not_invalidate_the_evaluation():
    # The label is an output of this check, not an input to it.
    pr = {"state": "open", "head": {"sha": "abc"}, "base": {"sha": "b"},
          "user": {"id": 1, "type": "User"}, "body": "", "labels": []}
    labelled = {**pr, **HAS_LABEL}
    assert cla._evaluation_snapshot(pr) == cla._evaluation_snapshot(labelled)
    overridden = {**pr, "labels": [{"name": "cla-override"}]}
    assert cla._evaluation_snapshot(pr) != cla._evaluation_snapshot(overridden)


# ── The passing comment ─────────────────────────────────────────────────

RECORDED = {"signatures": [{"id": 1001, "login": "alice", "comment_id": 55, "issue": 2586}]}
DOC_PERMALINK = f"https://github.com/debpalash/VoiceStudio/blob/d0c/{cla.DOCUMENT_PATH}"


def test_signed_pr_gets_a_comment_with_permalinks_and_no_ping():
    """The passing comment links the agreement and record without notifying the signer."""
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert len(gh.posted) == 1 and writes(gh) == [ADD]
    body = gh.posted[0]
    assert DOC_PERMALINK in body
    assert "https://github.com/debpalash/VoiceStudio/blob/rec1/signatures/v1.0/cla.json#L" in body
    assert "issuecomment" not in body and "/issues/2586" not in body
    assert "`alice`" in body and "@alice" not in body


def test_rerun_leaves_the_comment_unchanged():
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    gh.comments = [{"id": 1, "user": {"id": 9, "type": "Bot"}, "body": gh.posted[0]}]
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert len(gh.posted) == 1 and not gh.patched


def test_old_passing_comment_gains_the_permalinks():
    """A comment from before the links existed is updated, not duplicated."""
    old = {"id": 1, "user": {"id": 9, "type": "Bot"}, "body": f"{cla.COMMENT_MARKER}\nsigned"}
    gh = FakeGitHub([old], [actor("alice", 1001)], store=RECORDED)
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert not gh.posted and "/blob/rec1/" in gh.patched[0]


def test_exempt_only_pr_gets_no_comment():
    maintainer = {"user": {"login": "debpalash", "id": 4178343, "type": "User"}}
    gh = FakeGitHub([], [actor("debpalash", 4178343)], store=cla.empty_store(), pr=maintainer)
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert not gh.posted


@pytest.mark.parametrize("failure", [(500, None, {}), OSError("network")])
def test_document_lookup_failure_falls_back_to_the_branch_link(monkeypatch, failure):
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    original = gh.request

    def request(method, path, body=None):
        if "/commits?path=" in path:
            if isinstance(failure, Exception):
                raise failure
            return failure
        return original(method, path, body)

    monkeypatch.setattr(gh, "request", request)
    assert cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert f"/blob/main/{cla.DOCUMENT_PATH}" in gh.posted[0]


# ── The signature link ──────────────────────────────────────────────────


def test_record_lines_cover_exactly_one_signature():
    """The line range covers one entry and matches account IDs only."""
    store = {"signatures": [{"login": "bob", "id": 2, "comment_id": 1001}, {"login": "alice", "id": 1001}]}
    text = json.dumps(store, indent=2)
    lines = text.splitlines()
    start, end = cla.record_lines(text, 1001)
    assert lines[start - 1].strip() == "{" and lines[end - 1].strip() in ("}", "},")
    assert '"login": "alice"' in lines[start]
    assert cla.record_lines(text, 3) is None  # bob's comment_id is not an account ID


def test_link_uses_the_commit_that_first_recorded_the_signature():
    """Later commits naming the same login do not move the link."""
    # Newest first. A retried save can name someone an earlier run already stored.
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    gh.commits = [{"sha": "retry", "commit": {"message": "chore(cla): record signature for @alice, @bob (#9)"}},
                  {"sha": "first", "commit": {"message": "chore(cla): record signature for @alice (#2586)"}},
                  {"sha": "other", "commit": {"message": "chore(cla): record signature for @alice2 (#1)"}}]
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert "/blob/first/" in gh.posted[0]


@pytest.mark.parametrize("break_it", ["no-commit", "listing", "not-at-commit"])
def test_link_failure_never_changes_the_gate_or_falls_back_to_a_pr(monkeypatch, break_it):
    """A failed lookup drops the link, keeps the result and never links an old pull request."""
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    if break_it == "no-commit":
        gh.commits = []
    elif break_it == "listing":
        def paginate(path, limit=None):
            """Fail the signature commit listing and answer everything else."""
            if "/commits?sha=" in path:
                raise RuntimeError("listing failed")
            return gh.comments if "/comments" in path else [gh.get("/pulls/7")]
        monkeypatch.setattr(gh, "paginate", paginate)
    else:
        original = gh.request
        def request(method, path, body=None):
            """Return a signature file that lacks the signer at the recording commit."""
            if "?ref=rec1" in path:
                return 200, {"content": base64.b64encode(b"{}").decode()}, {}
            return original(method, path, body)
        monkeypatch.setattr(gh, "request", request)
    assert cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}}).passed
    assert gh.statuses[-1]["state"] == "success" and writes(gh) == [ADD]
    assert "signature on record" in gh.posted[0] and "/pull/" not in gh.posted[0]


def test_commit_list_is_read_once_across_a_backfill(monkeypatch):
    """Repeated checks in one process reuse the signature commit listing."""
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    reads, original = [], gh.paginate
    monkeypatch.setattr(gh, "paginate", lambda path, limit=None: (
        reads.append(path) if "/commits?sha=" in path else None, original(path, limit))[1])
    for _ in range(2):
        cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert len(reads) == 1


# ── The hold on an unsigned opener's pull request ───────────────────────

GUIDE = f"https://github.com/debpalash/VoiceStudio/blob/main/{cla.AGENT_GUIDE_PATH}"
PR_EVENT = {"pull_request": {"number": 7}}


def _bot_comment(body):
    return {"id": 1, "user": {"id": 9, "type": "Bot"}, "body": body}


def _held_comment(state):
    return _bot_comment(cla.with_gate(cla.render_comment(cla.Evaluation(unsigned=[OPENER]), "https://doc"), state, GUIDE))


def _run(id, path, conclusion="success", sha="abc", status="completed"):
    return {"id": id, "path": f".github/workflows/{path}", "head_sha": sha, "status": status, "conclusion": conclusion}


@pytest.mark.parametrize("held,is_draft,previous,newly,expected", [
    (True, False, None, False, ("drafted", ["draft"])),
    (True, True, None, False, ("waiting", [])),  # the author's own draft
    (True, True, "drafted", False, ("drafted", [])),
    (True, False, "drafted", False, ("drafted", ["draft"])),  # marked ready while unsigned, or a lost draft
    (True, False, "waiting", False, ("drafted", ["draft"])),
    (True, False, "lifted", False, ("drafted", ["draft"])),
    (False, True, "drafted", False, ("lifted", ["ready", "restart"])),
    (False, False, "drafted", False, ("lifted", ["restart"])),  # already ready: only CI is owed
    (False, True, "waiting", False, ("lifted", ["restart"])),  # stays the author's draft
    (False, True, "restarting", False, ("lifted", ["restart"])),  # a failed restart is retried
    (False, False, None, False, (None, [])),  # signed contributors: untouched
    (False, True, None, False, (None, [])),
    (False, False, None, True, (None, ["restart"])),  # signed in this very run
    (False, False, "lifted", False, ("lifted", [])),
])
def test_gate_decision(held, is_draft, previous, newly, expected):
    assert cla.gate_decision(held, is_draft, previous, newly) == expected


def test_unsigned_opener_is_drafted_with_one_comment_carrying_the_steps():
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store())
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert gh.mutations == [("draft", "PR_7")] and gh.statuses[-1]["state"] == "failure"
    assert len(gh.posted) == 1 and not gh.patched
    body = gh.posted[0]
    assert cla.gate_state({"body": body}) == "drafted"
    assert cla.SIGN_PHRASE in body and GUIDE in body and cla.agent_prompt(GUIDE) in body
    assert not gh.reruns


def test_held_comment_is_updated_in_place_never_duplicated():
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store())
    cla.run(gh, "pull_request_target", PR_EVENT)  # drafts and posts
    gh.comments = [_bot_comment(gh.posted[0])]
    for _ in range(2):  # later pushes and rechecks
        cla.run(gh, "pull_request_target", PR_EVENT)
    assert len(gh.posted) == 1 and not gh.patched and gh.mutations == [("draft", "PR_7")]


def test_author_draft_stays_a_draft_after_signing():
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store(), pr={"draft": True})
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert not gh.mutations and cla.gate_state({"body": gh.posted[0]}) == "waiting"
    assert "stays one until you mark it ready" in gh.posted[0]
    gh.comments = [_bot_comment(gh.posted[0]), _comment()]  # alice signs on the pull request
    gh.runs = [_run(11, "ci.yml")]
    cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    assert not gh.mutations and gh.reruns == [11]
    assert cla.gate_state({"body": gh.patched[-1]}) == "lifted"


def test_signing_later_marks_ready_and_restarts_only_the_skipped_ci():
    gh = FakeGitHub([_held_comment("drafted"), _comment()], [actor("alice", 1001)],
                    store=cla.empty_store(), pr={"draft": True})
    gh.runs = [_run(20, "ci.yml"), _run(21, "ci.yml"), _run(22, "mobile.yml", "action_required"),
               _run(23, "security.yml", "failure"), {**_run(24, "nix.yml"), "run_attempt": 2},
               _run(25, "commit-identity.yml"), _run(26, "install-smoke.yml", sha="old")]
    assert cla.run(gh, "issue_comment", {"issue": {"number": 7}}).passed
    assert gh.mutations == [("ready", "PR_7")] and gh.statuses[-1]["state"] == "success"
    assert gh.reruns == [21]  # the newest successful first attempt of a gated workflow at this head
    body = gh.patched[-1]
    assert cla.gate_state({"body": body}) == "lifted" and "Using an AI coding agent?" not in body
    assert body.count(cla.GATE_PREFIX) == 1


@pytest.mark.parametrize("attempt,first,reruns,state", [
    (2, "action_required", [31], "lifted"),  # approved before signing: its tests were skipped (#5027)
    (3, "action_required", [], "lifted"),  # approved, then restarted
    (2, "success", [], "lifted"),  # restarted
    (2, None, [], "restarting"),  # unknown: stays owed
])
def test_an_approved_first_run_is_not_mistaken_for_a_restart(attempt, first, reruns, state):
    gh = FakeGitHub([_held_comment("drafted"), _comment()], [actor("alice", 1001)],
                    store=cla.empty_store(), pr={"draft": True})
    gh.runs = [{**_run(31, "ci.yml"), "run_attempt": attempt}]
    gh.first_attempts = {31: first}
    cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    assert gh.reruns == reruns
    assert cla.gate_state({"body": gh.patched[-1]}) == state


def test_one_unreadable_run_does_not_strand_the_other_restarts(monkeypatch):
    gh = FakeGitHub([_held_comment("drafted"), _comment()], [actor("alice", 1001)],
                    store=cla.empty_store(), pr={"draft": True})
    gh.runs = [{**_run(41, "ci.yml"), "run_attempt": 2}, _run(42, "security.yml")]
    original = gh.request

    def request(method, path, body=None):
        if path.endswith("/runs/41/attempts/1"):
            raise TimeoutError("timed out")
        return original(method, path, body)

    monkeypatch.setattr(gh, "request", request)
    cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    assert gh.reruns == [42]
    assert cla.gate_state({"body": gh.patched[-1]}) == "restarting"  # 41 is still owed


def test_a_push_during_the_check_is_not_cancelled_by_the_old_runs_restart():
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store(), pr={"head": {"sha": "new"}})
    gh.runs = [_run(43, "ci.yml")]
    written = []
    old = {"number": 7, "node_id": "PR_7", "draft": False, "head": {"sha": "abc"}}
    state = cla.apply_gate(gh, old, False, "drafted", lambda state: written.append(state) or True)
    assert not gh.reruns and state == "restarting" and written == ["restarting"]


def _signed_and_restarting(monkeypatch, runs):
    gh = FakeGitHub([_held_comment("drafted"), _comment()], [actor("alice", 1001)],
                    store=cla.empty_store(), pr={"draft": True})
    gh.runs = runs
    original = gh.request

    def request(method, path, body=None):
        if path.endswith("/rerun") and gh.reject_rerun:
            return 403, {"message": "Resource not accessible by integration"}, {}
        return original(method, path, body)

    gh.reject_rerun = True
    monkeypatch.setattr(gh, "request", request)
    cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    return gh


@pytest.mark.parametrize("runs,reject", [
    ([_run(60, "ci.yml")], True),  # GitHub rejected the re-run
    ([_run(60, "ci.yml", status="in_progress")], False),  # the skipped run had not finished
])
def test_owed_ci_restart_is_kept_until_it_succeeds(monkeypatch, runs, reject):
    gh = _signed_and_restarting(monkeypatch, runs)
    gh.reject_rerun = reject
    assert gh.statuses[-1]["state"] == "success" and gh.mutations == [("ready", "PR_7")]
    assert cla.gate_state({"body": gh.patched[-1]}) == "restarting" and "`recheck`" in gh.patched[-1]
    # The next run (a `recheck`) retries: the comment still owes the restart.
    gh.comments, gh.pr["draft"], gh.patched = [_bot_comment(gh.patched[-1])], False, []
    gh.reject_rerun = False
    gh.runs = [_run(60, "ci.yml")]
    cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    assert gh.reruns == [60] and gh.mutations == [("ready", "PR_7")]
    assert cla.gate_state({"body": gh.patched[-1]}) == "lifted"


def test_ci_restart_error_still_writes_status_and_keeps_the_restart_owed(monkeypatch):
    def boom(gh, sha):
        raise OSError("network down")

    monkeypatch.setattr(cla, "rerun_skipped_ci", boom)
    gh = _signed_and_restarting(monkeypatch, [_run(60, "ci.yml")])
    assert gh.statuses[-1]["state"] == "success"
    assert cla.gate_state({"body": gh.patched[-1]}) == "restarting"


def test_failed_ready_keeps_the_hold_record_and_is_retried(monkeypatch):
    gh = FakeGitHub([_held_comment("drafted"), _comment()], [actor("alice", 1001)],
                    store=cla.empty_store(), pr={"draft": True})
    gh.runs = [_run(70, "ci.yml")]
    original = gh.graphql

    def graphql(query, variables):
        if "markPullRequestReadyForReview" in query:
            raise RuntimeError("Resource not accessible by integration")
        return original(query, variables)

    monkeypatch.setattr(gh, "graphql", graphql)
    cla.run(gh, "issue_comment", {"issue": {"number": 7}})
    assert gh.statuses[-1]["state"] == "success" and not gh.reruns
    assert all(cla.gate_state({"body": b}) == "drafted" for b in gh.patched)
    monkeypatch.setattr(gh, "graphql", original)
    gh.comments = [_bot_comment(gh.patched[-1]) if gh.patched else _held_comment("drafted")]
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert gh.mutations == [("ready", "PR_7")] and gh.reruns == [70]


def test_signing_in_the_first_run_restarts_ci_that_may_have_skipped():
    gh = FakeGitHub([_comment()], [actor("alice", 1001)], store=cla.empty_store())
    gh.runs = [_run(30, "ci.yml")]
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert not gh.mutations and gh.reruns == [30]
    assert cla.GATE_PREFIX not in gh.posted[0]


@pytest.mark.parametrize("pr", [
    {},  # alice has signed
    {"user": {"login": "debpalash", "id": 4178343, "type": "User"}},
])
def test_signed_and_owner_pull_requests_see_no_change(pr):
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED, pr=pr)
    gh.runs = [_run(40, "ci.yml")]
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert not gh.mutations and not gh.reruns
    assert all(cla.GATE_PREFIX not in body for body in gh.posted + gh.patched)


@pytest.mark.parametrize("user", [
    {"login": "dependabot[bot]", "id": 49699333, "type": "Bot"},
    {"login": "renovate[bot]", "id": 29139614, "type": "Bot"},  # not exempt: still fails the CLA
])
def test_bots_are_never_held(user):
    gh = FakeGitHub([], [actor("erin", 4004)], store=cla.empty_store(), pr={"user": user})
    assert not cla.run(gh, "pull_request_target", PR_EVENT).passed
    assert not gh.mutations and all(cla.GATE_PREFIX not in body for body in gh.posted)


def test_unsigned_co_author_does_not_hold_a_signed_opener():
    gh = FakeGitHub([], [actor("alice", 1001), actor("bob", 1002)], store=RECORDED)
    assert not cla.run(gh, "pull_request_target", PR_EVENT).passed
    assert not gh.mutations and cla.GATE_PREFIX not in gh.posted[0]


def test_override_lifts_the_hold():
    gh = FakeGitHub([_held_comment("drafted")], [], store=cla.empty_store(),
                    pr={"draft": True, "labels": [{"name": "cla-override"}]})
    gh.runs = [_run(50, "ci.yml")]
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert gh.mutations == [("ready", "PR_7")] and gh.reruns == [50]
    assert cla.gate_state({"body": gh.patched[-1]}) == "lifted"


def test_draft_failure_keeps_the_record_and_is_retried(monkeypatch, capsys):
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store())
    original = gh.graphql

    def graphql(query, variables):
        if query.startswith("mutation"):
            raise RuntimeError("Resource not accessible by integration")
        return original(query, variables)

    monkeypatch.setattr(gh, "graphql", graphql)
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert gh.statuses[-1]["state"] == "failure" and "could not convert to draft" in capsys.readouterr().out
    assert cla.gate_state({"body": gh.posted[0]}) == "drafted"
    monkeypatch.setattr(gh, "graphql", original)
    gh.comments = [_bot_comment(gh.posted[0])]
    cla.run(gh, "pull_request_target", PR_EVENT)  # still not a draft: drafting is retried
    assert gh.mutations == [("draft", "PR_7")]


def test_hold_is_recorded_before_drafting(monkeypatch):
    """A draft whose record failed to save would later look like the author's own."""
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store())
    original = gh.request
    monkeypatch.setattr(gh, "request", lambda method, path, body=None: (
        (502, None, {}) if method == "POST" and path.endswith("/comments") else original(method, path, body)))
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert not gh.mutations and gh.statuses[-1]["state"] == "failure"


def test_stale_run_never_writes_a_failure_or_hold_over_a_new_signature(monkeypatch):
    """Another run records the signature while this one is evaluating (a separate queue)."""
    gh = FakeGitHub([], [actor("alice", 1001)], store=cla.empty_store())
    gh.runs = [_run(80, "ci.yml")]
    original, calls = gh.paginate, []

    def paginate(path, limit=None):
        if path.endswith("/pulls?state=open"):
            calls.append(path)
            if len(calls) == 2:  # the final head check: the signing issue's run has saved alice
                gh.files[cla.SIGNATURE_PATH] = {"signatures": [{"id": 1001, "login": "alice"}]}
        return original(path, limit)

    monkeypatch.setattr(gh, "paginate", paginate)
    assert cla.run(gh, "pull_request_target", PR_EVENT).passed
    assert gh.statuses[-1]["state"] == "success" and not gh.mutations
    assert all(cla.GATE_PREFIX not in body for body in gh.posted + gh.patched)


def test_signing_on_the_signing_issue_rechecks_the_signers_open_pull_requests(monkeypatch):
    gh = _with_reactions(FakeGitHub([_comment()], [actor("alice", 1001)], store=cla.empty_store()))
    signers = set()
    assert cla.sign_on_issue(gh, _issue_event(["cla"]), signers) == 1 and signers == {1001}
    checked = []
    monkeypatch.setattr(cla, "run", lambda gh, name, event, url, released: checked.append(
        (event["pull_request"]["number"], released)))
    gh.open_prs = [gh.get("/pulls/7"), {**gh.get("/pulls/7"), "number": 8, "user": {"id": 2002, "type": "User"}},
                   {**gh.get("/pulls/7"), "number": 9, "labels": [{"name": "cla-signed"}]}]
    assert cla.recheck_open_prs_of(gh, signers, "https://github.com") == [7] and checked == [(7, {1001})]


def test_signing_on_the_issue_restarts_ci_skipped_before_any_hold_was_recorded():
    """No check runs when a pull request opens, so CI can skip for an unsigned
    opener with no hold marker. Signing on the signing issue stores the signature
    before the recheck, so the recheck must still restart that CI; otherwise the
    pull request passes CLA with its tests never run."""
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    gh.runs = [_run(30, "ci.yml")]
    cla.run(gh, "pull_request_target", PR_EVENT, released={1001})
    assert gh.reruns == [30]


def test_rerunning_the_signing_issue_still_releases_earlier_signers():
    """A recheck that failed after the signature was saved is finished by a re-run."""
    stored = {"signatures": [{"id": 1001, "login": "alice", "issue": 42}, {"id": 3003, "login": "c", "pull_request": 5}]}
    gh = _with_reactions(FakeGitHub([_comment()], [], store=stored))
    signers = set()
    assert cla.sign_on_issue(gh, _issue_event(["cla"]), signers) == 0 and signers == {1001}


def test_an_owner_run_checks_the_pull_request_as_it_is_now(tmp_path, monkeypatch):
    """A dispatch carries only the number; the check sees the live pull request."""
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"inputs": {"pr": "7"}, "repository": {"id": 1}}))
    for key, value in {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_EVENT_PATH": str(event),
                       "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "debpalash/VoiceStudio"}.items():
        monkeypatch.setenv(key, value)
    live = {"number": 7, "head": {"sha": "f" * 40}}
    monkeypatch.setattr(cla.GitHub, "get", lambda self, path: live if path.endswith("/pulls/7") else pytest.fail(path))
    seen = []
    monkeypatch.setattr(cla, "run", lambda gh, name, evt, url: seen.append((name, evt)) or cla.Evaluation())
    assert cla.main() == 0
    assert seen == [("pull_request_target", {"action": "synchronize", "pull_request": live, "repository": {"id": 1}})]



def test_an_edit_during_the_check_reopens_its_result(monkeypatch):
    """`Supersedes #N` added after the last read changes who must sign: never keep that success."""
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    original = gh.request

    def edited_after_publishing(method, path, body=None):
        result = original(method, path, body)
        if "/statuses/" in path and body.get("state") == "success":
            gh.pr["body"] = "Supersedes #5"
        return result

    monkeypatch.setattr(gh, "request", edited_after_publishing)
    cla.run(gh, "pull_request_target", PR_EVENT)
    assert [status["state"] for status in gh.statuses][-2:] == ["success", "pending"]



def test_an_override_removed_during_the_check_reopens_its_result(monkeypatch):
    gh = FakeGitHub([], [actor(email="you@example.com")], store=cla.empty_store(),
                    pr={"labels": [{"name": cla.OVERRIDE_LABEL}]})
    original = gh.request

    def unlabelled_after_publishing(method, path, body=None):
        result = original(method, path, body)
        if "/statuses/" in path and body.get("state") == "success":
            gh.pr["labels"] = []
        return result

    monkeypatch.setattr(gh, "request", unlabelled_after_publishing)
    cla.run(gh, "pull_request_target", {"pull_request": {"number": 7}})
    assert [status["state"] for status in gh.statuses][-2:] == ["success", "pending"]


def test_a_result_that_cannot_be_confirmed_is_reopened(monkeypatch):
    """If the final read fails, the success must not stay the newest result."""
    gh = FakeGitHub([], [actor("alice", 1001)], store=RECORDED)
    original_get, published = gh.get, []
    monkeypatch.setattr(gh, "request", (lambda request: lambda method, path, body=None: (
        published.append(body.get("state")) if "/statuses/" in path and body else None,
        request(method, path, body))[1])(gh.request))

    def get(path):
        if "success" in published:
            raise RuntimeError("502")
        return original_get(path)

    monkeypatch.setattr(gh, "get", get)
    with pytest.raises(RuntimeError, match="502"):
        cla.run(gh, "pull_request_target", PR_EVENT)
    assert [status["state"] for status in gh.statuses][-2:] == ["success", "pending"]
