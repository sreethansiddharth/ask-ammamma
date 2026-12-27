# Ask Ammamma

An AI interviewer that collects your grandparents' stories in their own language, then gives you a reason to call them.

Your grandmother opens a link and presses one button. It asks her a question aloud in one of 11 languages, listens, and asks a follow-up about what she said. After three answers you get her story in English, her own voice, and a specific thing to call and ask about.

Try it: https://ask-ammamma.onrender.com (it may take a minute to wake up)

Watch it: [17-second recording](demo/checkpoint-2.mp4) of the live app. The speaker is a computer test voice.

## Sarvam products used

| Product | Job |
|---|---|
| Saaras (`saaras:v4`) | Turns her spoken answers into text |
| Sarvam 105B (`sarvam-105b`) | Asks follow-ups, writes the story, finds the reason to call, translates to and from 16 Indian languages |
| Bulbul (`bulbul:v4-flash`) | Speaks each question in her language (`bulbul:v3` for Malayalam and Odia) |
| Sarvam Translate (`sarvam-translate:v1`) | Translates to and from the other 6 Indian languages, and is the backup for the rest |
| Token Factory (`gemma4`) | Translates stories into 31 world languages, for family abroad |

All calls are in `sarvam_client.py`.

## Run it (Windows)

You need Python 3.10 or newer. In a terminal inside this folder:

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app:app --reload
```

Open http://localhost:8000.

With no key it runs in demo mode with sample replies. Put your key in `.env` and restart to use Sarvam.

On Mac or Linux, use `source .venv/bin/activate` and `cp .env.example .env`.

## Put it online

`render.yaml` sets the app up on [Render](https://render.com). Choose **New > Blueprint**, pick this repo, and enter your Sarvam key when Render asks.

The free plan sleeps after 15 minutes without visitors, and **erases every story and recording** when it does. The pages say so. Use it to show the app, and use a plan with a disk (set `DATA_DIR` to its folder and remove `TEMPORARY_STORAGE`) for real families.

## The design

The pattern around the button is a muggu (kolam), drawn at the doorstep each morning. One line is woven around the dots for each answer, drawn as she talks. It turns gold when her story is complete, and every story gets its own small one. Headings use Baloo by Ek Type (`static/fonts/OFL.txt`), which covers all ten scripts.

## Tests

```
pip install pytest
pytest
```

The tests use demo mode and spend no credits.

## Test the languages

With your key in `.env`, test the real models one language at a time:

```
python eval_languages.py te-IN
python eval_languages.py ta-IN
```

Codes: te, ta, hi, kn, ml, mr, gu, bn, pa, od and en, each followed by `-IN`. `all` runs every one.
To drop a language that does poorly, remove its line from `LANGUAGES` in `sarvam_client.py`.

Each run plays a grandparent's answers through the app's own code, checks the results, and saves a report and audio in `eval_results/`.

### The other 12 languages

Saaras also understands Assamese, Bodo, Dogri, Kashmiri, Konkani, Maithili, Manipuri, Nepali, Sanskrit, Santali, Sindhi and Urdu, but Bulbul has no voice for them. The app asks in a language they also know, such as Hindi, and they answer in their own.

Test these with a real recording of up to 30 seconds:

```
python eval_languages.py mai-IN recording.m4a
```

This works for all 23 languages and is a better test than a computer voice.

### Speaking one language, asked in another

```
python eval_languages.py cross
```

The family can pick any of 11 question languages for any of the 23 she may speak.

### Story translations

```
python eval_languages.py translate te-IN
python eval_languages.py translate
python eval_languages.py translate world
```

This translates a short story and back again, then checks that the facts survived. The second command tests all 22 Indian languages and the third tests 31 world languages. World translations are text only.

## What the family can do

- Type a question to ask her next, such as "How did you meet Thatha?"
- Record a message in their own voice, which she hears before the next question
- Tap that photo later to hear her real recording about it, with her words on screen
- Add an old photo, which she sees on her screen while she answers
- Download every story, recording and photo in one zip file
- Call her in one tap, or add a weekly call to the calendar
- Make a story book to print or save as a PDF, in any of those languages, leaving out any story
- Read a story in 54 languages, hear it in 11, and share it on WhatsApp
- Delete a story, or everything, including her recordings

She presses once to speak. The app stops listening after about five seconds of quiet, or when she presses again.

She is told that her voice is recorded before she starts. The app refuses questions about banks, PINs or passwords.

## Good to know

- The call button opens the phone's dialler, and WhatsApp opens with the message ready. The app never calls or sends anything itself.
- Browsers allow the microphone only on `localhost` or an `https://` address. To use it on a phone, put it online first.
- Recordings and stories are stored in `data/`, which git ignores along with `.env`.
- There are no accounts. Anyone with a family link can hear that family's recordings.
- `DAILY_INTERVIEWS` limits interviews per day across the app, so a shared link can't use up your credits.
