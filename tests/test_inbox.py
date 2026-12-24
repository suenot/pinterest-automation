"""Direct messages against an invented mailbox: reading, refusals and the HTTP answers an inbox application relies on."""

import asyncio
from contextlib import asynccontextmanager
import json
from urllib.parse import urlencode

import pytest
from aiohttp.test_utils import TestClient, TestServer
from inbox_automation import InboxError, service as module
from inbox_automation.service import Service, application
from inbox_automation.state import State

from direct_page import ANN, BOB, HOME, ME, Context, Mailbox, Page, raw_message, raw_thread, user
from pinterest_automation import inbox, inbox_parse as parse
from pinterest_automation.inbox import NETWORK, Letter, Pinterest, blocked, called, changes_messages, main, signed_in

TOKEN = "t" * 32
MAX = {"id": ME, "handle": "max", "name": "Max Owner"}


def full():
    threads = {str(10000 + n): raw_thread(str(10000 + n), [raw_message(n, 1000 * n + 1000)]) for n in range(40)}
    # Three messages share each second, so only their milliseconds and numbers order them.
    threads["55555"] = raw_thread("55555", [raw_message(100 + n, 500_000 + 333 * n, ME if n % 2 else ANN, f"text {n}") for n in range(60)], unread=2)
    return threads


@pytest.fixture
def page():
    return Page(Mailbox(full()))


async def opened(page):
    return await Pinterest(Context(page), timeout=2).open()


async def code(call):
    with pytest.raises(InboxError) as failure:
        await call
    assert "private" not in failure.value.message
    return failure.value.code


async def test_identity_and_paging_through_conversations(page):
    client = await opened(page)
    assert (client.me, client.handle, client.name) == (ME, "max", "Max Owner")
    found = await client.conversations(41)
    assert len({c["id"] for c in found}) == 41
    assert (found[0]["id"], found[0]["title"], found[0]["unread"], found[0]["group"], found[0]["can_reply"]) == ("55555", "Ann Lee", 2, False, True)
    assert len(await client.conversations(5)) == 5
    # Cookies stay with the browser; only the headers Pinterest's page adds are repeated.
    assert page.headers == {"accept": "application/json, text/javascript, */*, q=0.01", "x-requested-with": "XMLHttpRequest", "x-app-version": "abc"}


async def test_nobody_is_signed_in_or_the_page_changed(page):
    context = Context(page)
    page.viewer = {}
    assert await code(Pinterest(context, timeout=1).open()) == "PAGE_CHANGED"  # the session is there, so do not send the owner to sign in
    context.signed_in = False
    assert await code(Pinterest(context, timeout=1).open()) == "SIGNED_OUT"
    page.viewer = None
    assert await code(Pinterest(context, timeout=1).open()) == "PAGE_CHANGED"
    assert await signed_in(Context(page)) and not await signed_in(context)


async def test_an_address_of_another_country_and_of_another_site(page):
    page.url = "https://ca.pinterest.com/"
    assert (await opened(page)).origin == "https://ca.pinterest.com"
    page.url = "https://pinterest.com.example.org/"
    assert await code(opened(page)) == "PAGE_CHANGED"


@pytest.mark.parametrize("size", [1, 7, 11, 25, 100])
async def test_messages_page_back_without_gaps_or_repeats(page, size):
    client = await opened(page)
    seen, before = [], None
    while batch := await client.messages("55555", size, before):
        assert len(batch) <= size
        seen, before = seen + batch, batch[-1]["id"]
    assert [m["text"] for m in seen] == [f"text {n}" for n in reversed(range(60))]
    assert seen[0]["outgoing"] and seen[0]["sender"] == MAX
    assert not seen[1]["outgoing"] and seen[1]["sender"] == {"id": ANN, "handle": "ann_lee", "name": "Ann Lee"}
    # Every page of the history is asked for once, plus once more for the end when the place was not kept.
    assert len([o for name, o in page.mailbox.asked if name == inbox.HISTORY]) <= 6


async def test_the_list_and_the_history_name_a_message_the_same_way(page):
    client = await opened(page)
    newest, listed = (await client.messages("55555", 1))[0], (await client.conversations(1))[0]["last_message"]
    assert newest["id"] == listed["id"] == "519000.9159" and newest["created_at"] == "1970-01-01T00:08:39.647Z"


async def test_older_messages_without_a_remembered_place(page):
    client = await opened(page)
    assert [m["text"] for m in await client.messages("55555", 2, "503000.9110")] == ["text 9", "text 8"]
    # The cursor's message was deleted since: go on with what is older.
    assert (await client.messages("55555", 1, "503000.1"))[0]["text"] == "text 9"
    assert await code(client.messages("55555", 2, "x")) == "INVALID_ARGUMENTS"


async def test_a_repeated_bookmark_ends_the_history(page):
    client, calls = await opened(page), []

    async def history(conversation, bookmark=None):
        calls.append(bookmark)
        return parse.messages([raw_message(len(calls), 1000)], ME, {}), "same"

    client._history = history
    assert len(await client.messages("55555", 50)) == 2 and calls == [None, "same"]


@pytest.mark.parametrize("status,expected", [(401, "SIGNED_OUT"), (429, "RATE_LIMITED"), (500, "PINTEREST_ERROR"), (200, "PINTEREST_ERROR")])
async def test_refusals_are_named(page, status, expected):
    client = await opened(page)
    page.evaluate = lambda script, argument=None: answer(status, argument)

    async def answer(status, argument):
        return [status, argument[0], "<html>private"]

    assert await code(client.conversations()) == expected


@pytest.mark.parametrize("refusal,expected", [((401, 2), "SIGNED_OUT"), ((429, 8), "RATE_LIMITED"), ((403, 6427), "PINTEREST_ERROR"), ((404, 240), "CONVERSATION_NOT_FOUND")])
async def test_refusals_inside_an_answer(page, refusal, expected):
    client = await opened(page)
    page.mailbox.refusal = refusal
    assert await code(client.messages("55555")) == expected


async def test_a_refused_list_keeps_the_account_from_opening(page):
    page.mailbox.refusal = (429, 8)
    assert await code(opened(page)) == "RATE_LIMITED"


@pytest.mark.parametrize("value", ["", "../inbox", "55555/", "1 or 2", "5&tab=1", None])
async def test_a_conversation_id_cannot_change_the_request(page, value):
    client = await opened(page)
    assert await code(client.messages(value)) == "INVALID_CONVERSATION"
    assert await code(client.send(value, "x", None)) == "INVALID_CONVERSATION"


async def test_an_unknown_conversation_and_a_changed_answer(page):
    client = await opened(page)
    assert await code(client.messages("77777")) == "CONVERSATION_NOT_FOUND"
    page.mailbox.read = lambda _: (200, {"resource_response": {"status": "success", "data": {"new": "form"}}})
    assert await code(client.conversations()) == "PAGE_CHANGED"


async def test_a_message_request_waits_for_the_owner(page):
    page.mailbox.requests = ["55555"]
    client = await opened(page)
    first = (await client.conversations(1))[0]
    assert (first["folder"], first["can_reply"]) == ("requests", False)
    assert await code(client.send("55555", "x", None)) == "CANNOT_REPLY"


async def test_text_is_measured_the_way_the_page_does(page):
    client = await opened(page)
    assert await code(client.send("55555", "\U0001f334" * 501, None)) == "INVALID_TEXT"


async def test_the_list_is_asked_for_twice_a_minute_at_most(page, monkeypatch):
    client = await opened(page)
    asked = len(page.mailbox.asked)
    before = await client.shown()
    assert await client.shown() == before and len(page.mailbox.asked) == asked
    monkeypatch.setattr(inbox, "LOOK_EVERY", 0)
    client._look_at = 0
    page.mailbox.threads["55555"]["unread"] = 0
    assert await client.shown() != before and len(page.mailbox.asked) == asked + 1
    page.url = HOME + "login/"
    assert await code(client.shown()) == "SIGNED_OUT"


def test_pages_that_need_the_owner():
    for path in ("login/", "login/?next=%2F", "logout/", "password/reset/"):
        assert blocked(HOME + path).code == "SIGNED_OUT"
    for path in ("checkpoint/", "challenge/1/", "auth/verify/"):
        assert blocked(HOME + path).code == "CHALLENGE"
    for path in ("", "?tab=inbox&conversation_id=55555", "loginideas/", "authors/"):
        assert blocked(HOME + path) is None


class Call:
    """A request of the page as the guard sees it."""

    def __init__(self, name, action, options, method="POST", as_json=False):
        self.method, self.url, body = method, f"{HOME}resource/{name}/{action}/", {"options": options, "context": {}}
        self.post_data = json.dumps({"source_url": "/", **body}) if as_json else urlencode({"source_url": "/", "data": json.dumps(body)})


class Route:
    def __init__(self, request):
        self.request, self.outcome = request, None

    async def fallback(self):
        self.outcome = "out"

    async def fulfill(self, status, json):
        self.outcome = status


@pytest.mark.parametrize("as_json", [False, True])
def test_what_the_page_may_not_change(as_json):
    for name, action, options in (("ApiResource", "create", {"url": "/v3/conversations/5/message/mark_seen/"}), ("ApiResource", "delete", {"url": "/v3/conversations/badge/"}),
                                  ("ApiResource", "update", {"url": "/v3/contact_requests/5/accept/"}), ("ConversationsResource", "create", {}),
                                  (inbox.HISTORY, "create", {"text": "x"})):
        assert changes_messages(Call(name, action, options, as_json=as_json))
        assert called(Call(name, action, options, as_json=as_json)) == (name, action, options)
    for name, action, options in (("ActiveUserResource", "create", {}), ("ApiResource", "create", {"url": "/v3/users/me/"}), (inbox.HISTORY, "get", {})):
        assert not changes_messages(Call(name, action, options, as_json=as_json))


async def test_only_the_asked_message_leaves_and_only_once(page):
    client, boundary = await opened(page), []

    async def attempt(text="hello", conversation="55555", **extra):
        route = Route(Call(inbox.HISTORY, "create", {"conversation_id": conversation, "text": text, "pin": None} | extra))
        await client._guard(route)
        return route.outcome

    assert await attempt() == 400  # nobody asked for a message
    for wrong in ({"text": "other"}, {"conversation": "10001"}, {"pin": "7"}):
        client._letter = Letter("55555", "hello", lambda: boundary.append(1))
        assert await attempt(**wrong) == 400 and client._letter.stopped.code == "TEXT_MISMATCH" and not boundary
    client._letter = Letter("55555", "hello", lambda: boundary.append(1))
    assert await attempt() == "out" and boundary == [1]
    assert await attempt() == 400 and boundary == [1] and client._letter.stopped is None

    def full_disk():
        raise OSError("disk is full")

    client._letter = Letter("55555", "hello", full_disk)
    assert await attempt() == 400 and isinstance(client._letter.stopped, OSError) and not client._letter.gone


@pytest.mark.parametrize("extra,expected", [
    ({"pin": {"id": "7", "title": "Palm"}, "text": ""}, [("shared", "Palm")]),
    ({"pin": {"id": "7", "title": "", "grid_title": "Beach"}}, [("shared", "Beach")]),
    ({"board": {"name": "Trips"}}, [("shared", "Trips")]),
    ({"user": {"full_name": "", "username": "bob"}}, [("shared", "bob")]),
    ({"multi_pin_share": {"pins": [{"title": "One"}, {}], "pin_ids": ["1", "2"]}}, [("shared", "One"), ("shared", None)]),
    ({"multi_pin_share": {"pin_ids": ["1", "2"]}}, [("shared", None), ("shared", None)]),
    ({"text": None}, [("other", None)]),
    ({}, []),
])
def test_what_a_message_carries(extra, expected):
    found = parse.message(raw_message(1, 1000, **extra), ME, {})
    assert [(a["kind"], a["name"]) for a in found["attachments"]] == expected


def test_a_deleted_message_shows_nothing():
    found = parse.message(raw_message(1, 1500, text="secret", pin={"title": "x"}, deleted_by=2), ME, {})
    assert (found["deleted"], found["text"], found["attachments"]) == (True, "", [])
    assert not parse.message(raw_message(1, 1500, deleted_by=0), ME, {})["deleted"]


def test_times_and_senders_in_every_form():
    assert parse.dated("Thu, 24 Dec 2026 03:00:00 +0000") == parse.dated("2026-12-24T03:00:00") == parse.dated("2026-12-24T03:00:00Z") == parse.dated(1798081200) == 1798081200000
    assert (parse.dated(None), parse.dated("soon"), parse.iso(0)) == (0, 0, None)
    without_date = {k: v for k, v in raw_message(1, 1999).items() if k != "created_at"}
    assert parse.message(without_date, ME, {})["id"] == "1000.9001"
    short = raw_message(1, 1000, sender={"id": ANN})
    assert parse.message(short, ME, {ANN: parse.person(user(ANN))})["sender"]["name"] == "Ann Lee"
    assert parse.message(raw_message(1, 1000, sender=None), ME, {})["sender"] == {"id": "", "handle": "", "name": "Pinterest"}


def test_groups_names_and_empty_conversations():
    group = parse.conversation(raw_thread("5", [raw_message(1, 1000)], users=[user(ME), user(ANN), user(BOB)]), ME, set())
    assert (group["group"], group["title"], [p["id"] for p in group["participants"]]) == (True, "Ann Lee, bob", [ANN, BOB])
    invited = parse.conversation(raw_thread("5", [], emails=["c@example.org", {"email": "d@example.org"}], name="Trip"), ME, set())
    assert (invited["group"], invited["title"], [p["name"] for p in invited["participants"]]) == (True, "Trip", ["Ann Lee", "c@example.org", "d@example.org"])
    assert (invited["last_message"], invited["updated_at"]) == (None, "1970-01-01T00:00:01.000Z")
    assert parse.requested([{"conversation": {"id": 5}}, {"conversation": "6"}, {"conversation": None}, None]) == {"5", "6"}


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "LOOK_EVERY", 0.01)
    monkeypatch.setattr(inbox, "LOOK_EVERY", 0)
    page = Page(Mailbox({"55555": raw_thread("55555", [raw_message(1, 1000)])}))

    @asynccontextmanager
    async def session(profile, headless=True):
        yield Context(page)

    service = Service(NETWORK, State(tmp_path / "state"), session)
    async with TestClient(TestServer(application(service, TOKEN)), headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        client.page = page
        yield client


async def ready(api):
    async with asyncio.timeout(5):
        while True:
            accounts = (await (await api.get("/accounts")).json())["accounts"]
            if accounts and accounts[0]["status"] not in {"signing_in", "starting"}:
                return accounts[0]
            await asyncio.sleep(0.01)


async def test_the_service_signs_in_reads_and_reports_new_messages(api):
    assert (await (await api.post("/accounts")).json())["account"] == "pinterest-1"
    assert await ready(api) == {"account": "pinterest-1", "name": "Max Owner", "handle": "max", "status": "ready", "error": None}
    path = "/accounts/pinterest-1/conversations"
    assert (await (await api.get(path)).json())["conversations"][0]["id"] == "55555"
    assert len((await (await api.get(path + "/55555/messages?limit=5")).json())["messages"]) == 1
    cursor = (await (await api.get("/events")).json())["cursor"]
    await asyncio.sleep(0.1)
    asked = len([name for name, _ in api.page.mailbox.asked if name == inbox.HISTORY])
    api.page.mailbox.threads["55555"] = raw_thread("55555", [raw_message(1, 1000), raw_message(2, 2000, text="one"), raw_message(3, 3000, text="two")])
    news = await (await api.get("/events", params={"after": cursor, "wait": 5})).json()
    assert [e["message"]["text"] for e in news["events"]] == ["two"]
    # Nothing in the background reads a conversation: that could mark it as read.
    assert len([name for name, _ in api.page.mailbox.asked if name == inbox.HISTORY]) == asked
    api.page.url = HOME + "login/"
    async with asyncio.timeout(5):
        while (await ready(api))["status"] == "ready":
            await asyncio.sleep(0.01)
    assert (await ready(api))["status"] == "signed_out"


def test_the_command_and_its_settings(capsys, tmp_path, monkeypatch):
    assert main(["--state-dir", str(tmp_path / "state"), "accounts"]) == 0
    assert json.loads(capsys.readouterr().out) == {"platform": "pinterest", "schema": 1, "status": "ok", "error": None, "accounts": []}
    assert main(["--version"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == NETWORK.version != "0"
    monkeypatch.setenv("PINTEREST_AUTOMATION_STATE_DIR", str(tmp_path))
    assert (NETWORK.state_root(), NETWORK.setting("TOKEN"), NETWORK.max_text) == (tmp_path, "PINTEREST_AUTOMATION_TOKEN", 1000)
