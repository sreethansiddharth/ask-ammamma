"""Ask Ammamma: an AI interviewer that gives you a reason to call your grandparents."""
import json
import logging
import os
import re
import secrets
import sqlite3
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

import sarvam_client as sarvam

ROOT = Path(__file__).parent
DATA = sarvam.DATA
ANSWERS = DATA / "answers"
PHOTOS = DATA / "photos"
NOTES = DATA / "notes"
for _folder in (ANSWERS, PHOTOS, NOTES):
    _folder.mkdir(parents=True, exist_ok=True)

ANSWERS_PER_STORY = 3
MAX_CLIPS = 8                       # 8 clips x 25 s = a little over 3 minutes
MAX_CLIP_BYTES = 5 * 1024 * 1024
MAX_PHOTO_BYTES = 3 * 1024 * 1024   # the page shrinks photos before sending them
PHOTO_QUESTION = "What do you remember about this photo?"
DAILY_INTERVIEWS = int(os.getenv("DAILY_INTERVIEWS", "40"))  # protects your credits
TEMPORARY = os.getenv("TEMPORARY_STORAGE", "") == "1"     # this host erases files when it restarts

TOPICS = [
    "the street or village where they grew up",
    "a dish from their childhood and who cooked it",
    "their school days and a friend from then",
    "the day they got married",
    "their first job or the work they did",
    "a festival they remember from when they were small",
    "the naughtiest thing their children ever did",
]

log = logging.getLogger("ammamma")
app = FastAPI(title="Ask Ammamma")


# ---------- database ----------

@contextmanager
def db():
    con = sqlite3.connect(DATA / "app.db", timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        with con:
            yield con
    finally:
        con.close()


with db() as _con:
    _con.executescript("""
    CREATE TABLE IF NOT EXISTS families (
        id INTEGER PRIMARY KEY, family_token TEXT UNIQUE, talk_token TEXT UNIQUE,
        elder_name TEXT, relation TEXT, child_name TEXT,
        lang TEXT,      -- the app asks in this language
        speaks TEXT);   -- she answers in this one
    CREATE TABLE IF NOT EXISTS interviews (
        id TEXT PRIMARY KEY, family_id INTEGER REFERENCES families(id),
        created TEXT DEFAULT CURRENT_TIMESTAMP, story TEXT, called INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS turns (
        id INTEGER PRIMARY KEY, interview_id TEXT REFERENCES interviews(id),
        question TEXT, question_en TEXT, answer TEXT, clips TEXT,
        private INTEGER DEFAULT 0);  -- 1: they asked not to talk about this
    CREATE TABLE IF NOT EXISTS wishes (       -- one waiting question per family
        family_id INTEGER PRIMARY KEY REFERENCES families(id), text TEXT);
    CREATE TABLE IF NOT EXISTS notes (        -- the family's own voice, played to her once
        family_id INTEGER PRIMARY KEY REFERENCES families(id), file TEXT, heard INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS starts (       -- counts towards the daily limit, even after a delete
        day TEXT PRIMARY KEY, n INTEGER);
    CREATE TABLE IF NOT EXISTS translations (
        interview_id TEXT REFERENCES interviews(id), lang TEXT, title TEXT, story TEXT,
        PRIMARY KEY (interview_id, lang));
    """)


with db() as _con:   # databases made before `speaks` existed
    if "phone" not in [c["name"] for c in _con.execute("PRAGMA table_info(families)")]:
        _con.execute("ALTER TABLE families ADD COLUMN phone TEXT DEFAULT ''")
    if "speaks" not in [c["name"] for c in _con.execute("PRAGMA table_info(families)")]:
        _con.execute("ALTER TABLE families ADD COLUMN speaks TEXT")
        _con.execute("UPDATE families SET speaks = lang")


with db() as _con:
    if "private" not in [c["name"] for c in _con.execute("PRAGMA table_info(turns)")]:
        _con.execute("ALTER TABLE turns ADD COLUMN private INTEGER DEFAULT 0")
    for _table in ("turns", "wishes"):      # an old photo the family wants to ask about
        if "photo" not in [c["name"] for c in _con.execute(f"PRAGMA table_info({_table})")]:
            _con.execute(f"ALTER TABLE {_table} ADD COLUMN photo TEXT")


def one(con, sql, *args):
    row = con.execute(sql, args).fetchone()
    return dict(row) if row else None


def many(con, sql, *args):
    return [dict(r) for r in con.execute(sql, args)]


def get_family(con, column, token):
    family = one(con, f"SELECT * FROM families WHERE {column} = ?", token)
    if not family:
        raise HTTPException(404, "This link does not work. Ask your family for a new one.")
    return family


def get_interview(con, token, interview_id):
    family = get_family(con, "talk_token", token)
    interview = one(con, "SELECT * FROM interviews WHERE id = ? AND family_id = ?",
                    interview_id, family["id"])
    if not interview:
        raise HTTPException(404, "Interview not found")
    turns = many(con, "SELECT * FROM turns WHERE interview_id = ? ORDER BY id", interview_id)
    return family, interview, turns


def ask_sarvam(fn, *args):
    """Turn any Sarvam failure into one clear, retryable error."""
    try:
        return fn(*args)
    except Exception as exc:
        log.exception("Sarvam call failed: %s", getattr(fn, "__name__", fn))
        raise HTTPException(502, "Sarvam did not answer. Please try again.") from exc


def say(text, lang):
    """A web address for the spoken text, or None: the words on screen still work without it."""
    try:
        name = sarvam.speak(text, lang)
    except Exception:
        log.exception("Text to speech failed")
        return None
    return f"/tts/{name}" if name else None


def goodbye(family, has_story):
    text = sarvam.THANKS[family["lang"]]
    if not has_story:
        text = text.split(". ")[0] + "."
    text = sarvam.with_native_names(text.format(child=family["child_name"]), family)
    return {"done": True, "story": has_story, "thanks": text, "audio": say(text, family["lang"])}


def question_payload(family, turn, number):
    question = sarvam.with_native_names(turn["question"], family)
    return {
        "done": False,
        "number": number,
        "total": ANSWERS_PER_STORY,
        "question": question,
        "question_en": turn["question_en"],
        "audio": say(question, family["lang"]),
        "photo": f"/api/talk/{family['talk_token']}/photo/{turn['photo']}" if turn.get("photo") else None,
    }


# ---------- the family side ----------

def clean_phone(raw: str) -> str:
    """'98765 43210' -> '+919876543210'. Numbers from other countries need their + code."""
    raw = raw.strip()
    if not raw:
        return ""
    digits = re.sub(r"\D", "", raw)
    if not re.fullmatch(r"[+\d][\d\s().-]*", raw):
        raise HTTPException(422, "That does not look like a phone number")
    if not raw.startswith("+"):
        if raw.startswith("00"):
            digits = digits[2:]
        else:
            digits = digits.lstrip("0")
            if len(digits) == 10:
                digits = "91" + digits
    if not 11 <= len(digits) <= 15 and not (raw.startswith("+") and 8 <= len(digits) <= 15):
        raise HTTPException(422, "Please include the country code, such as +91")
    return "+" + digits


class NewFamily(BaseModel):
    elder_name: str = Field(min_length=1, max_length=40)
    relation: str = Field(min_length=1, max_length=40)
    child_name: str = Field(min_length=1, max_length=40)
    speaks: str
    lang: str = ""      # the language the app asks in; their own if left out
    phone: str = Field(default="", max_length=30)


@app.get("/api/languages")
def languages():
    return {
        "full": {code: item["name"] for code, item in sarvam.LANGUAGES.items()},
        "listen_only": {code: {"name": name, "ask_in": ask_in, "early": code in sarvam.EARLY}
                        for code, (name, ask_in) in sarvam.LISTEN_ONLY.items()},
        "temporary": TEMPORARY,
    }


@app.post("/api/families")
def create_family(body: NewFamily):
    known = body.speaks in sarvam.LANGUAGES or body.speaks in sarvam.LISTEN_ONLY
    lang = body.lang or (sarvam.default_question_language(body.speaks) if known else "")
    if not known or lang not in sarvam.LANGUAGES:
        raise HTTPException(422, "Language not supported")
    phone = clean_phone(body.phone)
    family_token, talk_token = secrets.token_urlsafe(16), secrets.token_urlsafe(9)
    with db() as con:
        con.execute(
            "INSERT INTO families (family_token, talk_token, elder_name, relation, child_name, lang, speaks, phone)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (family_token, talk_token, body.elder_name.strip(), body.relation.strip(),
             body.child_name.strip(), lang, body.speaks, phone))
    return {"family_url": f"/family/{family_token}"}


def remove_recordings(con, interview_id: str):
    for t in many(con, "SELECT id, clips FROM turns WHERE interview_id = ? AND clips IS NOT NULL", interview_id):
        for name in json.loads(t["clips"]):
            (ANSWERS / name).unlink(missing_ok=True)
        con.execute("UPDATE turns SET clips = '[]' WHERE id = ?", (t["id"],))


def remove_photos(con, table: str, column: str, value):
    for row in many(con, f"SELECT photo FROM {table} WHERE {column} = ? AND photo IS NOT NULL", value):
        (PHOTOS / row["photo"]).unlink(missing_ok=True)
    con.execute(f"UPDATE {table} SET photo = NULL WHERE {column} = ?", (value,))


def remove_interview(con, interview: dict):
    """Her voice, her words, the photo, the story, its translations and the versions read aloud."""
    remove_recordings(con, interview["id"])
    remove_photos(con, "turns", "interview_id", interview["id"])
    versions = many(con, "SELECT lang, story FROM translations WHERE interview_id = ?", interview["id"])
    card = json.loads(interview["story"] or "null")
    if card:
        versions.append({"lang": "en-IN", "story": card["story"]})
    for v in versions:
        if v["lang"] in sarvam.LANGUAGES:
            sarvam.tts_path(v["story"], v["lang"]).unlink(missing_ok=True)
    for table in ("translations", "turns"):
        con.execute(f"DELETE FROM {table} WHERE interview_id = ?", (interview["id"],))
    con.execute("DELETE FROM interviews WHERE id = ?", (interview["id"],))


@app.delete("/api/family/{token}/stories/{interview_id}")
def delete_story(token: str, interview_id: str):
    with db() as con:
        family = get_family(con, "family_token", token)
        interview = one(con, "SELECT * FROM interviews WHERE id = ? AND family_id = ?",
                        interview_id, family["id"])
        if not interview:
            raise HTTPException(404, "Story not found")
        remove_interview(con, interview)
    return {"ok": True}


@app.delete("/api/family/{token}")
def delete_family(token: str):
    """Everything about this family, including unfinished interviews and the phone number."""
    with db() as con:
        family = get_family(con, "family_token", token)
        for interview in many(con, "SELECT * FROM interviews WHERE family_id = ?", family["id"]):
            remove_interview(con, interview)
        remove_photos(con, "wishes", "family_id", family["id"])
        remove_note(con, family)
        con.execute("DELETE FROM wishes WHERE family_id = ?", (family["id"],))
        con.execute("DELETE FROM families WHERE id = ?", (family["id"],))
    return {"ok": True}


class Wish(BaseModel):
    text: str = Field(max_length=200)


@app.post("/api/family/{token}/question")
def save_question(token: str, body: Wish):
    """What the family wants to know. An empty text takes the question back."""
    text = re.sub(r"\s+", " ", body.text).strip()
    if sarvam.UNSAFE.search(text):
        raise HTTPException(400, "For her safety, this app never asks about banks, PINs or passwords.")
    with db() as con:
        family = get_family(con, "family_token", token)
        if text:
            con.execute("INSERT INTO wishes (family_id, text) VALUES (?,?)"
                        " ON CONFLICT(family_id) DO UPDATE SET text = excluded.text", (family["id"], text))
        else:
            remove_photos(con, "wishes", "family_id", family["id"])
            con.execute("DELETE FROM wishes WHERE family_id = ?", (family["id"],))
    return {"wish": text}


@app.post("/api/family/{token}/photo")
def save_photo(token: str, photo: UploadFile = File(...)):
    """An old photo to show her with the next question."""
    data = photo.file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "That photo is too large")
    if not data.startswith(b"\xff\xd8\xff"):
        raise HTTPException(422, "Please send a JPEG photo")
    name = f"{secrets.token_hex(12)}.jpg"
    with db() as con:
        family = get_family(con, "family_token", token)
        (PHOTOS / name).write_bytes(data)
        remove_photos(con, "wishes", "family_id", family["id"])
        con.execute("INSERT INTO wishes (family_id, text, photo) VALUES (?,?,?)"
                    " ON CONFLICT(family_id) DO UPDATE SET photo = excluded.photo",
                    (family["id"], PHOTO_QUESTION, name))
    return {"ok": True}


def remove_note(con, family: dict):
    note = one(con, "SELECT file FROM notes WHERE family_id = ?", family["id"])
    if note:
        (NOTES / note["file"]).unlink(missing_ok=True)
        con.execute("DELETE FROM notes WHERE family_id = ?", (family["id"],))


@app.post("/api/family/{token}/note")
def save_note(token: str, note: UploadFile = File(...)):
    """A message in the family's own voice. She hears it before the next question."""
    audio = note.file.read(MAX_CLIP_BYTES + 1)
    if len(audio) > MAX_CLIP_BYTES:
        raise HTTPException(413, "That message is too long")
    ext = "webm" if audio.startswith(b"\x1a\x45\xdf\xa3") else "mp4" if audio[4:8] == b"ftyp" else ""
    if not ext:
        raise HTTPException(422, "That is not a recording")
    name = f"{secrets.token_hex(12)}.{ext}"
    with db() as con:
        family = get_family(con, "family_token", token)
        remove_note(con, family)
        (NOTES / name).write_bytes(audio)
        con.execute("INSERT INTO notes (family_id, file) VALUES (?,?)", (family["id"], name))
    return {"ok": True}


@app.delete("/api/family/{token}/note")
def delete_note(token: str):
    with db() as con:
        remove_note(con, get_family(con, "family_token", token))
    return {"ok": True}


def note_file(column: str, token: str, name: str):
    with db() as con:
        family = get_family(con, column, token)
        note = one(con, "SELECT file FROM notes WHERE family_id = ? AND file = ?", family["id"], name)
    if not note:
        raise HTTPException(404)
    return FileResponse(NOTES / name, media_type=f"audio/{name.split('.')[-1]}")


@app.get("/api/family/{token}/note/{name}")
def family_note(token: str, name: str):
    return note_file("family_token", token, name)


@app.get("/api/talk/{token}/note/{name}")
def talk_note(token: str, name: str):
    return note_file("talk_token", token, name)


@app.post("/api/talk/{token}/note/{name}/heard")
def note_heard(token: str, name: str):
    """Only this message: a newer one sent meanwhile is still waiting for her."""
    with db() as con:
        family = get_family(con, "talk_token", token)
        con.execute("UPDATE notes SET heard = 1 WHERE family_id = ? AND file = ?", (family["id"], name))
    return {"ok": True}


def photo_file(family: dict, name: str):
    with db() as con:
        mine = one(con, "SELECT 1 FROM wishes WHERE family_id = ? AND photo = ? UNION"
                        " SELECT 1 FROM turns JOIN interviews i ON i.id = interview_id"
                        " WHERE i.family_id = ? AND photo = ?", family["id"], name, family["id"], name)
    if not mine:
        raise HTTPException(404)
    return FileResponse(PHOTOS / name, media_type="image/jpeg")


@app.get("/api/family/{token}/photo/{name}")
def family_photo(token: str, name: str):
    with db() as con:
        family = get_family(con, "family_token", token)
    return photo_file(family, name)


@app.get("/api/talk/{token}/photo/{name}")
def talk_photo(token: str, name: str):
    with db() as con:
        family = get_family(con, "talk_token", token)
    return photo_file(family, name)


@app.get("/api/family/{token}/download")
def download(token: str):
    """Every story, translation, recording and photo in one zip file."""
    with db() as con:
        family = get_family(con, "family_token", token)
        interviews = many(con, "SELECT * FROM interviews WHERE family_id = ? AND story IS NOT NULL"
                               " AND story != 'null' ORDER BY created, rowid", family["id"])
        for item in interviews:
            item["turns"] = many(con, "SELECT * FROM turns WHERE interview_id = ? AND answer IS NOT NULL"
                                      " ORDER BY id", item["id"])
            item["translations"] = many(con, "SELECT * FROM translations WHERE interview_id = ?", item["id"])
    if not interviews:
        raise HTTPException(404, "There are no stories to download yet")
    handle, path = tempfile.mkstemp(suffix=".zip")
    os.close(handle)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as pack:
        for n, item in enumerate(interviews, 1):
            folder, card = f"story-{n:02}-{item['created'][:10]}", json.loads(item["story"])
            parts = [card["title"], card["story"], "In their own words"]
            parts += [f"{t['question_en']}\n{t['answer']}" for t in item["turns"]]
            for v in item["translations"]:
                name = sarvam.WORLD[v["lang"]][0] if v["lang"] in sarvam.WORLD else sarvam.language_name(v["lang"])
                parts += [f"--- {name} ---", v["title"], v["story"]]
            pack.writestr(f"{folder}/story.txt", "\ufeff" + "\n\n".join(parts) + "\n")
            for a, t in enumerate(item["turns"], 1):
                for c, clip_name in enumerate(json.loads(t["clips"]), 1):
                    if (ANSWERS / clip_name).exists():
                        pack.write(ANSWERS / clip_name, f"{folder}/answer-{a}-part-{c}{Path(clip_name).suffix}")
                if t["photo"] and (PHOTOS / t["photo"]).exists():
                    pack.write(PHOTOS / t["photo"], f"{folder}/photo.jpg")
    return FileResponse(path, media_type="application/zip", filename="family-stories.zip",
                        background=BackgroundTask(os.unlink, path))


def next_sunday() -> date:
    today = date.today()
    return today + timedelta(days=(6 - today.weekday()) or 7)


@app.get("/api/family/{token}/reminder.ics")
def reminder(token: str, request: Request):
    """A weekly calendar reminder for Apple Calendar and Outlook: Sundays at 6 pm, local time."""
    with db() as con:
        family = get_family(con, "family_token", token)

    def text(value: str) -> str:
        return re.sub(r"([\\;,])", r"\\\1", value).replace("\n", " ").replace("\r", " ")
    day = next_sunday().strftime("%Y%m%d")
    page = f"{request.url.scheme}://{request.headers['host']}/family/{token}"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Ask Ammamma//EN", "BEGIN:VEVENT",
        f"UID:{family['id']}-{family['talk_token']}@ask-ammamma",
        f"DTSTAMP:{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}",
        f"DTSTART:{day}T180000", f"DTEND:{day}T183000", "RRULE:FREQ=WEEKLY",
        f"SUMMARY:{text('Call ' + family['elder_name'])}",
        f"DESCRIPTION:{text('Something to ask: ' + page)}",
        "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Time to call", "TRIGGER:PT0M", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR", ""]
    return Response("\r\n".join(lines), media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="weekly-call.ics"'})


class Phone(BaseModel):
    phone: str = Field(max_length=30)


@app.post("/api/family/{token}/phone")
def save_phone(token: str, body: Phone):
    phone = clean_phone(body.phone)
    with db() as con:
        family = get_family(con, "family_token", token)
        con.execute("UPDATE families SET phone = ? WHERE id = ?", (phone, family["id"]))
    return {"phone": phone}


@app.get("/api/family/{token}")
def family_home(token: str):
    with db() as con:
        family = get_family(con, "family_token", token)
        wish = one(con, "SELECT text, photo FROM wishes WHERE family_id = ?", family["id"])
        note = one(con, "SELECT file, heard FROM notes WHERE family_id = ?", family["id"])
        interviews = many(
            con, "SELECT * FROM interviews WHERE family_id = ? AND story IS NOT NULL AND story != 'null'"
                 " ORDER BY created DESC, rowid DESC", family["id"])
        stories = []
        for item in interviews:
            turns = many(con, "SELECT * FROM turns WHERE interview_id = ? AND answer IS NOT NULL"
                              " ORDER BY id", item["id"])
            stories.append({
                "id": item["id"], "created": item["created"], "called": bool(item["called"]),
                **json.loads(item["story"]),
                "photo": next((f"/api/family/{token}/photo/{t['photo']}" for t in turns if t["photo"]), None),
                "answers": [{
                    "question_en": t["question_en"], "answer": t["answer"], "private": bool(t["private"]),
                    "clips": [f"/api/family/{token}/clip/{c}" for c in json.loads(t["clips"])],
                } for t in turns],
            })
    return {
        "elder_name": family["elder_name"], "child_name": family["child_name"],
        "language": sarvam.language_name(family["lang"]),
        "speaks": sarvam.language_name(family["speaks"]),
        "phone": family["phone"] or "", "wish": wish["text"] if wish else "",
        "wish_photo": f"/api/family/{token}/photo/{wish['photo']}" if wish and wish["photo"] else None,
        "note": {"audio": f"/api/family/{token}/note/{note['file']}", "heard": bool(note["heard"])} if note else None,
        "sunday": next_sunday().strftime("%Y%m%d"),
        "early": family["speaks"] in sarvam.EARLY,
        "talk_url": f"/talk/{family['talk_token']}", "stories": stories, "demo": sarvam.DEMO,
        "temporary": TEMPORARY,
        "read_in": {code: {"name": sarvam.language_name(code), "native": native}
                    for code, native in sarvam.READ_IN.items()},
        "world": {code: {"name": name, "native": native}
                  for code, (name, native, _) in sarvam.WORLD.items()},
    }


@app.post("/api/family/{token}/stories/{interview_id}/called")
def mark_called(token: str, interview_id: str):
    with db() as con:
        family = get_family(con, "family_token", token)
        con.execute("UPDATE interviews SET called = 1 WHERE id = ? AND family_id = ?",
                    (interview_id, family["id"]))
    return {"ok": True}


def story_in(token: str, interview_id: str, lang: str) -> dict:
    """The story in one language. Each translation is paid for once, then saved."""
    if lang not in sarvam.READ_IN and lang not in sarvam.WORLD:
        raise HTTPException(422, "Language not supported")
    with db() as con:
        family = get_family(con, "family_token", token)
        item = one(con, "SELECT story FROM interviews WHERE id = ? AND family_id = ?"
                        " AND story IS NOT NULL AND story != 'null'", interview_id, family["id"])
        saved = one(con, "SELECT title, story FROM translations WHERE interview_id = ?"
                         " AND lang = ?", interview_id, lang)
    if not item:
        raise HTTPException(404, "Story not found")
    if saved:
        return saved
    card = json.loads(item["story"])
    result = {k: ask_sarvam(sarvam.translate, card[k], lang, "en-IN",
                          sarvam.narrator(family)) for k in ("title", "story")}
    if lang != "en-IN" and not sarvam.DEMO:
        with db() as con:
            con.execute("INSERT OR REPLACE INTO translations VALUES (?,?,?,?)",
                        (interview_id, lang, result["title"], result["story"]))
    return result


@app.post("/api/family/{token}/stories/{interview_id}/read/{lang}")
def read_story(token: str, interview_id: str, lang: str):
    return story_in(token, interview_id, lang) | {"can_listen": lang in sarvam.LANGUAGES}


@app.post("/api/family/{token}/stories/{interview_id}/listen/{lang}")
def listen_to_story(token: str, interview_id: str, lang: str):
    if lang not in sarvam.LANGUAGES:
        raise HTTPException(422, "There is no voice for this language yet")
    text = story_in(token, interview_id, lang)["story"]
    if len(text) > 2500:
        raise HTTPException(413, "This story is too long to read aloud")
    audio = ask_sarvam(sarvam.speak, text, lang)
    return {"audio": f"/tts/{audio}" if audio else None}


@app.get("/api/family/{token}/clip/{name}")
def clip(token: str, name: str):
    """Recordings are private: only the family link can play them."""
    with db() as con:
        family = get_family(con, "family_token", token)
        rows = many(con, "SELECT clips FROM turns JOIN interviews i ON i.id = interview_id"
                         " WHERE i.family_id = ? AND clips IS NOT NULL", family["id"])
    if not any(name in json.loads(r["clips"]) for r in rows):
        raise HTTPException(404)
    return FileResponse(ANSWERS / name)


# ---------- the grandparent side ----------

@app.get("/api/talk/{token}")
def talk_info(token: str):
    with db() as con:
        family = get_family(con, "talk_token", token)
        note = one(con, "SELECT file FROM notes WHERE family_id = ? AND NOT heard", family["id"])
    return {k: family[k] for k in ("elder_name", "child_name", "lang")} | {
        "demo": sarvam.DEMO, "note": f"/api/talk/{token}/note/{note['file']}" if note else None}


@app.get("/api/talk/{token}/acks")
def acks(token: str):
    """Short "mm, okay" clips, ready to play the moment she stops talking. Made once per language."""
    with db() as con:
        family = get_family(con, "talk_token", token)
    return [a for a in (say(text, family["lang"]) for text in sarvam.ACKS[family["lang"]]) if a]


@app.post("/api/talk/{token}/start")
def start(token: str):
    with db() as con:
        family = get_family(con, "talk_token", token)
        today = (one(con, "SELECT n FROM starts WHERE day = date('now')") or {"n": 0})["n"]
        wish = one(con, "SELECT text, photo FROM wishes WHERE family_id = ?", family["id"])
        done = one(con, "SELECT COUNT(*) n FROM interviews WHERE family_id = ?"
                        " AND story IS NOT NULL AND story != 'null'", family["id"])["n"]
    if today >= DAILY_INTERVIEWS:
        raise HTTPException(429, "That is all for today. Please come back tomorrow.")
    if wish:
        question = ask_sarvam(sarvam.family_question, family, wish["text"])
    else:
        question = ask_sarvam(sarvam.first_question, family, TOPICS[done % len(TOPICS)])
    interview_id = secrets.token_urlsafe(9)
    with db() as con:
        con.execute("INSERT INTO starts VALUES (date('now'), 1) ON CONFLICT(day) DO UPDATE SET n = n + 1")
        if wish:    # asked once; a newer question typed meanwhile stays
            con.execute("DELETE FROM wishes WHERE family_id = ? AND text = ? AND photo IS ?",
                        (family["id"], wish["text"], wish["photo"]))
        con.execute("INSERT INTO interviews (id, family_id) VALUES (?,?)",
                    (interview_id, family["id"]))
        # Two people may open the link at once: only a photo that still exists goes with the question.
        photo = wish["photo"] if wish and wish["photo"] and (PHOTOS / wish["photo"]).exists() else None
        question = question | {"photo": photo}
        con.execute("INSERT INTO turns (interview_id, question, question_en, photo) VALUES (?,?,?,?)",
                    (interview_id, question["question"], question["question_en"], photo))
    return {"interview_id": interview_id} | question_payload(family, question, 1)


@app.post("/api/talk/{token}/{interview_id}/answer")
def answer(token: str, interview_id: str, clips: list[UploadFile] = File(...)):
    """Save what they said. Deciding what to ask next is a separate step, so a
    failure there never loses a recording."""
    with db() as con:
        family, _, turns = get_interview(con, token, interview_id)
    if turns[-1]["answer"]:
        return {"heard": True}
    if len(clips) > MAX_CLIPS:
        raise HTTPException(413, "That answer is too long")

    names, recordings = [], []
    for item in clips:
        audio = item.file.read(MAX_CLIP_BYTES + 1)
        if len(audio) > MAX_CLIP_BYTES:
            raise HTTPException(413, "That recording is too large")
        if not audio:
            continue
        ext = "mp4" if "mp4" in (item.content_type or "") else "webm"
        name = f"{secrets.token_hex(12)}.{ext}"
        names.append(name)
        recordings.append((audio, name, item.content_type))

    # A long answer comes in several clips. Hear them all at once, not one after another.
    jobs = [sarvam._pool.submit(sarvam.transcribe, *r, family["speaks"]) for r in recordings]
    texts = [ask_sarvam(job.result) for job in jobs]
    for audio, name, _ in recordings:
        (ANSWERS / name).write_bytes(audio)

    text = re.sub(r"\s+", " ", " ".join(texts)).strip()
    if not text:
        for name in names:
            (ANSWERS / name).unlink(missing_ok=True)
        return {"heard": False, "audio": say(sarvam.UNHEARD[family["lang"]], family["lang"])}
    with db() as con:
        con.execute("UPDATE turns SET answer = ?, clips = ? WHERE id = ?",
                    (text, json.dumps(names), turns[-1]["id"]))
    return {"heard": True}


@app.post("/api/talk/{token}/{interview_id}/next")
def next_step(token: str, interview_id: str):
    """Next question, or the finished story. Safe to call again after an error."""
    with db() as con:
        family, interview, turns = get_interview(con, token, interview_id)
    if interview["story"]:
        return goodbye(family, interview["story"] != "null")
    if not turns[-1]["answer"]:
        return question_payload(family, turns[-1], len(turns))
    if len(turns) >= ANSWERS_PER_STORY:
        story = ask_sarvam(sarvam.write_story, family, turns)
        with db() as con:
            con.execute("UPDATE interviews SET story = ? WHERE id = ?",
                        (json.dumps(story, ensure_ascii=False), interview_id))
            if story is None:       # nothing to keep, so keep no recording either
                remove_recordings(con, interview_id)
                remove_photos(con, "turns", "interview_id", interview_id)
        return goodbye(family, story is not None)   # None: nothing to tell this time
    question = ask_sarvam(sarvam.follow_up, family, turns)
    with db() as con:
        if question.get("private"):
            con.execute("UPDATE turns SET private = 1 WHERE id = ?", (turns[-1]["id"],))
        con.execute("INSERT INTO turns (interview_id, question, question_en) VALUES (?,?,?)",
                    (interview_id, question["question"], question["question_en"]))
    return question_payload(family, question, len(turns) + 1)


# ---------- pages ----------

@app.get("/tts/{name}")
def tts_file(name: str):
    if not re.fullmatch(r"[0-9a-f]{32}\.mp3", name) or not (sarvam.TTS_DIR / name).exists():
        raise HTTPException(404)
    return FileResponse(sarvam.TTS_DIR / name, media_type="audio/mpeg")


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "home.html")


@app.get("/family/{token}")
def family_page(token: str):
    return FileResponse(ROOT / "static" / "family.html")


@app.get("/family/{token}/book")
def book_page(token: str):
    return FileResponse(ROOT / "static" / "book.html")


@app.get("/talk/{token}")
def talk_page(token: str):
    return FileResponse(ROOT / "static" / "talk.html")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
