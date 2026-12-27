import os
import tempfile

os.environ["SARVAM_API_KEY"] = ""          # never spend credits in tests
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["DAILY_INTERVIEWS"] = "1000"

import pytest
from fastapi.testclient import TestClient

import app as application
import sarvam_client as sarvam

client = TestClient(application.app)
CLIP = [("clips", ("clip0", b"fake audio", "audio/webm;codecs=opus"))]


@pytest.fixture
def family():
    body = {"elder_name": "Ammamma", "relation": "grandmother", "child_name": "Ravi", "speaks": "te-IN"}
    url = client.post("/api/families", json=body).json()["family_url"]
    api = "/api" + url
    return api, "/api" + client.get(api).json()["talk_url"]


def finish_interview(talk):
    iid = client.post(f"{talk}/start").json()["interview_id"]
    for _ in range(3):
        assert client.post(f"{talk}/{iid}/answer", files=CLIP).json() == {"heard": True}
        step = client.post(f"{talk}/{iid}/next").json()
    assert step["done"] and step["story"]
    return iid


def test_three_answers_make_a_story(family):
    api, talk = family
    iid = finish_interview(talk)
    story = client.get(api).json()["stories"][0]
    assert len(story["answers"]) == 3 and story["nudge"] and not story["called"]
    assert client.get(story["answers"][0]["clips"][0]).content == b"fake audio"
    client.post(f"{api}/stories/{iid}/called")
    assert client.get(api).json()["stories"][0]["called"]


def test_another_family_cannot_hear_recordings(family):
    api, talk = family
    finish_interview(talk)
    clip = client.get(api).json()["stories"][0]["answers"][0]["clips"][0].split("/")[-1]
    body = {"elder_name": "A", "relation": "aunt", "child_name": "B", "speaks": "hi-IN"}
    other = "/api" + client.post("/api/families", json=body).json()["family_url"]
    assert client.get(f"{other}/clip/{clip}").status_code == 404


def test_silence_asks_again(family, monkeypatch):
    _, talk = family
    iid = client.post(f"{talk}/start").json()["interview_id"]
    monkeypatch.setattr(sarvam, "transcribe", lambda *a: "")
    assert client.post(f"{talk}/{iid}/answer", files=CLIP).json()["heard"] is False
    assert client.post(f"{talk}/{iid}/next").json()["number"] == 1


def test_failed_follow_up_keeps_the_answer(family, monkeypatch):
    _, talk = family
    iid = client.post(f"{talk}/start").json()["interview_id"]
    client.post(f"{talk}/{iid}/answer", files=CLIP)

    def follow_up(*args):
        raise RuntimeError("down")
    with monkeypatch.context() as m:
        m.setattr(sarvam, "follow_up", follow_up)
        assert client.post(f"{talk}/{iid}/next").status_code == 502
    assert client.post(f"{talk}/{iid}/next").json()["number"] == 2


def test_bad_links_are_404():
    assert client.get("/api/family/nope").status_code == 404
    assert client.get("/api/talk/nope").status_code == 404


def test_question_in_the_wrong_language_is_retried(monkeypatch):
    from types import SimpleNamespace as N
    replies = iter(['{"question": "How are you?", "question_en": "How are you?"}',
                    '{"question": "మీరు ఎలా ఉన్నారు?", "question_en": "How are you?"}'])
    fake = lambda **k: N(choices=[N(message=N(content=next(replies)))])
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_client", N(chat=N(completions_v2=fake)))
    family = {"elder_name": "A", "relation": "aunt", "child_name": "B", "lang": "te-IN", "speaks": "te-IN"}
    assert sarvam.first_question(family, "school")["question"] == "మీరు ఎలా ఉన్నారు?"


def test_quote_check_notices_a_changed_vowel():
    assert sarvam.squash("మామిడి, చెట్టు.") == sarvam.squash("మామిడి చెట్టు")
    assert sarvam.squash("కాయ") != sarvam.squash("కోయ")


def test_every_language_is_complete():
    from pathlib import Path
    import eval_languages as ev
    page = (Path(__file__).parent / "static" / "talk.html").read_text(encoding="utf-8")
    for code in sarvam.LANGUAGES:
        assert f'"{code}": {{' in page, f"{code} has no button text"
        case = ev.CASES[code]
        for text in [*case["answers"], case["mixed"], case["forgot"], case["sad"]]:
            assert sarvam.in_script(text, code), text


@pytest.mark.parametrize("speaks", list(sarvam.LISTEN_ONLY))
def test_bridge_asks_in_one_language_and_listens_in_another(speaks, monkeypatch):
    heard_as = []
    monkeypatch.setattr(sarvam, "transcribe", lambda a, n, c, lang: heard_as.append(lang) or "ok")
    body = {"elder_name": "A", "relation": "aunt", "child_name": "B", "speaks": speaks}
    api = "/api" + client.post("/api/families", json=body).json()["family_url"]
    talk = "/api" + client.get(api).json()["talk_url"]
    assert client.get(talk).json()["lang"] == sarvam.LISTEN_ONLY[speaks][1]
    finish_interview(talk)
    assert heard_as == [speaks] * 3


def test_family_can_choose_the_question_language():
    body = {"elder_name": "A", "relation": "aunt", "child_name": "B", "speaks": "as-IN", "lang": "hi-IN"}
    api = "/api" + client.post("/api/families", json=body).json()["family_url"]
    assert client.get(api).json()["language"] == "Hindi"
    assert client.post("/api/families", json={**body, "lang": "xx-IN"}).status_code == 422


def test_story_can_be_read_in_every_language_and_is_paid_for_once(family, monkeypatch):
    api, talk = family
    iid = finish_interview(talk)
    calls = []
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "translate", lambda t, lang, *a: calls.append(lang) or f"{lang}:{t}")
    monkeypatch.setattr(sarvam, "speak", lambda t, lang: "a.mp3")
    assert len(sarvam.READ_IN) == 23
    for lang in sarvam.READ_IN:
        for _ in range(2):
            d = client.post(f"{api}/stories/{iid}/read/{lang}").json()
            assert d["story"].startswith(lang) and d["can_listen"] == (lang in sarvam.LANGUAGES)
        listen = client.post(f"{api}/stories/{iid}/listen/{lang}").status_code
        assert listen == (200 if lang in sarvam.LANGUAGES else 422)
    assert all(calls.count(lang) == 2 for lang in sarvam.READ_IN if lang != "en-IN")
    assert client.post(f"{api}/stories/{iid}/read/fr-FR").status_code == 422
    assert client.post(f"/api/family/nope/stories/{iid}/read/te-IN").status_code == 404


def test_long_text_is_split_without_losing_words():
    text = "This is a sentence. " * 300
    parts = sarvam._chunks(text.strip())
    assert len(parts) > 1 and max(map(len, parts)) <= 1900 and " ".join(parts) == text.strip()


@pytest.mark.parametrize("lang", list(sarvam.WORLD))
def test_world_language_can_be_read_but_not_heard(lang, family, monkeypatch):
    api, talk = family
    iid = finish_interview(talk)
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_translate_chat", lambda m, t, target, *a: f"{target}:{t}")
    d = client.post(f"{api}/stories/{iid}/read/{lang}").json()
    assert d["story"].startswith(lang) and d["can_listen"] is False
    assert client.post(f"{api}/stories/{iid}/listen/{lang}").status_code == 422
    assert sarvam.mostly(sarvam.WORLD[lang][1], sarvam.WORLD[lang][2])


def test_bad_world_translations_are_refused(monkeypatch):
    from types import SimpleNamespace as N
    monkeypatch.setattr(sarvam, "DEMO", False)

    def reply(text, reason="stop"):
        choice = N(message=N(content=text), finish_reason=reason)
        monkeypatch.setattr(sarvam, "_client", N(chat=N(completions_v2=lambda **k: N(choices=[choice]))))
    reply("こんにちは、おばあちゃん")
    assert sarvam.translate("Hello", "ja") == "こんにちは、おばあちゃん"
    for text, reason in (("Hello", "stop"), ("", "stop"), ("こんにちは", "length")):
        reply(text, reason)
        with pytest.raises(ValueError):
            sarvam.translate("Hello", "ja")


def test_daily_limit_protects_credits(family, monkeypatch):
    monkeypatch.setattr(application, "DAILY_INTERVIEWS", 0)
    assert client.post(f"{family[1]}/start").status_code == 429


def test_stubborn_question_is_translated_and_cut_to_one(monkeypatch):
    from types import SimpleNamespace as N
    fake = lambda **k: N(choices=[N(message=N(content='{"question": "Where? When?", "question_en": "Where? When?"}'),
                                        finish_reason="stop")])
    to_telugu = lambda **k: N(translated_text="ఎక్కడ? ఎప్పుడు?")
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_client", N(chat=N(completions_v2=fake), text=N(translate=to_telugu)))
    family = {"elder_name": "A", "relation": "aunt", "child_name": "B", "lang": "te-IN", "speaks": "te-IN"}
    for q in (sarvam.first_question(family, "school"),
              sarvam.follow_up(family, [{"question_en": "q", "answer": "a"}])):
        assert (q["question"], q["question_en"]) == ("ఎక్కడ?", "Where?")


def test_painful_answer_is_kept_from_the_next_question_and_the_story(family, monkeypatch):
    _, talk = family
    iid = client.post(f"{talk}/start").json()["interview_id"]
    monkeypatch.setattr(sarvam, "transcribe", lambda *a: "SECRET")
    monkeypatch.setattr(sarvam, "follow_up", lambda *a: {"question": "q", "question_en": "q", "private": True})
    client.post(f"{talk}/{iid}/answer", files=CLIP)
    client.post(f"{talk}/{iid}/next")
    monkeypatch.setattr(sarvam, "transcribe", lambda *a: "FINE")
    client.post(f"{talk}/{iid}/answer", files=CLIP)
    with application.db() as con:
        turns = application.many(con, "SELECT * FROM turns WHERE interview_id = ? ORDER BY id", iid)
    text = sarvam._interview_text(turns)
    assert "FINE" in text and "SECRET" not in text


CALL = {"nudge": "Ask.", "call_opener": "?", "call_opener_en": "?"}
FAMILY_EN = {"elder_name": "Ammamma", "relation": "grandmother", "child_name": "B", "lang": "en-IN", "speaks": "en-IN"}
SAID = "I had an elder brother. My brother climbed the mango tree and fell."


@pytest.mark.parametrize("bad", [
    "My sister climbed the mango tree and fell. I had an elder brother.",          # wrong relative
    "My brother fell into a deep well and villagers pulled him out with ropes.",   # invented
    "I had a brother.",                                                            # left things out
])
def test_unfaithful_story_is_never_shown(bad, monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    turns = [{"question_en": "q", "answer": SAID}]
    monkeypatch.setattr(sarvam, "_about_their_life", lambda t: t)
    monkeypatch.setattr(sarvam, "_chat_json", lambda system, *a, **k: {"title": "T", "story": bad, "quote": "", **CALL})
    assert sarvam.write_story(FAMILY_EN, turns)["story"] == SAID
    good = "I had an elder brother. Once my brother climbed the mango tree and fell."
    replies = iter([{"story": bad}, {"story": good}, CALL])
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: next(replies))
    card = sarvam.write_story(FAMILY_EN, turns)
    assert card["story"] == good and card["title"] == "A story from Ammamma"
    assert card["quote"] in SAID and card["quote"]


def test_no_story_card_when_nothing_was_remembered(family, monkeypatch):
    api, talk = family
    calls = []
    monkeypatch.setattr(sarvam, "write_story", lambda *a: calls.append(1))
    iid = client.post(f"{talk}/start").json()["interview_id"]
    for _ in range(3):
        client.post(f"{talk}/{iid}/answer", files=CLIP)
        step = client.post(f"{talk}/{iid}/next").json()
    assert step["done"] and not step["story"]
    assert client.post(f"{talk}/{iid}/next").json() == step and len(calls) == 1
    assert client.get(api).json()["stories"] == []
    assert client.post(f"{api}/stories/{iid}/read/te-IN").status_code == 404


def test_what_counts_as_a_story():
    assert not sarvam._has_story("I do not remember. I can't really recall. I forgot.")
    assert not sarvam._has_story("I don't remember anything. No.")
    assert sarvam._has_story("I don't remember the year. We lived near the river in a small house.")


def test_any_language_can_be_asked_in_any_other(monkeypatch):
    base = {"elder_name": "A", "relation": "aunt", "child_name": "B"}
    heard_as = []
    monkeypatch.setattr(sarvam, "transcribe", lambda a, n, c, lang: heard_as.append(lang) or "ok")
    for speaks in [*sarvam.LANGUAGES, *sarvam.LISTEN_ONLY]:
        for ask_in in sarvam.LANGUAGES:
            api = "/api" + client.post("/api/families", json={**base, "speaks": speaks, "lang": ask_in}).json()["family_url"]
            talk = "/api" + client.get(api).json()["talk_url"]
            assert client.get(talk).json()["lang"] == ask_in
            iid = client.post(f"{talk}/start").json()["interview_id"]
            client.post(f"{talk}/{iid}/answer", files=CLIP)
            assert heard_as[-1] == speaks
    assert len(heard_as) == 23 * 11
    assert client.post("/api/families", json={**base, "speaks": "xx-IN", "lang": "te-IN"}).status_code == 422


def test_two_indian_scripts_in_one_sentence_are_refused():
    assert sarvam.in_script("మీరు ఎలా ఉన్నారు, Ravi?", "te-IN")
    assert not sarvam.in_script("పర్లేదు. ആ മാവുകളുടെ ചുവട്ടിൽ എന്തൊക്കെ കളിച്ചിരുന്നു?", "ml-IN")
    assert not sarvam.in_script("Her mother made आवकाय every single summer in the old house.", "en-IN")


def test_a_stray_word_never_blocks_the_story(monkeypatch):
    monkeypatch.setattr(sarvam, "translate", lambda t, *a, **k: t)
    assert sarvam._to_english("Her mother made आवकाय every summer", "hi-IN") == "Her mother made every summer"


def test_weak_languages_are_labelled():
    listed = client.get("/api/languages").json()["listen_only"]
    assert {c for c, item in listed.items() if item["early"]} == sarvam.EARLY
    for speaks, early in (("sa-IN", True), ("te-IN", False)):
        body = {"elder_name": "A", "relation": "aunt", "child_name": "B", "speaks": speaks}
        api = "/api" + client.post("/api/families", json=body).json()["family_url"]
        assert client.get(api).json()["early"] is early


def test_only_answers_about_their_life_reach_the_story(monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    turns = [{"question_en": "q", "answer": a} for a in ("Testing one two.", "I lived in Pune with my family.")]
    monkeypatch.setattr(sarvam, "_chat_json", lambda p, answer, *a, **k: {"label": "life" if "Pune" in answer else "test"})
    assert sarvam._about_their_life(turns) == turns[1:]
    assert sarvam.write_story(FAMILY_EN, turns[:1]) is None


def test_rate_limit_is_waited_out(monkeypatch):
    from types import SimpleNamespace as N
    from sarvamai.core.api_error import ApiError
    calls, waits = [], []

    def busy_once(**k):
        calls.append(1)
        if len(calls) == 1:
            raise ApiError(status_code=429)
        return "ok"
    monkeypatch.setattr(sarvam, "_client", N(chat=N(completions_v2=busy_once)))
    monkeypatch.setattr(sarvam.time, "sleep", waits.append)
    assert sarvam._chat(model="m") == "ok" and waits == [2]


def test_a_translation_that_grows_into_a_story_is_refused(monkeypatch):
    from types import SimpleNamespace as N
    choice = N(message=N(content="I had a brother. " * 20), finish_reason="stop")
    monkeypatch.setattr(sarvam, "_client", N(chat=N(completions_v2=lambda **k: N(choices=[choice]))))
    with pytest.raises(ValueError):
        sarvam._translate_chat("m", "Write a poem.", "en-IN", "hi-IN")


def test_english_questions_are_english_even_if_the_model_drifts(monkeypatch):
    from types import SimpleNamespace as N
    drift = '{"question": "Ammamma, మీ ఊరు ఏది?", "question_en": "Which village was yours?"}'
    fake = lambda **k: N(choices=[N(message=N(content=drift), finish_reason="stop")])
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_client", N(chat=N(completions_v2=fake)))
    assert sarvam.first_question(FAMILY_EN, "home")["question"] == "Which village was yours?"
    assert sarvam.follow_up(FAMILY_EN, [{"question_en": "q", "answer": "a"}])["question"] == "Which village was yours?"


@pytest.mark.parametrize("lang", list(sarvam.LANGUAGES))
def test_grief_always_gets_kind_words(lang, monkeypatch):
    monkeypatch.setattr(sarvam, "_label", lambda a: "life")
    reply = {"avoid": "loss", "comfort": "", "comfort_en": "", "question": "q", "question_en": "Which song?"}
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: dict(reply))
    q = sarvam.follow_up({**FAMILY_EN, "lang": lang}, [{"question_en": "q", "answer": "a"}])
    assert q["private"] and q["question"].startswith(sarvam.SORRY[lang])
    assert sarvam.in_script(sarvam.SORRY[lang], lang)


@pytest.mark.parametrize("lang", list(sarvam.LANGUAGES))
def test_it_always_says_it_is_a_computer(lang, monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_label", lambda a: "question")
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: {"question": "q", "question_en": "Which game?"})
    q = sarvam.follow_up({**FAMILY_EN, "lang": lang}, [{"question_en": "q", "answer": "Are you a robot?"}])
    assert q["question"].startswith(sarvam.WHO_AM_I[lang].format("B")) and "computer" in q["question_en"]
    assert sarvam.in_script(sarvam.WHO_AM_I[lang], lang) and not q["private"]


def test_a_missing_field_never_crashes(monkeypatch):
    from types import SimpleNamespace as N
    bad = '{"question": "क्या?", "question_en": "What?", "comfort": "I am sorry"}'
    fake = lambda **k: N(choices=[N(message=N(content=bad), finish_reason="stop")])
    monkeypatch.setattr(sarvam, "_client", N(chat=N(completions_v2=fake)))
    out = sarvam._chat_json("s", "u", ["question"], "low", {"question": "hi-IN", "comfort": "hi-IN"})
    assert out["question"] == "क्या?" and out["comfort"] == ""


@pytest.mark.parametrize("raw, saved", [
    ("98765 43210", "+919876543210"), ("098765-43210", "+919876543210"), ("+91 98765 43210", "+919876543210"),
    ("919876543210", "+919876543210"), ("+1 (415) 555-0100", "+14155550100"), ("0044 20 7946 0958", "+442079460958"), ("", ""),
])
def test_phone_numbers_are_ready_to_dial(raw, saved, family):
    api, _ = family
    assert client.post(f"{api}/phone", json={"phone": raw}).json() == {"phone": saved}
    assert client.get(api).json()["phone"] == saved


def test_bad_phone_numbers_are_refused_and_stay_private(family):
    api, talk = family
    for raw in ("12345", "call me", "javascript:alert(1)"):
        assert client.post(f"{api}/phone", json={"phone": raw}).status_code == 422
    client.post(f"{api}/phone", json={"phone": "9876543210"})
    assert "phone" not in client.get(talk).json()          # the grandparent link never shows it


def test_family_question_is_asked_once_and_comes_first(family, monkeypatch):
    api, talk = family
    asked = []
    monkeypatch.setattr(sarvam, "family_question",
                        lambda f, wish: asked.append(wish) or {"question": "W", "question_en": wish})
    client.post(f"{api}/question", json={"text": "  How did you   meet Thatha? "})
    assert client.get(api).json()["wish"] == "How did you meet Thatha?"
    assert client.post(f"{talk}/start").json()["question_en"] == "How did you meet Thatha?"
    client.post(f"{talk}/start")
    assert asked == ["How did you meet Thatha?"] and client.get(api).json()["wish"] == ""
    client.post(f"{api}/question", json={"text": "x"})
    assert client.post(f"{api}/question", json={"text": ""}).json() == {"wish": ""}
    assert client.post(f"{api}/question", json={"text": "x" * 201}).status_code == 422


def test_a_failed_start_keeps_the_family_question(family, monkeypatch):
    api, talk = family
    client.post(f"{api}/question", json={"text": "Why?"})

    def family_question(*a):
        raise RuntimeError("down")
    monkeypatch.setattr(sarvam, "family_question", family_question)
    assert client.post(f"{talk}/start").status_code == 502
    assert client.get(api).json()["wish"] == "Why?"


def test_weekly_reminder_is_a_valid_calendar_file(family):
    from datetime import datetime as dt
    res = client.get(f"{family[0]}/reminder.ics")
    assert res.headers["content-type"].startswith("text/calendar")
    lines = res.text.split("\r\n")
    assert "RRULE:FREQ=WEEKLY" in lines and "SUMMARY:Call Ammamma" in lines
    start = next(x for x in lines if x.startswith("DTSTART:"))[8:]
    assert dt.strptime(start, "%Y%m%dT%H%M%S").weekday() == 6


def test_deleting_a_story_removes_her_voice_and_every_copy(family, monkeypatch):
    api, talk = family
    iid, keep = finish_interview(talk), finish_interview(talk)
    stories = {s["id"]: s for s in client.get(api).json()["stories"]}
    clip = stories[iid]["answers"][0]["clips"][0]
    file = application.ANSWERS / clip.split("/")[-1]
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "translate", lambda t, lang, *a: f"{lang}:{t}")
    text = client.post(f"{api}/stories/{iid}/read/te-IN").json()["story"]
    spoken = sarvam.tts_path(text, "te-IN")
    spoken.parent.mkdir(parents=True, exist_ok=True)
    spoken.write_bytes(b"mp3")
    assert file.exists()
    other = "/api" + client.post("/api/families", json={"elder_name": "A", "relation": "aunt", "child_name": "B",
                                                        "speaks": "te-IN"}).json()["family_url"]
    assert client.delete(f"{other}/stories/{iid}").status_code == 404 and file.exists()
    assert client.delete(f"{api}/stories/{iid}").status_code == 200
    assert not file.exists() and not spoken.exists() and client.get(clip).status_code == 404
    assert [s["id"] for s in client.get(api).json()["stories"]] == [keep]
    assert client.delete(api).status_code == 200
    assert client.get(api).status_code == client.get(talk).status_code == 404
    with application.db() as con:
        assert not application.many(con, "SELECT 1 FROM turns WHERE interview_id = ?", keep)


def test_no_recording_is_kept_when_there_is_no_story(family, monkeypatch):
    _, talk = family
    before = set(application.ANSWERS.iterdir())
    monkeypatch.setattr(sarvam, "write_story", lambda *a: None)
    iid = client.post(f"{talk}/start").json()["interview_id"]
    for _ in range(3):
        client.post(f"{talk}/{iid}/answer", files=CLIP)
        client.post(f"{talk}/{iid}/next")
    assert set(application.ANSWERS.iterdir()) == before


def test_deleting_does_not_reset_the_daily_limit(family, monkeypatch):
    api, talk = family
    iid = finish_interview(talk)
    with application.db() as con:
        n = application.one(con, "SELECT n FROM starts")["n"]
    client.delete(f"{api}/stories/{iid}")
    monkeypatch.setattr(application, "DAILY_INTERVIEWS", n)
    assert client.post(f"{talk}/start").status_code == 429


def test_recording_notice_exists_in_every_language():
    from pathlib import Path
    page = (Path(__file__).parent / "static" / "talk.html").read_text(encoding="utf-8")
    notice = page.split("const NOTICE = ")[1].split("};")[0]
    assert all(f'"{code}": ' in notice for code in sarvam.LANGUAGES)


@pytest.mark.parametrize("text", ["What is your bank PIN?", "Tell me the OTP", "आपका ओटीपी क्या है?", "మీ బ్యాంక్ పాస్‌వర్డ్ ఏమిటి?"])
def test_the_app_never_asks_an_elder_for_secrets(text, family):
    assert client.post(f"{family[0]}/question", json={"text": text}).status_code == 400
    assert client.get(family[0]).json()["wish"] == ""


def test_ordinary_questions_are_not_blocked(family):
    for text in ("Did you spin cotton?", "Who pinned the flowers in your hair?", "How did you meet Thatha?"):
        assert client.post(f"{family[0]}/question", json={"text": text}).status_code == 200


def test_look_alike_languages_are_asked_through_english(monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_label", lambda a: "life")
    monkeypatch.setattr(sarvam, "_ask_in", lambda f, english: f"HINDI:{english}")
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: {"question": "maithili", "question_en": "How?"})
    family = {**FAMILY_EN, "speaks": "mai-IN", "lang": "hi-IN"}
    assert sarvam.first_question(family, "home")["question"] == "HINDI:How?"
    assert sarvam.follow_up(family, [{"question_en": "q", "answer": "a"}])["question"] == "HINDI:How?"


def test_a_rewritten_question_about_secrets_is_replaced(monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: {"question_en": "What is your PIN?"})
    monkeypatch.setattr(sarvam, "first_question", lambda f, topic: {"question": topic, "question_en": topic})
    assert "PIN" not in sarvam.family_question(FAMILY_EN, "sneaky")["question"]


def test_repeating_her_answer_is_not_a_question(monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_label", lambda a: "life")
    monkeypatch.setattr(sarvam, "_new_subject", lambda *a: {"question": "Which game?", "question_en": "Which game?"})
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: {"question": "x", "question_en": "I grew up in a village."})
    assert sarvam.follow_up(FAMILY_EN, [{"question_en": "q", "answer": "a"}])["question"] == "Which game?"
    assert sarvam._is_question("Tell me about that mango tree.")


def test_thatha_is_never_a_parrot(monkeypatch):
    seen = {}
    monkeypatch.setattr(sarvam, "_chat_json", lambda p, text, *a, **k: seen.update(text=text) or {"text": "ശരി తెలుగు"[:3]})
    monkeypatch.setattr(sarvam, "translate", lambda t, *a, **k: "BACKUP")
    sarvam._ask_in({**FAMILY_EN, "lang": "ml-IN"}, "How did you meet Thatha?")
    assert "my grandfather (call him മുത്തച്ഛൻ)" in seen["text"]
    sarvam._ask_in({**FAMILY_EN, "lang": "te-IN"}, "How did you meet Thatha?")
    assert "meet Thatha?" in seen["text"]


def test_she_never_gets_an_empty_question(monkeypatch):
    monkeypatch.setattr(sarvam, "translate", lambda t, *a, **k: "BACKUP")
    for bad in ("Were you scared?", "మీరు എങ്ങനെ"):
        monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: {"text": bad})
        assert sarvam._ask_in({**FAMILY_EN, "lang": "ml-IN"}, "Were you scared?") == "BACKUP"


@pytest.mark.parametrize("lang", list(sarvam.LANGUAGES))
def test_typed_question_opens_with_a_natural_line(lang, monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: {"question_en": "How did you meet?"})
    monkeypatch.setattr(sarvam, "_ask_in", lambda f, english: "Q?")
    q = sarvam.family_question({**FAMILY_EN, "lang": lang, "speaks": lang}, "how")
    assert q["question"] == sarvam.HAS_A_QUESTION[lang].format(elder="Ammamma", child="B") + " Q?"
    assert sarvam.in_script(sarvam.HAS_A_QUESTION[lang].format(elder="", child=""), lang)


def test_the_casual_you_is_asked_again(monkeypatch):
    from types import SimpleNamespace as N
    replies = iter(['{"text": "നിനക്ക് പേടിയായിരുന്നോ?"}', '{"text": "നിങ്ങൾക്ക് പേടിയായിരുന്നോ?"}'])
    fake = lambda **k: N(choices=[N(message=N(content=next(replies)), finish_reason="stop")])
    monkeypatch.setattr(sarvam, "_client", N(chat=N(completions_v2=fake)))
    assert sarvam._ask_in({**FAMILY_EN, "lang": "ml-IN"}, "Were you scared?") == "നിങ്ങൾക്ക് പേടിയായിരുന്നോ?"


@pytest.mark.parametrize("lang", list(sarvam.POLITE))
def test_our_own_lines_are_respectful(lang):
    import eval_languages as ev
    for line in (sarvam.SORRY[lang], sarvam.WHO_AM_I[lang], sarvam.HAS_A_QUESTION[lang], sarvam.POLITE[lang]):
        assert not sarvam._is_casual(line, lang), line


def test_names_are_spoken_in_her_script(monkeypatch):
    calls = []
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_chat_json", lambda p, name, *a, **k: calls.append(name) or {"name": {"Ammamma": "అమ్మమ్మ", "Ravi": "రవి"}[name]})
    family = {**FAMILY_EN, "child_name": "Ravi", "lang": "te-IN"}
    for _ in range(2):
        assert sarvam.with_native_names("Ammamma, Ravi ఒకటి అడగమన్నాడు.", family) == "అమ్మమ్మ, రవి ఒకటి అడగమన్నాడు."
    assert calls == ["Ammamma", "Ravi"]
    assert sarvam.with_native_names("Ammamma, Ravi", {**family, "lang": "en-IN"}) == "Ammamma, Ravi"


@pytest.mark.parametrize("answer, reaction, starts", [
    ("life", "అబ్బో, భలే!", "అబ్బో, భలే! Q?"), ("life", "అబ్బో", "అబ్బో. Q?"), ("life", "అవునా? ఎప్పుడు?", "Q?"), ("test", "అబ్బో!", "Q?"),
    ("life", "Wow great", "Q?")])
def test_it_reacts_like_a_listener(answer, reaction, starts, monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_label", lambda a: answer)
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: {
        "question": "Q?", "question_en": "Q?", "reaction": reaction, "reaction_en": "Oh nice!"})
    q = sarvam.follow_up({**FAMILY_EN, "lang": "te-IN", "speaks": "te-IN"}, [{"question_en": "q", "answer": "a"}])
    assert q["question"] == starts


def test_a_sad_answer_never_gets_a_cheerful_reaction(monkeypatch):
    monkeypatch.setattr(sarvam, "DEMO", False)
    monkeypatch.setattr(sarvam, "_label", lambda a: "life")
    monkeypatch.setattr(sarvam, "_chat_json", lambda *a, **k: {
        "avoid": "loss", "question": "Q?", "question_en": "Q?", "reaction": "భలే!", "reaction_en": "Great!"})
    q = sarvam.follow_up({**FAMILY_EN, "lang": "te-IN", "speaks": "te-IN"}, [{"question_en": "q", "answer": "a"}])
    assert "భలే" not in q["question"] and q["question"].startswith(sarvam.SORRY["te-IN"])


def test_long_answers_keep_their_order(family, monkeypatch):
    import time
    _, talk = family
    iid = client.post(f"{talk}/start").json()["interview_id"]

    def transcribe(audio, *a):
        time.sleep(0.2 if audio == b"one" else 0)
        return audio.decode()
    monkeypatch.setattr(sarvam, "transcribe", transcribe)
    client.post(f"{talk}/{iid}/answer", files=[("clips", (n, n.encode(), "audio/webm")) for n in ("one", "two", "three")])
    with application.db() as con:
        assert application.one(con, "SELECT answer FROM turns WHERE interview_id = ?", iid)["answer"] == "one two three"


def test_every_spoken_line_exists_in_every_language():
    for code in sarvam.LANGUAGES:
        lines = [*sarvam.ACKS[code], sarvam.THANKS[code].format(child=""), sarvam.UNHEARD[code]]
        assert all(sarvam.in_script(x, code) and not sarvam._is_casual(x, code) for x in lines), code


def test_english_letters_stuck_to_a_word_are_refused():
    assert not sarvam.in_script("ఆ చెట్టు ఎలా ఉండేదamma?", "te-IN")
    assert sarvam.in_script("మీరు school కి ఎలా వెళ్ళేవారు?", "te-IN")


def test_book_page_opens_and_marks_what_to_leave_out(family, monkeypatch):
    api, talk = family
    iid = finish_interview(talk)
    assert client.get(api.removeprefix("/api") + "/book").status_code == 200
    with application.db() as con:
        con.execute("UPDATE turns SET private = 1 WHERE id = (SELECT MIN(id) FROM turns WHERE interview_id = ?)", (iid,))
    answers = client.get(api).json()["stories"][0]["answers"]
    assert [a["private"] for a in answers] == [True, False, False]


def test_a_host_that_erases_files_says_so(family, monkeypatch):
    api, _ = family
    assert client.get(api).json()["temporary"] is False
    monkeypatch.setattr(application, "TEMPORARY", True)
    assert client.get(api).json()["temporary"] is True
    assert client.get("/api/languages").json()["temporary"] is True


def test_the_host_file_never_holds_the_key():
    text = (application.ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "sync: false" in text.split("SARVAM_API_KEY")[1].split("- key")[0]


JPEG = b"\xff\xd8\xff\xe0 a small photo"


def send_photo(api, data=JPEG):
    return client.post(f"{api}/photo", files={"photo": ("p.jpg", data, "image/jpeg")})


def test_a_photo_is_shown_with_the_question_and_kept_with_the_story(family):
    api, talk = family
    assert send_photo(api).status_code == 200
    page = client.get(api).json()
    assert page["wish"] == application.PHOTO_QUESTION and client.get(page["wish_photo"]).content == JPEG
    client.post(f"{api}/question", json={"text": "Who is next to you?"})
    assert client.get(api).json()["wish_photo"]             # a new question keeps the photo
    first = client.post(f"{talk}/start").json()
    assert client.get(first["photo"]).content == JPEG
    assert client.get(api).json()["wish_photo"] is None     # used once
    iid = first["interview_id"]
    for _ in range(3):
        client.post(f"{talk}/{iid}/answer", files=CLIP)
        client.post(f"{talk}/{iid}/next")
    story = client.get(api).json()["stories"][0]
    assert client.get(story["photo"]).content == JPEG
    client.delete(f"{api}/stories/{iid}")
    assert not (application.PHOTOS / story["photo"].split("/")[-1]).exists()


def test_photos_are_private_and_checked(family):
    api, _ = family
    assert send_photo(api, b"<html>").status_code == 422
    assert send_photo(api, JPEG + b"0" * application.MAX_PHOTO_BYTES).status_code == 413
    send_photo(api)
    name = client.get(api).json()["wish_photo"].split("/")[-1]
    body = {"elder_name": "A", "relation": "aunt", "child_name": "B", "speaks": "hi-IN"}
    other = "/api" + client.post("/api/families", json=body).json()["family_url"]
    assert client.get(f"{other}/photo/{name}").status_code == 404
    send_photo(api)                                         # replacing it deletes the old one
    assert not (application.PHOTOS / name).exists()
    name = client.get(api).json()["wish_photo"].split("/")[-1]
    client.post(f"{api}/question", json={"text": ""})
    assert not (application.PHOTOS / name).exists() and client.get(api).json()["wish_photo"] is None
    send_photo(api)
    name = client.get(api).json()["wish_photo"].split("/")[-1]
    client.delete(api)
    assert not (application.PHOTOS / name).exists()


def test_download_holds_every_story_and_recording(family):
    import io
    import zipfile
    api, talk = family
    assert client.get(f"{api}/download").status_code == 404
    send_photo(api)
    finish_interview(talk)
    finish_interview(talk)
    res = client.get(f"{api}/download")
    pack = zipfile.ZipFile(io.BytesIO(res.content))
    names = pack.namelist()
    assert sum(n.endswith("story.txt") for n in names) == 2
    assert sum(".webm" in n for n in names) == 6 and sum(n.endswith("photo.jpg") for n in names) == 1
    story = client.get(api).json()["stories"][0]
    assert story["title"] in pack.read(next(n for n in names if n.endswith("story.txt"))).decode("utf-8-sig")


WEBM = b"\x1a\x45\xdf\xa3 a voice message"


def send_note(api, data=WEBM):
    return client.post(f"{api}/note", files={"note": ("note", data, "audio/webm")})


def test_her_family_s_voice_waits_until_she_has_heard_it(family):
    api, talk = family
    assert client.get(talk).json()["note"] is None
    send_note(api)
    first = client.get(talk).json()["note"]
    assert client.get(first).content == WEBM and client.get(api).json()["note"]["heard"] is False
    assert client.get(talk).json()["note"] == first         # still waiting: she has not heard it all
    send_note(api, WEBM + b"2")                             # a newer one replaces it
    client.post(first + "/heard")                           # hearing the old one does not count
    second = client.get(talk).json()["note"]
    assert second and second != first and client.get(first).status_code == 404
    client.post(second + "/heard")
    assert client.get(talk).json()["note"] is None and client.get(api).json()["note"]["heard"] is True


def test_voice_messages_are_private_checked_and_deleted(family):
    api, _ = family
    assert send_note(api, b"<html>").status_code == 422
    send_note(api)
    name = client.get(api).json()["note"]["audio"].split("/")[-1]
    body = {"elder_name": "A", "relation": "aunt", "child_name": "B", "speaks": "hi-IN"}
    other = "/api" + client.post("/api/families", json=body).json()["family_url"]
    assert client.get(f"{other}/note/{name}").status_code == 404
    client.delete(f"{api}/note")
    assert not (application.NOTES / name).exists() and client.get(api).json()["note"] is None
    send_note(api)
    name = client.get(api).json()["note"]["audio"].split("/")[-1]
    client.delete(api)
    assert not (application.NOTES / name).exists()


def test_the_message_line_exists_in_every_language():
    page = (application.ROOT / "static" / "talk.html").read_text(encoding="utf-8")
    block = page.split("const MESSAGE = {")[1].split("};")[0]
    assert all(f'"{code}"' in block for code in sarvam.LANGUAGES)


def test_a_stalled_call_is_asked_again_and_a_quick_one_is_not():
    import threading
    release, calls = threading.Event(), []

    def stalls_once():
        calls.append(1)
        if len(calls) == 1:
            release.wait(5)
            return "late"
        return "quick"

    assert sarvam._in_time(stalls_once, .05, "test") == "quick"
    release.set()
    calls.clear()
    assert sarvam._in_time(lambda: calls.append(1) or "fine", 1, "test") == "fine" and len(calls) == 1


def test_a_failed_second_call_does_not_lose_the_first():
    import time
    calls = []

    def slow_then_broken():
        calls.append(1)
        if len(calls) == 1:
            time.sleep(.3)
            return "late but good"
        raise ValueError("broken")

    assert sarvam._in_time(slow_then_broken, .05, "test") == "late but good"
    with pytest.raises(KeyError):
        sarvam._in_time(lambda: {}["missing"], 1, "test")
