"""Direct messages of one signed-in account, through Pinterest's own web page.

The page asks Pinterest for its data at addresses named after a resource. This client repeats those requests from inside the page,
with the headers the page itself adds. A message goes through the page's own composer in a tab of its own: the page builds the
request, and this client lets it out once, only when it holds exactly the asked conversation and text.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import json
import re
import time
from urllib.parse import parse_qsl, unquote, urlencode, urlparse

from inbox_automation import Client, InboxError, Network, before_time, page_size
from inbox_automation.browser import one
from inbox_automation.cli import main as run
from inbox_automation.client import PAGE, accepted_message, message_time

from . import human, inbox_parse as parse

HOME = "https://www.pinterest.com/"
HOST = re.compile(r"([a-z0-9-]+\.)*pinterest\.(com|[a-z]{2}|com?\.[a-z]{2})")
RESOURCES = re.compile(r"^https://[^/]*pinterest\.[a-z.]+/resource/")
RESOURCE = re.compile(r"^/resource/(\w+)/(\w+)/?$")
SIGNED_OUT = re.compile(r"^/(login|logout|signup|password|reset)(/|$)")
CHALLENGE = re.compile(r"^/(checkpoint|challenge|auth|verify|suspended)(/|$)")
CONVERSATION_ID = re.compile(r"[0-9A-Za-z_-]{5,80}")

LIST, HISTORY, API = "ConversationsResource", "ConversationMessagesResource", "ApiResource"
REQUESTS = "/v3/users/contact_requests/"
MESSAGE_ADDRESS = re.compile(r"/v3/(conversations|contact_requests|users/contact_requests)\b")
END = "-end-"
NOT_FOUND, NO_SESSION = 240, 2   # Pinterest's own error numbers
LOOK_EVERY = 30                  # seconds between two requests for the list; the page itself refreshes it every quarter of an hour
ANSWER_WITHIN = 20               # seconds for one whole answer
MAX_TEXT = 1000
TRIES = 2                        # typing one message; nothing is sent before the field holds exactly the text
KEPT = 50                        # conversations whose place in the history is remembered

FETCH = """async ([url, headers, limit]) => {
  const answer = await fetch(url, {headers, credentials: 'include', signal: AbortSignal.timeout(limit)});
  return [answer.status, answer.url, await answer.text()];
}"""
# null: the page has another form. An empty object: nobody is signed in.
VIEWER = """() => {
  try {
    const user = JSON.parse(document.getElementById('__PWS_DATA__').textContent).context.user || {};
    return user.id ? {id: String(user.id), username: user.username, full_name: user.full_name, first_name: user.first_name, last_name: user.last_name} : {};
  } catch { return null; }
}"""
EDITOR = "textarea#messageDraft"
SEND = 'button[data-test-id="send-message-to-conversation"]'
DONE = {"resource_response": {"status": "success", "code": 0, "data": None, "http_status": 200}}
STOPPED = {"resource_response": {"status": "failure", "code": 0, "data": None, "http_status": 400, "error": {"status": "failure", "http_status": 400}}}


@dataclass
class Letter:
    """The one message the page may send now."""
    conversation: str
    text: str
    before_send: Callable[[], None]
    gone: bool = False
    stopped: Exception | None = None


def blocked(url: str) -> InboxError | None:
    path = urlparse(url).path or "/"
    if CHALLENGE.search(path):
        return InboxError("CHALLENGE", "Pinterest asks for a verification; run login again and pass it in the window.")
    if SIGNED_OUT.search(path):
        return InboxError("SIGNED_OUT", "Pinterest ended this session; run login again.")
    return None


def conversation_id(value: str) -> str:
    if not isinstance(value, str) or not CONVERSATION_ID.fullmatch(value):
        raise InboxError("INVALID_CONVERSATION", "Take the conversation id from the conversations list.")
    return value


def written(request) -> str:
    try:
        return request.post_data or ""
    except ValueError:
        return ""  # a file upload is not text


def called(request) -> tuple[str, str, dict]:
    """The resource, the action and the options of one of the page's own requests; empty for any other request."""
    address = urlparse(request.url)
    found = RESOURCE.search(address.path)
    if not found:
        return "", "", {}
    try:
        body = address.query if request.method == "GET" else written(request)
        form = json.loads(body) if body.lstrip().startswith("{") else dict(parse_qsl(body, keep_blank_values=True))
        data = form.get("data") or form
        options = (json.loads(data) if isinstance(data, str) else data).get("options")
    except (AttributeError, TypeError, ValueError):
        options = None
    return found[1], found[2], options if isinstance(options, dict) else {}


def changes_messages(request) -> bool:
    """Read marks, a cleared badge, an accepted request, a new or deleted conversation: only the owner does these."""
    name, action, _ = called(request)
    if request.method == "GET" or action == "get":
        return False
    return name.startswith(("Conversation", "ContactRequest")) or bool(MESSAGE_ADDRESS.search(unquote(written(request))))


def answered(status: int, url: str, body: str, code: int = 3) -> tuple[object, str | None]:
    """The data of an answer and the bookmark of its next page. Pinterest's own words stay out of the errors: they can be private."""
    if status == 429:
        raise InboxError("RATE_LIMITED", "Pinterest asks to slow down; try again later.", code)
    if blocked(url):
        raise blocked(url)
    try:
        answer = json.loads(body).get("resource_response") or {}
    except (AttributeError, ValueError):
        answer = {}
    error = answer.get("error") or {}
    status, number = parse.number(answer.get("http_status")) or status, parse.number(error.get("api_error_code"))
    if status == 401 or number == NO_SESSION:
        raise InboxError("SIGNED_OUT", "Pinterest ended this session; run login again.")
    if status == 429:
        raise InboxError("RATE_LIMITED", "Pinterest asks to slow down; try again later.", code)
    if number == NOT_FOUND:
        raise InboxError("CONVERSATION_NOT_FOUND", "Pinterest knows no such conversation in this account.", 3)
    if not answer or status >= 400 or answer.get("status") != "success":
        raise InboxError("PINTEREST_ERROR", f"Pinterest answered with status {status}, code {number}.", code)
    following = answer.get("bookmark")
    return answer.get("data"), following if following and following != END else None


class Pinterest(Client):
    # Whether Pinterest marks a conversation as read when its messages are asked for is not known, so the safe answer is yes.
    reading_marks_read = True

    def __init__(self, context, timeout=45):
        self.context, self.timeout = context, timeout
        self.page, self.me, self.handle, self.name = None, None, "", ""
        self.origin, self.headers, self._seen, self._tasks = HOME.rstrip("/"), None, asyncio.Event(), set()
        self._digest, self._look_at = "", 0.0
        self._people, self._older, self._letter = {}, {}, None

    async def open(self):
        """Open Pinterest and learn who is signed in."""
        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        await self.page.route(RESOURCES, self._guard)
        self.page.on("request", self._watch)
        await self.page.goto(HOME, wait_until="domcontentloaded", timeout=self.timeout * 1000)
        self._stopped_at(self.page)
        address = urlparse(self.page.url)
        if address.scheme != "https" or not HOST.fullmatch(address.netloc):
            raise InboxError("PAGE_CHANGED", "Pinterest opened a page of another site.", 3)
        self.origin = f"https://{address.netloc}"  # Pinterest may move an account to the address of its country
        user = await self.page.evaluate(VIEWER)
        if user is None or not user.get("id") and await signed_in(self.context):
            raise InboxError("PAGE_CHANGED", "Pinterest did not say who is signed in.", 3)
        if not user.get("id"):
            raise InboxError("SIGNED_OUT", "Nobody is signed in to Pinterest; run login again.")
        who = parse.person(user)
        self.me, self.handle, self.name = who["id"], who["handle"], who["name"]
        await self._learned()
        await self._look()  # an account is open when its conversations answer
        return self

    @staticmethod
    def _stopped_at(page):
        error = blocked(page.url)
        if error:
            raise error

    async def _guard(self, route):
        """Everything the page writes about messages stays here, except the one message that was asked for."""
        request, letter = route.request, self._letter
        if not changes_messages(request):
            await route.fallback()  # not continue_, which would step over whatever else watches this browser's requests
            return
        name, action, options = called(request)
        if (name, action) != (HISTORY, "create"):
            await route.fulfill(status=200, json=DONE)
            return
        asked = letter and not letter.gone and (str(options.get("conversation_id")), options.get("text")) == (letter.conversation, letter.text)
        if asked and not any(options.get(key) for key in parse.SHARED):
            try:
                letter.before_send()
            except Exception as error:
                letter.stopped = error
            else:
                letter.gone = True
                await route.fallback()
                return
        elif letter and not letter.gone:
            letter.stopped = InboxError("TEXT_MISMATCH", "Pinterest's page was about to send something else, so it was stopped.", 3)
        await route.fulfill(status=400, json=STOPPED)

    def _watch(self, request):
        if request.method == "GET" and called(request)[1] == "get":
            task = asyncio.ensure_future(self._learn(request))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _learn(self, request):
        """Keep the headers the page adds to its own requests; the browser adds the cookies itself."""
        try:
            headers = await request.all_headers()
        except Exception:
            return  # the page moved on; it will ask again
        if headers.get("x-requested-with"):
            self.headers = {k: v for k, v in headers.items() if k == "accept" or k.startswith("x-")}
            self._seen.set()

    async def _learned(self):
        deadline = time.monotonic() + self.timeout
        while self.headers is None:
            self._stopped_at(self.page)
            if time.monotonic() > deadline:
                raise InboxError("PAGE_CHANGED", "Pinterest's page asked for nothing; its requests cannot be repeated.", 3)
            try:
                await asyncio.wait_for(self._seen.wait(), 0.5)
            except TimeoutError:
                pass

    async def _ask(self, name: str, options: dict, bookmark: str | None = None) -> tuple[object, str | None]:
        """One of the page's own reading requests."""
        options = options | ({"bookmarks": [bookmark]} if bookmark else {})
        data = json.dumps({"options": options, "context": {}}, separators=(",", ":"))
        address = f"{self.origin}/resource/{name}/get/?" + urlencode({"source_url": "/", "data": data, "_": int(time.time() * 1000)})
        return answered(*await self.page.evaluate(FETCH, [address, self.headers, ANSWER_WITHIN * 1000]))

    async def _list(self, bookmark=None) -> tuple[list, str | None]:
        found, following = await self._ask(LIST, {"field_set_key": "default"}, bookmark)
        return self._listed(found), following

    @staticmethod
    def _listed(found) -> list:
        if not isinstance(found, list):
            raise InboxError("PAGE_CHANGED", "Pinterest changed its message answers; update pinterest-automation.", 3)
        return found

    async def _look(self):
        found, _ = await self._list()
        self._digest, self._look_at = parse.digest(found), time.monotonic() + LOOK_EVERY

    async def shown(self) -> str:
        """The newest state of the list. The page refreshes its own too rarely, so this asks for it, twice a minute at most."""
        self._stopped_at(self.page)
        if time.monotonic() >= self._look_at:
            await self._look()
        return self._digest

    async def _requests(self) -> set:
        """Conversations of people the owner has not accepted yet."""
        fields = ["contactrequest.id", "contactrequest.conversation()", "conversation.id"]
        found, _ = await self._ask(API, {"url": REQUESTS, "data": {"fields": fields}})
        return parse.requested(self._listed(found))

    async def conversations(self, limit=PAGE) -> list[dict]:
        limit, found, bookmark = page_size(limit), {}, None
        requests = await self._requests()
        while True:
            raws, bookmark = await self._list(bookmark)
            size = len(found)
            for raw in raws:
                item = parse.conversation(raw, self.me, requests)
                if item["id"]:
                    self._people[item["id"]] = parse.people(raw)
                    found.setdefault(item["id"], item)
            if not bookmark or len(found) >= limit or len(found) == size:
                return sorted(found.values(), key=lambda c: c["updated_at"] or "", reverse=True)[:limit]

    async def _history(self, conversation: str, bookmark=None) -> tuple[list[dict], str | None]:
        options = {"conversation_id": conversation, "page_size": 25, "refresh": False, "hide_sys_msg": True,
                   "field_set_key": ["default_with_reactions_and_threads_and_deleted_by"]}
        found, following = await self._ask(HISTORY, options, bookmark)
        return parse.messages(self._listed(found), self.me, self._people.get(conversation, {})), following

    async def messages(self, conversation: str, limit=PAGE, before: str | None = None) -> list[dict]:
        """Newest first. Pinterest pages by its own bookmarks, so the place where the last page ended is remembered."""
        size, moment = page_size(limit), before_time(before)
        kept = self._older.pop(conversation_id(conversation), None)
        going_on = before is not None and kept is not None and kept[0] == before
        rest, bookmark = kept[1:] if going_on else await self._history(conversation)
        found, passed = [], going_on or before is None
        while True:
            for place, item in enumerate(rest):
                if not passed:
                    # The cursor itself, or the first message older than one that has been deleted since.
                    passed = item["id"] == before or message_time(item) < moment
                    if item["id"] == before or not passed:
                        continue
                found.append(item)
                if len(found) == size:
                    self._older[conversation] = (item["id"], rest[place + 1:], bookmark)
                    if len(self._older) > KEPT:
                        self._older.pop(next(iter(self._older)))
                    return found
            if not bookmark:
                return found
            last = bookmark
            rest, bookmark = await self._history(conversation, last)
            if not rest or bookmark == last:
                bookmark = None

    async def send(self, conversation: str, text: str, before_send) -> dict | None:
        """Enter the text and click Send once. Without before_send everything but the click is checked."""
        conversation_id(conversation)
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()  # the page does the same
        if len(text.encode("utf-16-le", "surrogatepass")) > 2 * MAX_TEXT:
            raise InboxError("INVALID_TEXT", f"Pinterest takes {MAX_TEXT} characters in a message and counts most emoji as two.")
        if conversation in await self._requests():
            raise InboxError("CANNOT_REPLY", "Accept this message request on Pinterest before answering it.", 3)
        # An open conversation keeps asking for its messages, so it gets a tab that is closed right after.
        page = await self.context.new_page()
        try:
            await page.route(RESOURCES, self._guard)
            editor = await self._composer(page, conversation)
            try:
                return await self._post(page, editor, conversation, text, before_send)
            finally:
                await self._clear(editor)
        finally:
            await page.close()

    async def _composer(self, page, conversation):
        """The message field of exactly this conversation."""
        def opened(response):
            name, action, options = called(response.request)
            return (name, action, str(options.get("conversation_id"))) == (HISTORY, "get", conversation)

        try:
            async with page.expect_response(opened, timeout=self.timeout * 1000) as history:
                await page.goto(f"{self.origin}/?" + urlencode({"tab": "inbox", "conversation_id": conversation}), wait_until="domcontentloaded",
                                timeout=self.timeout * 1000)
            response = await history.value
            body = await asyncio.wait_for(response.text(), ANSWER_WITHIN)
        except Exception:
            raise blocked(page.url) or InboxError("PAGE_CHANGED", "Pinterest did not open this conversation.", 3) from None
        answered(response.status, response.url, body)
        editor = page.locator(EDITOR)
        try:
            await editor.first.wait_for(state="visible", timeout=self.timeout * 1000)
        except Exception:
            raise blocked(page.url) or InboxError("CANNOT_REPLY", "This conversation has no message field.", 3) from None
        await one(editor, "the message field")
        if (await editor.input_value()).strip():
            raise InboxError("DRAFT_PRESENT", "This conversation holds an unsent draft; send or delete it on Pinterest first.", 3)
        return editor

    async def _post(self, page, editor, conversation, text, before_send):
        await self._uncovered(editor, "the message field")
        for _ in range(TRIES):
            await editor.click(timeout=self.timeout * 1000)  # Camoufox itself draws the way of the hand to it
            await human.settle(page)
            await human.type_message(page, text)
            await page.wait_for_timeout(500)
            if await editor.input_value() == text:
                break
            # A panel that is still being built can take the focus away from the field. Nothing was sent, so type it again.
            await self._clear(editor)
        else:
            raise InboxError("TEXT_MISMATCH", "The message field does not hold the requested text.", 3)
        button = await one(page.locator(SEND), "the Send button")
        if await button.get_attribute("aria-disabled") == "true":
            raise InboxError("CANNOT_REPLY", "Pinterest does not let this text be sent.", 3)
        await self._uncovered(button, "the Send button")
        if before_send is None:
            return None
        known = {item["id"] for item in await self.messages(conversation)}
        # before_send is called by _guard, when the message is about to leave.
        letter = self._letter = Letter(conversation, text, before_send)
        clicked = int(time.time() * 1000)
        try:
            async with page.expect_response(lambda r: called(r.request)[:2] == (HISTORY, "create"), timeout=self.timeout * 1000) as answer:
                await button.click()
            response = await answer.value
            body = await asyncio.wait_for(response.text(), ANSWER_WITHIN)
        except Exception:
            if letter.gone:
                raise InboxError("SUBMISSION_UNCERTAIN", "Pinterest did not confirm the send; look at the conversation before another request.", 4) from None
            raise InboxError("NOT_SENT", "Pinterest's page did not send the message.", 3) from None
        finally:
            self._letter = None
        if letter.stopped:
            raise letter.stopped
        try:
            sent, _ = answered(response.status, response.url, body, 4)
        except InboxError as error:
            if error.code == "RATE_LIMITED":
                raise
            raise InboxError("SEND_REJECTED", f"{error} Look at the conversation.", 4) from None
        sent = sent if isinstance(sent, dict) else {}
        if parse.created(sent) and sent.get("id"):
            return {"id": parse.message_id(sent), "created_at": parse.iso(parse.created(sent))}
        # Accepted, but in an unknown form: the conversation itself names the message.
        return await accepted_message(self, conversation, text, clicked, known)

    @staticmethod
    async def _uncovered(control, description):
        try:
            await control.click(trial=True, timeout=10_000)
        except Exception:
            raise InboxError("UI_CHANGED", f"Something covers {description}; run login again and close it in the window.", 3) from None

    @staticmethod
    async def _clear(editor):
        try:
            await editor.press("ControlOrMeta+A", timeout=2000)
            await editor.press("Backspace", timeout=2000)
        except Exception:
            pass


async def signed_in(context) -> bool:
    found = {c["name"]: c["value"] for c in await context.cookies() if "pinterest." in c["domain"]}
    return found.get("_auth") == "1" and bool(found.get("_pinterest_sess"))


NETWORK = Network(id="pinterest", title="Pinterest", login_url=HOME + "login/", signed_in=signed_in, client=Pinterest, port=8800, max_text=MAX_TEXT)
main = partial(run, NETWORK)
