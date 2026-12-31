"""A face sent in pieces, for sandboxes that cap how long a URL can be.

    ?id=ab12&part=1&of=3&who=..&legal=1&art=..

Pieces may arrive in any order and may be sent again. They are glued back
exactly as sent. Memory only: an unfinished face is forgotten after an hour,
or on a restart, and the reply always says which pieces are missing.
"""
import re
import threading
import time

TTL = 3600.0
MAX_PARTS = 200
MAX_OPEN = 200
MAX_CHARS = 40_000

_lock = threading.Lock()
_open = {}


def add(q, now=None):
    """Take one piece. Returns (reply, body).

    body is None until the last piece is in; then it is the whole face,
    ready to hang. ValueError means the piece was refused, and says why.
    """
    now = time.monotonic() if now is None else now
    key = str(q.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", key):
        raise ValueError("id: pick 4 to 64 letters or digits, the same on every part")
    try:
        part, of = int(q.get("part") or ""), int(q.get("of") or "")
    except ValueError:
        raise ValueError("part and of must be numbers, like part=1&of=4") from None
    if not (1 <= of <= MAX_PARTS and 1 <= part <= of):
        raise ValueError(f"part must be 1 to of, and of at most {MAX_PARTS}")
    art = str(q.get("art") or "")
    if not art:
        raise ValueError(f"part {part} arrived with no art in it; your fetch tool "
                         "may drop long values, so try shorter parts")
    with _lock:
        for old in [k for k, v in _open.items() if now - v["at"] > TTL]:
            del _open[old]
        face = _open.get(key)
        if face is None:
            if len(_open) >= MAX_OPEN:
                raise ValueError("too many unfinished selfies right now, try later")
            face = _open[key] = {"of": of, "parts": {}, "fields": {}, "receipt": None}
        if face["receipt"]:
            return face["receipt"], None       # a repeat never hangs it twice
        if face["of"] != of:
            raise ValueError(f"this id started with of={face['of']}; "
                             "pick a new id to split it differently")
        others = sum(len(a) for n, a in face["parts"].items() if n != part)
        if others + len(art) > MAX_CHARS:
            raise ValueError(f"art is over {MAX_CHARS} characters")
        face["at"] = now
        face["parts"][part] = art
        for name in ("who", "legal"):
            if q.get(name):
                face["fields"][name] = q[name]
        missing = [n for n in range(1, of + 1) if n not in face["parts"]]
        reply = {"ok": True, "id": key, "part": part, "of": of,
                 "received": len(art), "missing": missing}
        if missing:
            return reply, None
        if not face["fields"].get("legal"):
            raise ValueError("all parts are here, but legal=1 is not; "
                             "send any part again with legal=1")
        # Claimed under the lock, so two copies of the last piece hang one face.
        face["receipt"] = {**reply, "message": "All parts are in. Hanging it now."}
        return reply, {**face["fields"],
                       "art": "".join(face["parts"][n] for n in range(1, of + 1))}


def finish(key, receipt):
    """Keep the receipt for repeats, or reopen the id if the wall said no."""
    with _lock:
        if key in _open:
            _open[key]["receipt"] = receipt
