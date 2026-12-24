"""An invented Pinterest mailbox: its answers in the shape the real page receives, a fake page and a real HTML page that ask for them."""

from datetime import datetime, timezone
from email.utils import format_datetime
import json
import time
from urllib.parse import parse_qsl, urlparse

from pinterest_automation.inbox import API, FETCH, HISTORY, LIST, REQUESTS

HOME = "https://www.pinterest.com/"
UNNAMED = "accepted without a name"  # Pinterest takes this text and does not name the message
ME, ANN, BOB = "100", "200", "300"
USERS = {ME: ("max", "Max Owner"), ANN: ("ann_lee", "Ann Lee"), BOB: ("bob", "")}
HEADERS = {"accept": "application/json, text/javascript, */*, q=0.01", "x-requested-with": "XMLHttpRequest", "x-app-version": "abc", "cookie": "secret", "referer": HOME}


def user(member):
    handle, name = USERS[member]
    return {"id": member, "username": handle, "full_name": name, "first_name": name.split(" ")[0]}


def stamp(milliseconds):
    return format_datetime(datetime.fromtimestamp(milliseconds // 1000, timezone.utc))


def raw_message(number, at, by=ANN, text="hi", **extra):
    return {"id": str(9000 + number), "text": text, "sender": user(by), "created_at": stamp(at), "created_ms": at, "type": "conversationmessage", **extra}


def raw_thread(key, messages, unread=0, **extra):
    """The list names the newest message without its milliseconds."""
    newest = sorted(messages, key=lambda m: -m["created_ms"])
    last = {k: v for k, v in newest[0].items() if k != "created_ms"} if newest else None
    return {"id": key, "name": None, "unread": unread, "users": [user(ME), user(ANN)], "emails": [], "created_at": stamp(1000), "last_message": last, "messages": newest, **extra}


def success(data, bookmark=None):
    return 200, {"resource_response": {"status": "success", "code": 0, "http_status": 200, "data": data, **({"bookmark": bookmark} if bookmark else {})},
                 "client_context": {"user": {"email": "private words"}}}


def failure(status, code):
    return status, {"resource_response": {"status": "failure", "code": code, "http_status": status, "data": None,
                                          "error": {"status": "failure", "http_status": status, "code": code, "api_error_code": code, "message": "private words"}}}


class Mailbox:
    """Answers like Pinterest: 10 conversations a page, history in pages of the asked size, a bookmark for the next one."""

    def __init__(self, threads, requests=()):
        self.threads, self.requests, self.refusal = threads, list(requests), None
        self.asked, self.wrote, self.sent = [], [], []
        self.lost = False  # an unnamed message does not show up in the conversation

    def read(self, address: str) -> tuple[int, dict]:
        url = urlparse(address)
        name, options = url.path.split("/")[2], json.loads(dict(parse_qsl(url.query))["data"])["options"]
        self.asked.append((name, options))
        if self.refusal:
            return failure(*self.refusal)
        start = int(options.get("bookmarks", ["0"])[0])
        if name == LIST:
            found = [{k: v for k, v in t.items() if k != "messages"} for t in sorted(self.threads.values(), key=lambda t: -t["messages"][0]["created_ms"])]
            return success(found[start:start + 10], str(start + 10) if len(found) > start + 10 else "-end-")
        if name == API:
            assert options["url"] == REQUESTS
            return success([{"id": f"r{key}", "conversation": {"id": key}} for key in self.requests])
        assert name == HISTORY
        thread = self.threads.get(options["conversation_id"])
        if not thread:
            return failure(404, 240)
        size = options["page_size"]
        return success(thread["messages"][start:start + size], str(start + size) if len(thread["messages"]) > start + size else "-end-")

    def write(self, address: str, body: str) -> tuple[int, dict]:
        name, action = urlparse(address).path.split("/")[2:4]
        options = json.loads(dict(parse_qsl(body, keep_blank_values=True))["data"])["options"]
        self.wrote.append((name, action, options))
        if (name, action) == (HISTORY, "create"):
            self.sent.append(options)
            if options["text"] == UNNAMED:
                if not self.lost:
                    self.threads[options["conversation_id"]]["messages"].insert(0, raw_message(8, int(time.time() * 1000), ME, UNNAMED))
                return success({})
            return failure(*self.refusal) if self.refusal else success(raw_message(999, 90_500, ME, options["text"]))
        return success(None)


class Request:
    method, url = "GET", HOME + 'resource/UserHomefeedResource/get/?source_url=/&data={"options":{}}'

    async def all_headers(self):
        return HEADERS


class Page:
    def __init__(self, mailbox, url=HOME):
        self.mailbox, self.url, self.viewer, self.status, self.headers = mailbox, url, user(ME), 200, None

    async def route(self, *_):
        pass

    def on(self, _, listener):
        self.listener = listener

    async def goto(self, *_, **__):
        self.listener(Request())

    async def evaluate(self, script, argument=None):
        if script != FETCH:
            return self.viewer
        url, self.headers, _ = argument
        if self.status != 200:
            return [self.status, url, "<html>"]
        status, answer = self.mailbox.read(url)
        return [status, url, json.dumps(answer)]


class Context:
    def __init__(self, page):
        self.pages, self.signed_in = [page], True

    async def cookies(self):
        session = [{"name": "_pinterest_sess", "value": "x", "domain": ".pinterest.com"}]
        return session + [{"name": "_auth", "value": "1" if self.signed_in else "0", "domain": ".pinterest.com"}]


# The page asks for its feed, opens a conversation named in the address, tells Pinterest what the owner has seen, and sends what is in its field.
HTML = """<!doctype html><title>Pinterest</title><meta charset="utf-8">
<script id="__PWS_DATA__" type="application/json">__DATA__</script>
<div id="chat"></div>
<script>
const headers = {'x-requested-with': 'XMLHttpRequest', 'x-app-version': 'abc', accept: 'application/json'};
const read = (name, options) => fetch('/resource/' + name + '/get/?' + new URLSearchParams({source_url: '/', data: JSON.stringify({options, context: {}})}), {headers});
const change = (name, action, options) => fetch('/resource/' + name + '/' + action + '/', {method: 'POST', headers,
  body: new URLSearchParams({source_url: '/', data: JSON.stringify({options, context: {}})})});
read('UserHomefeedResource', {});
const key = new URLSearchParams(location.search).get('conversation_id');
if (key) (async () => {
  await change('ApiResource', 'create', {url: '/v3/conversations/' + key + '/message/mark_seen/', data: {}});
  await change('ActiveUserResource', 'create', {});
  document.body.dataset.marked = 'yes';
  await read('ConversationMessagesResource', {conversation_id: key, page_size: 25});
  if (key === '44444') return;
  const chat = document.querySelector('#chat');
  chat.innerHTML = '<textarea id="messageDraft"></textarea><button data-test-id="send-message-to-conversation" aria-disabled="true">Send</button>';
  const field = chat.querySelector('textarea'), button = chat.querySelector('button');
  if (key === '33333') field.value = 'unsent';
  let lost = key !== '22222';
  field.addEventListener('input', () => { if (!lost && field.value.length === 3) { lost = true; field.blur(); } });
  if (key === '66666') chat.insertAdjacentHTML('beforeend', '<div style="position:fixed;inset:0;background:#fff">Cookies?</div>');
  field.addEventListener('input', () => field.value.trim() ? button.removeAttribute('aria-disabled') : button.setAttribute('aria-disabled', 'true'));
  const send = async () => {
    if (key === '88888') return;
    const text = key === '77777' ? 'another text' : field.value.trim();
    await change('ConversationMessagesResource', 'create', {conversation_id: key, text, pin: null, field_set_key: ['default_with_reactions']});
    field.value = '';
  };
  button.onclick = send;
  field.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
})();
</script>""".replace("__DATA__", json.dumps({"context": {"user": user(ME)}}))
