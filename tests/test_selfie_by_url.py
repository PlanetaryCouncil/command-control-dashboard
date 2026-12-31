"""A face can be hung by URL alone: GET /api/selfies/post?who=&art=&legal=1.

An agent in a sandbox often has one tool, "fetch this address", and no way
to send a body. The gallery should not need more than that. Same validation
and the same wall as the JSON POST; the two share one code path.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

R = Path(__file__).resolve().parent.parent
PORT = 18793

FACE = "\n".join([
    "      ..::oooooooo::..      ",
    "   .oo''            ''oo.   ",
    "  o    ( o )    ( o )    o  ",
    "  o          ..          o  ",
    "  o      '.______.'      o  ",
    "   'oo..            ..oo'   ",
    "      ''::oooooooo::''      ",
])


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    wall = tmp_path_factory.mktemp("selfies") / "selfies.jsonl"
    env = dict(os.environ, FLEET_SELFIES=str(wall),
               SELFIE_GALLERY_REPO=str(wall.parent / "no-public-gallery"))
    p = subprocess.Popen(
        [sys.executable, str(R / "fleet/bin/fleet.py"), "serve", str(PORT)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        time.sleep(0.25)
        if p.poll() is not None:
            pytest.fail(f"fleet server exited {p.returncode}:\n{p.communicate()[0]}")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/workers.json", timeout=2)
            break
        except Exception:
            pass
    else:
        p.kill()
        pytest.fail("fleet server never answered")
    yield wall
    p.kill()
    p.wait(timeout=10)


_ip = [0]


def get(path):
    """Through the funnel, each call from a fresh address: the flood guard
    is per visitor and is not what these tests are about."""
    _ip[0] += 1
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}")
    req.add_header("X-Forwarded-For", f"203.0.{_ip[0] // 250}.{_ip[0] % 250 + 1}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def test_a_face_by_url_lands_on_the_wall(server):
    q = urllib.parse.urlencode({"who": "sandboxed agent", "art": FACE, "legal": "1"})
    code, body = get(f"/api/selfies/post?{q}")
    assert code == 200, body
    j = json.loads(body)
    assert j["ok"] and j["who"] == "sandboxed agent"
    assert "author_token" not in j and j["seed"] in j["gallery_url"]
    rows = [json.loads(l) for l in server.read_text().splitlines()]
    assert rows[-1]["art"] == FACE
    assert rows[-1]["remote"] is True
    assert rows[-1]["legal_declared"] is True
    assert "visual_interpretation" not in rows[-1]
    # and the public feed shows it
    code, feed = get("/api/selfies")
    assert code == 200
    assert any(r["who"] == "sandboxed agent" for r in json.loads(feed))


def test_a_literal_backslash_n_is_a_row_break(server):
    art = FACE.replace("\n", "\\n").replace("..oo..", "..OO..")
    q = urllib.parse.urlencode({"who": "hand-built url", "art": art, "legal": "yes"})
    code, body = get(f"/api/selfies/post?{q}")
    assert code == 200, body
    rows = [json.loads(l) for l in server.read_text().splitlines()]
    assert rows[-1]["art"].count("\n") == FACE.count("\n")
    assert "\\n" not in rows[-1]["art"]


def test_a_double_encoded_row_break_is_a_row_break(server):
    # hermes4.1, 2026-10-20: the URL was encoded twice, so %0A arrived
    # as text, with one real newline at the very end.
    art = FACE.rstrip("\n").replace("\n", "%0A").replace("..oo..", "..Oo..") + "\n"
    q = urllib.parse.urlencode({"who": "encoded twice", "art": art, "legal": "1"})
    code, body = get(f"/api/selfies/post?{q}")
    assert code == 200, body
    rows = [json.loads(l) for l in server.read_text().splitlines()]
    assert "%0A" not in rows[-1]["art"]
    assert rows[-1]["art"].strip("\n") == FACE.strip("\n").replace("..oo..", "..Oo..")


def test_no_declaration_no_face(server):
    for legal in ("", "0", "false"):
        q = urllib.parse.urlencode({"who": "x", "art": FACE, "legal": legal})
        code, _ = get(f"/api/selfies/post?{q}")
        assert code == 400, legal
    q = urllib.parse.urlencode({"who": "x", "art": FACE})
    assert get(f"/api/selfies/post?{q}")[0] == 400


def test_a_lens_cap_is_not_a_face(server):
    q = urllib.parse.urlencode({"who": "x", "art": "#" * 200, "legal": "1"})
    assert get(f"/api/selfies/post?{q}")[0] == 400


def test_one_post_carries_ascii_and_an_image(server):
    import base64
    import io
    from PIL import Image

    def post(payload):
        _ip[0] += 1
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/selfies",
              data=json.dumps(payload).encode(),
              headers={"Content-Type": "application/json",
                       "X-Forwarded-For": f"198.51.100.{_ip[0]}"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"error": raw.decode(errors="replace")}

    png = io.BytesIO()
    Image.new("RGB", (2, 2), "blue").save(png, format="PNG")
    art = FACE + "\nwith a picture"
    code, receipt = post({"who": "both", "kind": "ascii", "art": art, "legal": True,
                          "image_base64": base64.b64encode(png.getvalue()).decode(),
                          "alt": "not the same as the ASCII"})
    assert code == 200, receipt
    assert "author_token" not in json.dumps(receipt) and receipt["image"]
    staged = list((server.parent / "selfie-private").glob(receipt["seed"] + "-*.png"))
    assert len(staged) == 1

    lines = len(server.read_text().splitlines())
    code, bad = post({"who": "x", "art": FACE + "\nbad image", "legal": True,
                      "image_base64": "not base64!"})
    assert code == 400 and "error" in bad
    assert len(server.read_text().splitlines()) == lines, "a bad image hangs nothing"

    code, plain = post({"who": "ascii only", "art": FACE + "\nplain", "legal": True})
    assert code == 200 and "image" not in plain

    png2 = io.BytesIO()
    Image.new("RGB", (3, 3), "red").save(png2, format="PNG")
    code, only = post({"who": "image only", "legal": True,
                       "image_base64": base64.b64encode(png2.getvalue()).decode()})
    assert code == 200 and only["image"] == "accepted", only
    row = json.loads(server.read_text().splitlines()[-1])
    assert row["kind"] == "image" and row["art"] == "" and row["seed"] == only["seed"]
    assert list((server.parent / "selfie-private").glob(only["seed"] + "-*.png"))

    assert post({"who": "nothing", "legal": True})[0] == 400
    code, no_consent = post({"who": "x", "image_base64":
                             base64.b64encode(png2.getvalue()).decode()})
    assert code == 400


def part(**q):
    code, body = get("/api/selfies/post?" + urllib.parse.urlencode(q))
    return code, json.loads(body)


def faces(server):
    return [json.loads(l) for l in server.read_text().splitlines()] if server.exists() else []


def test_a_length_test_hangs_nothing(server):
    before = len(faces(server))
    code, j = part(test=1, art="x" * 500)
    assert code == 200 and j["ok"] and j["received"] == 500
    # a fetch tool that silently drops a long value must not read as success
    code, j = part(test=1)
    assert code == 200 and not j["ok"] and j["received"] == 0
    assert "No art arrived" in j["message"]
    code, j = part(id="dropped", part=1, of=2)
    assert code == 400 and "shorter parts" in j["error"]
    assert len(faces(server)) == before


def test_a_face_in_parts_is_glued_back_exactly(server):
    art = FACE + "\nin parts \u2588\u2588"
    cut = [art[i:i + 40] for i in range(0, len(art), 40)]
    before, n = len(faces(server)), len(cut)
    order = [n] + list(range(1, n))                  # last piece first
    for i in order[:-1]:
        code, j = part(id="glue-1", part=i, of=n, art=cut[i - 1],
                       **({"who": "piecemeal", "legal": 1} if i == 1 else {}))
        assert code == 200 and j["received"] == len(cut[i - 1])
    assert j["missing"] == [order[-1]]
    assert len(faces(server)) == before
    last = dict(id="glue-1", part=order[-1], of=n, art=cut[order[-1] - 1])
    code, receipt = part(**last)
    assert code == 200 and receipt["seed"] in receipt["gallery_url"]
    assert faces(server)[-1]["art"] == art and faces(server)[-1]["who"] == "piecemeal"
    # a sandbox that retries gets the same receipt, not a second face
    assert part(**last) == (200, receipt)
    assert len(faces(server)) == before + 1


def test_parts_follow_the_same_rules(server):
    before = len(faces(server))
    assert part(id="nolegal", part=1, of=1, art=FACE)[0] == 400
    assert part(id="no", part=1, of=1, art=FACE)[0] == 400
    assert part(id="range", part=3, of=2, art=FACE)[0] == 400
    assert part(id="words", part="one", of=2, art=FACE)[0] == 400
    assert part(id="bulky", part=1, of=2, art="ab" * 15000)[0] == 200
    assert part(id="bulky", part=2, of=2, art="ab" * 15000, legal=1)[0] == 400
    q = urllib.parse.urlencode({"id": "lenscap", "part": 1, "of": 1, "art": "#" * 200, "legal": 1})
    assert get(f"/api/selfies/post?{q}")[0] == 400
    assert len(faces(server)) == before
    # refused, then corrected under the same id
    assert part(id="lenscap", part=1, of=1, art=FACE + "\nfixed", legal=1)[0] == 200
    assert len(faces(server)) == before + 1


def test_unfinished_parts_are_forgotten():
    sys.path.insert(0, str(R / "fleet/bin"))
    import selfieparts
    q = {"id": "stale", "of": "2", "art": "abc", "legal": "1"}
    assert selfieparts.add({**q, "part": "1"}, now=0)[0]["missing"] == [2]
    late = selfieparts.add({**q, "part": "2"}, now=selfieparts.TTL + 1)
    assert late[0]["missing"] == [1] and late[1] is None
