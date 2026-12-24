"""The page requests and the composer in the real browser, against an invented page. Nothing leaves this computer.

Run with PINTEREST_AUTOMATION_BROWSER_TESTS=1.
"""

import asyncio
from functools import partial
import os

from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import Error as PageError, Response
import pytest

from inbox_automation import InboxError
from inbox_automation.browser import browser_session

from direct_page import HTML, UNNAMED, Mailbox, raw_message, raw_thread
from pinterest_automation import inbox
from pinterest_automation.inbox import FETCH, Pinterest

pytestmark = pytest.mark.skipif(not os.environ.get("PINTEREST_AUTOMATION_BROWSER_TESTS"), reason="needs the browser")
BUSY, DRAFT, NO_FIELD, COVERED, OTHER_TEXT, SILENT = "22222", "33333", "44444", "66666", "77777", "88888"  # what the invented page does with these conversations
TEXT = "Привет, Ann\n\nsecond line \U0001f334"


async def test_read_and_send_in_the_real_browser(tmp_path, monkeypatch):
    mailbox = Mailbox({key: raw_thread(key, [raw_message(1, 1000, text="hello")]) for key in ("55555", BUSY, DRAFT, NO_FIELD, COVERED, OTHER_TEXT, SILENT)})

    async def stall(request):
        answer = web.StreamResponse(headers={"access-control-allow-origin": "https://www.pinterest.com", "access-control-allow-credentials": "true", "content-length": "10"})
        await answer.prepare(request)
        await answer.write(b"half")
        await asyncio.sleep(5)
        return answer

    app = web.Application()
    app.router.add_route("*", "/stall", stall)

    async def answer(route):
        request = route.request
        if request.url.endswith("/stall"):
            await route.continue_()  # to the invented server on this computer
        elif "/resource/UserHomefeedResource/" in request.url:
            await route.fulfill(json={"resource_response": {"status": "success", "data": []}})
        elif "/resource/" in request.url:
            status, body = mailbox.read(request.url) if request.method == "GET" else mailbox.write(request.url, request.post_data)
            await route.fulfill(status=status, json=body)
        else:
            await route.fulfill(content_type="text/html", body=HTML)

    (tmp_path / "profile").mkdir()
    async with TestServer(app) as server, browser_session(tmp_path / "profile") as context:
        await context.route("**/*", answer)
        client = await Pinterest(context, timeout=10).open()
        assert client.handle == "max" and "55555" in await client.shown()
        assert [m["text"] for m in await client.messages("55555")] == ["hello"]
        with pytest.raises(PageError):  # an answer that stops halfway does not hold the page
            await asyncio.wait_for(client.page.evaluate(FETCH, [str(server.make_url("/stall")), {}, 500]), 4)
        assert await client.send("55555", TEXT, None) is None and mailbox.sent == []
        boundary = []
        sent = await client.send("55555", " " + TEXT.replace("\n", "\r\n") + "\n", lambda: boundary.append(len(mailbox.sent)))
        assert sent == {"id": "90000.9999", "created_at": "1970-01-01T00:01:30.500Z"}
        assert boundary == [0] and [(m["conversation_id"], m["text"]) for m in mailbox.sent] == [("55555", TEXT)]
        # The page's own chores go out; what it says about messages does not.
        assert {(name, action) for name, action, _ in mailbox.wrote} == {("ActiveUserResource", "create"), ("ConversationMessagesResource", "create")}
        assert await client.send(BUSY, "typed twice", None) is None  # this page takes the focus away once
        client.timeout = 5
        for conversation, before_send, expected in ((DRAFT, None, "DRAFT_PRESENT"), (NO_FIELD, None, "CANNOT_REPLY"), ("99999", None, "CONVERSATION_NOT_FOUND"),
                                                    (COVERED, None, "UI_CHANGED"), (OTHER_TEXT, boundary.clear, "TEXT_MISMATCH"), (SILENT, boundary.clear, "NOT_SENT")):
            with pytest.raises(InboxError) as failure:
                await client.send(conversation, "x", before_send)
            assert (failure.value.code, failure.value.exit_code) == (expected, 3)
        assert boundary == [0] and len(mailbox.sent) == 1
        sent = await client.send("55555", UNNAMED, lambda: None)
        assert sent["id"].endswith(".9008") and sent["created_at"] and len(mailbox.sent) == 2
        # The conversation shows nothing new: the same words sent a moment ago are not this message.
        mailbox.lost, text = True, Response.text
        with monkeypatch.context() as patch:
            patch.setattr(inbox, "accepted_message", partial(inbox.accepted_message, within=0.1))
            with pytest.raises(InboxError) as failure:
                await client.send("55555", UNNAMED, lambda: None)
        assert (failure.value.code, failure.value.exit_code) == ("SUBMISSION_UNCERTAIN", 4) and len(mailbox.sent) == 3
        with monkeypatch.context() as patch:  # the answer to the send stops halfway
            patch.setattr(inbox, "ANSWER_WITHIN", 2)
            patch.setattr(Response, "text", lambda self: asyncio.sleep(60) if self.request.method == "POST" else text(self))
            with pytest.raises(InboxError) as failure:
                await asyncio.wait_for(client.send("55555", "x", lambda: None), 40)
        assert (failure.value.code, failure.value.exit_code) == ("SUBMISSION_UNCERTAIN", 4) and len(mailbox.sent) == 4
        mailbox.refusal = None
        write = mailbox.write

        def refuse(url, body):
            mailbox.refusal = (403, 6427) if "ConversationMessagesResource" in url else None
            return write(url, body)

        mailbox.write = refuse
        with pytest.raises(InboxError) as failure:
            await client.send("55555", "x", lambda: None)
        assert (failure.value.code, failure.value.exit_code) == ("SEND_REJECTED", 4)
        assert len(context.pages) == 1
