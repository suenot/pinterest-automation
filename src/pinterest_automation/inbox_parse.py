"""Pinterest's message answers as plain dictionaries. No network and no browser here."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json

SHARED = ("pin", "board", "user", "user_did_it_data")  # what a message can carry beside its text
DELETED = 2  # deleted_by of a message that was taken back


def number(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def iso(milliseconds: int) -> str | None:
    if milliseconds <= 0:
        return None
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def dated(value) -> int:
    """Milliseconds of "Thu, 24 Dec 2026 03:00:00 +0000", of an ISO time or of a number of seconds."""
    if isinstance(value, (int, float)):
        return int(value * 1000)
    for read in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            found = read(value)
        except (TypeError, ValueError):
            continue
        return int((found if found.tzinfo else found.replace(tzinfo=timezone.utc)).timestamp() * 1000)
    return 0


def created(raw: dict) -> int:
    return number(raw.get("created_ms")) or dated(raw.get("created_at"))


def message_id(raw: dict) -> str:
    """In whole seconds: the list and the history must name a message the same way, and created_ms may be in one of them only."""
    return f"{(dated(raw.get('created_at')) or created(raw)) // 1000 * 1000}.{raw.get('id') or ''}"


def person(user: dict) -> dict:
    handle = user.get("username") or ""
    name = user.get("full_name") or " ".join(filter(None, (user.get("first_name"), user.get("last_name"))))
    return {"id": str(user.get("id") or ""), "handle": handle, "name": name or handle or "Pinterest"}


def invited(value) -> dict:
    """Someone invited by email, who has no Pinterest account yet."""
    address = value.get("email") if isinstance(value, dict) else value
    return {"id": "", "handle": "", "name": str(address or "Pinterest")}


def title_of(value) -> str | None:
    if not isinstance(value, dict):
        return None
    return next((value[k] for k in ("title", "grid_title", "name", "full_name", "username") if isinstance(value.get(k), str) and value[k].strip()), None)


def attachments(raw: dict) -> list[dict]:
    found = [{"kind": "shared", "name": title_of(raw[key])} for key in SHARED if raw.get(key)]
    several = raw.get("multi_pin_share") or {}
    pins = several.get("pins") or several.get("pin_ids") or []
    return found + [{"kind": "shared", "name": title_of(pin)} for pin in pins]


def message(raw: dict, me: str, people: dict) -> dict:
    sender = raw.get("sender") or {}
    who = person(sender)
    if not (sender.get("full_name") or sender.get("username")):
        who = people.get(who["id"]) or who
    deleted = number(raw.get("deleted_by")) == DELETED
    text, attached = ("", []) if deleted else (raw.get("text") or "", attachments(raw))
    if not (text or attached or deleted):
        attached = [{"kind": "other", "name": None}]  # a kind of message this package does not know
    return {"id": message_id(raw), "sender": who, "outgoing": bool(me) and who["id"] == me, "text": text, "subject": None,
            "created_at": iso(created(raw)), "edited": False, "deleted": deleted, "attachments": attached}


def messages(raws: list, me: str, people: dict) -> list[dict]:
    """Newest first. Milliseconds order what whole seconds in the ids cannot."""
    known = [raw for raw in raws or [] if isinstance(raw, dict) and raw.get("id")]
    return [message(raw, me, people) for raw in sorted(known, key=lambda raw: (created(raw), number(raw["id"])), reverse=True)]


def people(raw: dict) -> dict:
    """Everyone in the conversation by id, the signed-in account included."""
    return {p["id"]: p for p in map(person, filter(None, raw.get("users") or []))}


def conversation(raw: dict, me: str, requests: set) -> dict:
    everyone, key = people(raw), str(raw.get("id") or "")
    others = [p for p in everyone.values() if p["id"] != me] + [invited(e) for e in raw.get("emails") or []]
    last = raw.get("last_message") or None
    asked = key in requests
    return {"id": key, "title": raw.get("name") or ", ".join(p["name"] for p in others) or "Pinterest", "group": len(others) > 1, "participants": others,
            "unread": number(raw.get("unread")), "can_reply": not asked, "folder": "requests" if asked else "inbox",
            "updated_at": iso((created(last) if last else 0) or dated(raw.get("created_at"))), "last_message": message(last, me, everyone) if last else None}


def requested(raws: list) -> set:
    """Ids of the conversations that wait for the owner to accept their sender."""
    found = [(raw or {}).get("conversation") for raw in raws or []]
    return {str(c.get("id") if isinstance(c, dict) else c) for c in found if c}


def digest(raws: list) -> str:
    """What a change of the list looks like: conversations, their newest messages, what is unread."""
    return json.dumps([[r.get("id"), (r.get("last_message") or {}).get("id"), number(r.get("unread"))] for r in raws if isinstance(r, dict)])
