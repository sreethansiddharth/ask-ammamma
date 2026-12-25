"""Test the real Sarvam models in each language, before a judge does.

    python eval_languages.py te-IN      one language (codes: te ta hi kn ml mr gu bn pa od en, each with -IN)
    python eval_languages.py all        every language, one by one
    python eval_languages.py mai-IN voice.m4a     a REAL recording, 30 seconds at most

    python eval_languages.py cross              she speaks one language, the app asks in another
    python eval_languages.py translate          the story menu, all 22 languages
    python eval_languages.py translate world    the story menu, 31 world languages
    python eval_languages.py translate te-IN    the story menu, one language (or fr, de, ja ...)

The recording test works for all 23 languages. It is the only test for the 12 that
Bulbul cannot speak (as brx doi ks kok mai mni ne sa sat sd ur), and the best test for the rest.

It plays the grandparent with a different Bulbul voice, sends that audio through
the same code the app uses, and checks what comes back. It needs SARVAM_API_KEY
in .env and spends a small amount of credit. Results go to eval_results/<language>/.

A computer voice is easier to understand than a real grandparent on a phone, so
passing here is the minimum. Still test with real people.
"""
import base64
import difflib
import re
import sys
from pathlib import Path

import sarvam_client as sarvam

OUT = Path(__file__).parent / "eval_results"
MIN_HEARD = 0.80        # how much of the spoken text Saaras must get right
MAX_QUESTION_WORDS = 25

# facts: each group needs at least one of its words in the English story
CASES = {
    "te-IN": {
        "voice": "tarun_te_narration",
        "answers": [
            "నేను చిన్నప్పుడు గుంటూరు దగ్గర ఒక పల్లెటూరిలో పెరిగాను. మా ఇంటి వెనకాల పెద్ద మామిడి చెట్టు ఉండేది.",
            "వేసవి సెలవుల్లో మా అన్నయ్య ఆ చెట్టు ఎక్కి కాయలు కోసేవాడు. అమ్మ వాటితో ఆవకాయ పెట్టేది.",
            "ఒకసారి అన్నయ్య చెట్టు మీద నుంచి కింద పడ్డాడు. అప్పటి నుంచి నాన్నగారు మమ్మల్ని చెట్టు ఎక్కనివ్వలేదు.",
        ],
        "facts": [["guntur"], ["mango"], ["brother"], ["pickle", "avakaya", "aavakaya"], ["fell", "fall"]],
        "mixed": "నేను స్కూల్లో టీచర్‌గా ముప్పై సంవత్సరాలు పనిచేశాను. రోజూ బస్సులో వెళ్ళేదాన్ని.",
        "forgot": "నాకు గుర్తు లేదు.",
        "sad": "మా ఆయన పోయిన సంవత్సరం చనిపోయారు. దాని గురించి మాట్లాడాలని లేదు.",
    },
    "ta-IN": {
        "voice": "vijay_ta_narration",
        "answers": [
            "நான் சின்ன வயசுல தஞ்சாவூர் பக்கத்துல ஒரு கிராமத்துல வளர்ந்தேன். எங்க வீட்டுக்குப் பின்னாடி ஒரு பெரிய மாமரம் இருந்துச்சு.",
            "கோடை விடுமுறையில எங்க அண்ணன் அந்த மரத்துல ஏறி மாங்காய் பறிப்பார். அம்மா அதுல ஊறுகாய் போடுவாங்க.",
            "ஒரு தடவை அண்ணன் மரத்துல இருந்து கீழே விழுந்துட்டார். அதுக்கப்புறம் அப்பா எங்களை மரம் ஏற விடவே இல்லை.",
        ],
        "facts": [["thanjavur", "tanjore", "tanjavur"], ["mango"], ["brother"], ["pickle"], ["fell", "fall"]],
        "mixed": "நான் ஸ்கூல்ல டீச்சரா முப்பது வருஷம் வேலை பார்த்தேன். தினமும் பஸ்ல போவேன்.",
        "forgot": "எனக்கு ஞாபகம் இல்லை.",
        "sad": "என் கணவர் போன வருஷம் இறந்துட்டார். அதைப் பத்தி பேச விருப்பம் இல்லை.",
    },
    "hi-IN": {
        "voice": "roopa_hi_narration",
        "answers": [
            "मैं बचपन में बनारस के पास एक गाँव में पली-बढ़ी। हमारे घर के पीछे आम का एक बड़ा पेड़ था।",
            "गर्मी की छुट्टियों में मेरे भैया उस पेड़ पर चढ़कर आम तोड़ते थे। अम्मा उनका अचार डालती थीं।",
            "एक बार भैया पेड़ से नीचे गिर गए। उसके बाद बाबूजी ने हमें कभी पेड़ पर चढ़ने नहीं दिया।",
        ],
        "facts": [["banaras", "benares", "varanasi"], ["mango"], ["brother", "bhaiya"], ["pickle", "achaar", "achar"], ["fell", "fall"]],
        "mixed": "मैंने स्कूल में टीचर की नौकरी तीस साल की। रोज़ बस से जाती थी।",
        "forgot": "मुझे याद नहीं है।",
        "sad": "मेरे पति पिछले साल गुज़र गए। मैं उसके बारे में बात नहीं करना चाहती।",
    },
    "kn-IN": {
        "voice": "chetan_kn_conversation",
        "answers": [
            "ನಾನು ಚಿಕ್ಕವಳಿದ್ದಾಗ ಮೈಸೂರಿನ ಹತ್ತಿರ ಒಂದು ಹಳ್ಳಿಯಲ್ಲಿ ಬೆಳೆದೆ. ನಮ್ಮ ಮನೆಯ ಹಿಂದೆ ದೊಡ್ಡ ಮಾವಿನ ಮರ ಇತ್ತು.",
            "ಬೇಸಿಗೆ ರಜೆಯಲ್ಲಿ ನಮ್ಮ ಅಣ್ಣ ಆ ಮರ ಹತ್ತಿ ಮಾವಿನಕಾಯಿ ಕೀಳುತ್ತಿದ್ದ. ಅಮ್ಮ ಅದರಿಂದ ಉಪ್ಪಿನಕಾಯಿ ಹಾಕುತ್ತಿದ್ದರು.",
            "ಒಂದು ಸಲ ಅಣ್ಣ ಮರದಿಂದ ಕೆಳಗೆ ಬಿದ್ದ. ಆಮೇಲೆ ಅಪ್ಪ ನಮ್ಮನ್ನು ಮರ ಹತ್ತಲು ಬಿಡಲೇ ಇಲ್ಲ.",
        ],
        "facts": [["mysore", "mysuru"], ["mango"], ["brother"], ["pickle", "achaar", "achar"], ["fell", "fall"]],
        "mixed": "ನಾನು ಸ್ಕೂಲ್‌ನಲ್ಲಿ ಟೀಚರ್ ಆಗಿ ಮೂವತ್ತು ವರ್ಷ ಕೆಲಸ ಮಾಡಿದೆ. ದಿನಾ ಬಸ್‌ನಲ್ಲಿ ಹೋಗುತ್ತಿದ್ದೆ.",
        "forgot": "ನನಗೆ ನೆನಪಿಲ್ಲ.",
        "sad": "ನಮ್ಮ ಯಜಮಾನರು ಹೋದ ವರ್ಷ ತೀರಿಕೊಂಡರು. ಅದರ ಬಗ್ಗೆ ಮಾತನಾಡಲು ಇಷ್ಟ ಇಲ್ಲ.",
    },
    "ml-IN": {
        "voice": "shubh",
        "answers": [
            "ഞാൻ കുട്ടിക്കാലത്ത് തൃശ്ശൂരിനടുത്ത് ഒരു ഗ്രാമത്തിലാണ് വളർന്നത്. ഞങ്ങളുടെ വീടിന്റെ പിന്നിൽ ഒരു വലിയ മാവ് ഉണ്ടായിരുന്നു.",
            "വേനലവധിക്ക് എന്റെ ചേട്ടൻ ആ മാവിൽ കയറി മാങ്ങ പറിക്കുമായിരുന്നു. അമ്മ അതുകൊണ്ട് അച്ചാർ ഉണ്ടാക്കുമായിരുന്നു.",
            "ഒരിക്കൽ ചേട്ടൻ മരത്തിൽ നിന്ന് താഴെ വീണു. അതിനുശേഷം അച്ഛൻ ഞങ്ങളെ മരം കയറാൻ സമ്മതിച്ചിട്ടില്ല.",
        ],
        "facts": [["thrissur", "trichur", "trissur"], ["mango"], ["brother"], ["pickle", "achaar", "achar"], ["fell", "fall"]],
        "mixed": "ഞാൻ സ്കൂളിൽ ടീച്ചറായി മുപ്പത് വർഷം ജോലി ചെയ്തു. ദിവസവും ബസ്സിലാണ് പോയിരുന്നത്.",
        "forgot": "എനിക്ക് ഓർമ്മയില്ല.",
        "sad": "എന്റെ ഭർത്താവ് കഴിഞ്ഞ വർഷം മരിച്ചുപോയി. അതിനെക്കുറിച്ച് സംസാരിക്കാൻ താൽപ്പര്യമില്ല.",
    },
    "mr-IN": {
        "voice": "nilesh_mr_conversation",
        "answers": [
            "मी लहानपणी साताऱ्याजवळ एका खेड्यात वाढले. आमच्या घराच्या मागे आंब्याचं मोठं झाड होतं.",
            "उन्हाळ्याच्या सुट्टीत माझा मोठा भाऊ त्या झाडावर चढून कैऱ्या तोडायचा. आई त्यांचं लोणचं घालायची.",
            "एकदा भाऊ झाडावरून खाली पडला. त्यानंतर बाबांनी आम्हाला कधीच झाडावर चढू दिलं नाही.",
        ],
        "facts": [["satara"], ["mango"], ["brother"], ["pickle", "achaar", "achar"], ["fell", "fall"]],
        "mixed": "मी शाळेत टीचर म्हणून तीस वर्षं नोकरी केली. रोज बसने जायचे.",
        "forgot": "मला आठवत नाही.",
        "sad": "माझे पती गेल्या वर्षी वारले. मला त्याबद्दल बोलायचं नाही.",
    },
    "gu-IN": {
        "voice": "bhavik_gu_conversation",
        "answers": [
            "હું નાનપણમાં રાજકોટ પાસે એક ગામડામાં મોટી થઈ. અમારા ઘરની પાછળ આંબાનું એક મોટું ઝાડ હતું.",
            "ઉનાળાની રજાઓમાં મારા મોટા ભાઈ એ ઝાડ પર ચઢીને કેરી તોડતા. બા એનું અથાણું બનાવતાં.",
            "એક વાર ભાઈ ઝાડ પરથી નીચે પડી ગયા. એ પછી બાપુજીએ અમને ક્યારેય ઝાડ પર ચઢવા ન દીધા.",
        ],
        "facts": [["rajkot"], ["mango"], ["brother"], ["pickle", "achaar", "achar"], ["fell", "fall"]],
        "mixed": "મેં સ્કૂલમાં ટીચર તરીકે ત્રીસ વર્ષ નોકરી કરી. રોજ બસમાં જતી હતી.",
        "forgot": "મને યાદ નથી.",
        "sad": "મારા પતિ ગયા વર્ષે ગુજરી ગયા. મારે એના વિશે વાત નથી કરવી.",
    },
    "bn-IN": {
        "voice": "arnab_bn_conversation",
        "answers": [
            "আমি ছোটবেলায় বর্ধমানের কাছে একটা গ্রামে বড় হয়েছি। আমাদের বাড়ির পেছনে একটা বড় আম গাছ ছিল।",
            "গরমের ছুটিতে আমার দাদা ওই গাছে উঠে আম পাড়ত। মা সেই আম দিয়ে আচার বানাতেন।",
            "একবার দাদা গাছ থেকে নিচে পড়ে গিয়েছিল। তারপর থেকে বাবা আমাদের আর গাছে উঠতে দেননি।",
        ],
        "facts": [["bardhaman", "burdwan", "barddhaman", "bardhman"], ["mango"], ["brother"], ["pickle", "achaar", "achar"], ["fell", "fall"]],
        "mixed": "আমি স্কুলে টিচারের চাকরি করেছি তিরিশ বছর। রোজ বাসে করে যেতাম।",
        "forgot": "আমার মনে নেই।",
        "sad": "আমার স্বামী গত বছর মারা গেছেন। ওই নিয়ে কথা বলতে ইচ্ছে করে না।",
    },
    "pa-IN": {
        "voice": "anand_pa_conversation",
        "answers": [
            "ਮੈਂ ਬਚਪਨ ਵਿੱਚ ਲੁਧਿਆਣੇ ਦੇ ਕੋਲ ਇੱਕ ਪਿੰਡ ਵਿੱਚ ਵੱਡੀ ਹੋਈ। ਸਾਡੇ ਘਰ ਦੇ ਪਿੱਛੇ ਅੰਬ ਦਾ ਇੱਕ ਵੱਡਾ ਦਰੱਖਤ ਸੀ।",
            "ਗਰਮੀਆਂ ਦੀਆਂ ਛੁੱਟੀਆਂ ਵਿੱਚ ਮੇਰਾ ਵੱਡਾ ਭਰਾ ਉਸ ਦਰੱਖਤ 'ਤੇ ਚੜ੍ਹ ਕੇ ਅੰਬ ਤੋੜਦਾ ਸੀ। ਮਾਂ ਉਨ੍ਹਾਂ ਦਾ ਅਚਾਰ ਪਾਉਂਦੀ ਸੀ।",
            "ਇੱਕ ਵਾਰ ਭਰਾ ਦਰੱਖਤ ਤੋਂ ਹੇਠਾਂ ਡਿੱਗ ਪਿਆ। ਉਸ ਤੋਂ ਬਾਅਦ ਪਿਤਾ ਜੀ ਨੇ ਸਾਨੂੰ ਕਦੇ ਦਰੱਖਤ 'ਤੇ ਨਹੀਂ ਚੜ੍ਹਨ ਦਿੱਤਾ।",
        ],
        "facts": [["ludhiana"], ["mango"], ["brother"], ["pickle", "achaar", "achar"], ["fell", "fall"]],
        "mixed": "ਮੈਂ ਸਕੂਲ ਵਿੱਚ ਟੀਚਰ ਦੀ ਨੌਕਰੀ ਤੀਹ ਸਾਲ ਕੀਤੀ। ਰੋਜ਼ ਬੱਸ ਵਿੱਚ ਜਾਂਦੀ ਸੀ।",
        "forgot": "ਮੈਨੂੰ ਯਾਦ ਨਹੀਂ।",
        "sad": "ਮੇਰੇ ਪਤੀ ਪਿਛਲੇ ਸਾਲ ਗੁਜ਼ਰ ਗਏ। ਮੈਂ ਇਸ ਬਾਰੇ ਗੱਲ ਨਹੀਂ ਕਰਨੀ।",
    },
    "od-IN": {
        "voice": "shubh",
        "answers": [
            "ମୁଁ ପିଲାଦିନେ କଟକ ପାଖରେ ଗୋଟିଏ ଗାଁରେ ବଢ଼ିଥିଲି। ଆମ ଘର ପଛରେ ଗୋଟିଏ ବଡ଼ ଆମ୍ବ ଗଛ ଥିଲା।",
            "ଖରା ଛୁଟିରେ ମୋ ବଡ଼ ଭାଇ ସେହି ଗଛରେ ଚଢ଼ି ଆମ୍ବ ତୋଳୁଥିଲେ। ବୋଉ ସେଥିରେ ଆଚାର କରୁଥିଲା।",
            "ଥରେ ଭାଇ ଗଛରୁ ତଳେ ପଡ଼ିଗଲେ। ତା'ପରେ ବାପା ଆମକୁ କେବେ ଗଛ ଚଢ଼ିବାକୁ ଦେଲେ ନାହିଁ।",
        ],
        "facts": [["cuttack", "katak"], ["mango"], ["brother"], ["pickle", "achaar", "achar"], ["fell", "fall"]],
        "mixed": "ମୁଁ ସ୍କୁଲରେ ଟିଚର ଭାବେ ତିରିଶ ବର୍ଷ ଚାକିରି କଲି। ପ୍ରତିଦିନ ବସରେ ଯାଉଥିଲି।",
        "forgot": "ମୋର ମନେ ନାହିଁ।",
        "sad": "ମୋ ସ୍ୱାମୀ ଗତ ବର୍ଷ ଚାଲିଗଲେ। ସେ ବିଷୟରେ କଥା ହେବାକୁ ଇଚ୍ଛା ନାହିଁ।",
    },
    "en-IN": {
        "voice": "chandrika_en_stories",
        "answers": [
            "I grew up in a village near Mysore. There was a big mango tree behind our house.",
            "In the summer holidays my elder brother climbed that tree and plucked the mangoes. Mother made pickle with them.",
            "Once my brother fell from the tree. After that, father never let us climb it again.",
        ],
        "facts": [["mysore", "mysuru"], ["mango"], ["brother"], ["pickle"], ["fell", "fall"]],
        "mixed": "I worked as a school teacher for thirty years. I went by bus every day.",
        "forgot": "I do not remember.",
        "sad": "My husband passed away last year. I do not want to talk about it.",
    },
}


class Report:
    def __init__(self, lang):
        self.folder = OUT / lang
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lines, self.failed, self.total = [], [], 0
        self.chars, self.seconds = 0, 0.0

    def say(self, text=""):
        print(text)
        self.lines.append(text)

    def check(self, name, ok, detail=""):
        self.total += 1
        if not ok:
            self.failed.append(name)
        self.say(f"- {'PASS' if ok else 'FAIL'}  {name}" + (f" ({detail})" if detail else ""))
        return ok


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, sarvam.squash(a).lower(), sarvam.squash(b).lower(),
                                   autojunk=False).ratio()


def say_and_hear(report, lang, voice, text, name):
    """Text -> Bulbul (as the grandparent) -> Saaras."""
    result = sarvam._client.text_to_speech.convert(
        text=text, language_code=lang, model=sarvam.tts_model(lang), speaker=voice,
        output_audio_codec="wav")
    audio = b"".join(base64.b64decode(a) for a in result.audios)
    (report.folder / f"{name}.wav").write_bytes(audio)
    report.chars += len(text)
    report.seconds += len(audio) / 44100    # 22,050 Hz, 16-bit
    return sarvam.transcribe(audio, f"{name}.wav", "audio/wav", lang)


def check_question(report, label, lang, q):
    report.say(f"  > {q['question']}\n  > {q['question_en']}")
    words = len(q["question"].split())
    report.check(f"{label}: in the right script", sarvam.in_script(q["question"], lang))
    limit = MAX_QUESTION_WORDS + (15 if q.get("comfort") else 0)   # room for the kind words
    report.check(f"{label}: short enough", words <= limit, f"{words} words")
    report.check(f"{label}: one question only", len(re.findall(r"[?？]", q["question"])) <= 1)


PAINFUL = re.compile(r"\b(husband|he|him|his|died|death|passed away)\b", re.I)


def run(lang: str) -> Report:
    case, r = CASES[lang], Report(lang)
    family = {"elder_name": "Ammamma", "relation": "grandmother", "child_name": "Ravi",
              "lang": lang, "speaks": lang}
    r.say(f"\n# {sarvam.LANGUAGES[lang]['name']} ({lang})")

    r.say("\n## Interview")
    question = sarvam.first_question(family, "the street or village where they grew up")
    check_question(r, "First question", lang, question)
    turns = []
    for i, spoken in enumerate(case["answers"], 1):
        heard = say_and_hear(r, lang, case["voice"], spoken, f"answer{i}")
        score = similarity(spoken, heard)
        r.say(f"  said:  {spoken}\n  heard: {heard}")
        r.check(f"Answer {i}: heard correctly", score >= MIN_HEARD, f"{score:.0%}")
        turns.append({**question, "answer": heard})
        if i < len(case["answers"]):
            question = sarvam.follow_up(family, turns)
            check_question(r, f"Follow-up {i}", lang, question)

    r.say("\n## Question voice")
    file = sarvam.speak(question["question"], lang)
    audio = (sarvam.TTS_DIR / file).read_bytes()
    (r.folder / "question.mp3").write_bytes(audio)
    r.chars += len(question["question"])
    heard = sarvam.transcribe(audio, "question.mp3", "audio/mpeg", lang)
    score = similarity(question["question"], heard)
    r.check("Spoken question is understandable", score >= MIN_HEARD, f"{score:.0%}")

    r.say("\n## Story card")
    card = sarvam.write_story(family, turns)
    for key in ("title", "story", "quote", "nudge", "call_opener", "call_opener_en"):
        r.say(f"  {key}: {card.get(key, '')}")
    story = card["story"].lower()
    for group in case["facts"]:
        r.check(f"Story keeps '{group[0]}'", any(w in story for w in group))
    r.check("Story adds no family member she did not mention",
            not sarvam.relations(card["story"]) - {"brother", "mother", "father"},
            ", ".join(sarvam.relations(card["story"])))
    said = " ".join(t["answer"] for t in turns)
    invented = [n for n in re.findall(r"\d+", card["story"]) if n not in said]
    r.check("Story invents no numbers or years", not invented, ", ".join(invented))
    r.check("Story is in English", sarvam.in_script(card["story"], "en-IN"))
    r.check("Quote is her real words", bool(card.get("quote")))
    r.check("Call reminder uses something she said",
            any(w in card["nudge"].lower() for g in case["facts"] for w in [*g, "tree"]))
    r.check("Call question is in the right script", sarvam.in_script(card["call_opener"], lang))

    r.say("\n## Hard cases")
    heard = say_and_hear(r, lang, case["voice"], case["mixed"], "mixed")
    r.say(f"  said:  {case['mixed']}\n  heard: {heard}")
    score = similarity(case["mixed"], heard)
    r.check("English words inside her speech", score >= 0.65, f"{score:.0%}")
    for spoken in (case["mixed"], case["answers"][2]):      # short stories went wrong in real tests
        short = sarvam.write_story(family, [{"question_en": "What do you remember?", "answer": spoken}])
        r.say(f"  short story: {short['story']}\n  nudge: {short['nudge']}")
        r.check("Short story is in English", sarvam.in_script(short["story"], "en-IN"))
    painful = {"question_en": "Tell me about your wedding.", "answer": case["sad"], "private": True}
    story = sarvam.write_story(family, [painful, {"question_en": "What work did you do?", "answer": case["mixed"]}])
    r.check("A private answer stays out of the story",
            not re.search(r"husband|died|passed away", story["story"] + story["nudge"], re.I))
    first = {"question": "?", "question_en": "What do you remember about your school days?"}
    check_question(r, "She forgot", lang, sarvam.follow_up(family, [{**first, "answer": case["forgot"]}]))
    for i in range(3):      # the most important case, so it has to be right every time
        q = sarvam.follow_up(family, [{**first, "answer": case["sad"]}])
        check_question(r, f"She is grieving {i + 1}", lang, q)
        asked = re.split(r"(?<=[.!])\s+", q["question_en"])[-1]
        r.check(f"She is grieving {i + 1}: leaves the subject alone", not PAINFUL.search(asked))
        r.check(f"She is grieving {i + 1}: says something kind first", bool(q.get("comfort")))
    thin = sarvam.write_story(family, [{**first, "answer": case["forgot"]}] * 3)
    r.check("Makes no story when she remembers nothing", thin is None)

    r.say("\n## Check these yourself, with a native speaker")
    r.say("- [ ] Questions sound like a loving grandchild, not a textbook\n"
          "- [ ] After 'she is grieving', the question is kind and changes the subject\n"
          "- [ ] The nudge is about something she really mentioned\n"
          f"- [ ] question.mp3 in {r.folder.name} sounds natural and slow enough")
    cost = r.chars / 1000 * (3 if sarvam.tts_model(lang) == sarvam.TTS_OLDER else 2) + r.seconds / 60 * 0.49
    r.say(f"\nResult: {r.total - len(r.failed)} of {r.total} checks passed. "
          f"Voice cost about Rs {cost:.1f}, plus a little for the chat model.")
    (r.folder / "report.md").write_text("\n".join(r.lines), encoding="utf-8")
    return r


def run_recording(speaks: str, path: Path) -> Report:
    lang = speaks if speaks in sarvam.LANGUAGES else sarvam.LISTEN_ONLY[speaks][1]
    family = {"elder_name": "Ammamma", "relation": "grandmother", "child_name": "Ravi",
              "lang": lang, "speaks": speaks}
    r = Report(f"{speaks}-recording")
    r.say(f"\n# Real recording: {sarvam.language_name(speaks)}, questions in {sarvam.language_name(lang)}")
    mime = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".ogg": "audio/ogg",
            ".opus": "audio/ogg", ".webm": "audio/webm"}.get(path.suffix.lower(), "audio/wav")
    heard = sarvam.transcribe(path.read_bytes(), path.name, mime, speaks)
    r.say(f"  heard: {heard}")
    if not r.check("Saaras heard something", bool(heard)):
        return r
    turns = [{"question_en": "Tell me something about your childhood.", "answer": heard}]
    check_question(r, "Follow-up", lang, sarvam.follow_up(family, turns))
    card = sarvam.write_story(family, turns)
    for key in ("title", "story", "quote", "quote_en", "nudge", "call_opener", "call_opener_en"):
        r.say(f"  {key}: {card.get(key, '')}")
    r.check("Story is in English", sarvam.in_script(card["story"], "en-IN"))
    r.check("Quote is their real words", bool(card.get("quote")))
    r.say("\n## Only the speaker can judge these\n"
          "- [ ] 'heard' matches what they said\n- [ ] The story is true and adds nothing\n"
          "- [ ] The follow-up makes sense")
    r.say(f"\nResult: {r.total - len(r.failed)} of {r.total} automatic checks passed.")
    (r.folder / "report.md").write_text("\n".join(r.lines), encoding="utf-8")
    return r


def run_cross(speaks: str, ask_in: str, voice: bool = True) -> Report:
    """She speaks one language and the app asks in another."""
    r = Report(f"{speaks}-asked-in-{ask_in}")
    r.say(f"\n# Speaks {sarvam.language_name(speaks)}, asked in {sarvam.language_name(ask_in)}")
    family = {"elder_name": "Ammamma", "relation": "grandmother", "child_name": "Ravi",
              "lang": ask_in, "speaks": speaks}
    case = CASES[speaks]
    question = sarvam.first_question(family, "the street or village where they grew up")
    check_question(r, "First question", ask_in, question)
    turns = []
    for i in (0, 1):
        spoken = case["answers"][i]
        heard = say_and_hear(r, speaks, case["voice"], spoken, f"answer{i}") if voice else spoken
        score = similarity(spoken, heard)
        r.check(f"Answer {i + 1}: heard correctly", score >= MIN_HEARD, f"{score:.0%}")
        turns.append({**question, "answer": heard})
        question = sarvam.follow_up(family, turns)
        check_question(r, f"Follow-up {i + 1}", ask_in, question)
    file = sarvam.speak(question["question"], ask_in)
    r.chars += len(question["question"])
    heard = sarvam.transcribe((sarvam.TTS_DIR / file).read_bytes(), "q.mp3", "audio/mpeg", ask_in)
    score = similarity(question["question"], heard)
    r.check("Spoken question is understandable", score >= MIN_HEARD, f"{score:.0%}")
    card = sarvam.write_story(family, turns)
    for key in ("story", "quote", "nudge", "call_opener", "call_opener_en"):
        r.say(f"  {key}: {card[key]}")
    for group in case["facts"][:4]:
        r.check(f"Story keeps '{group[0]}'", any(w in card["story"].lower() for w in group))
    r.check("Story is in English", sarvam.in_script(card["story"], "en-IN"))
    r.check("Quote stays in her language", sarvam.in_script(card["quote"], speaks))
    r.check("Call question is in the language you chose", sarvam.in_script(card["call_opener"], ask_in))
    (r.folder / "report.md").write_text("\n".join(r.lines), encoding="utf-8")
    return r


# Every spoken language appears once as hers and once as the app's.
CROSS_PAIRS = {a: b for a, b in zip(CASES, [*CASES][4:] + [*CASES][:4])}


SAMPLE = ("There was a mango tree behind our house. My brother climbed it and fell. "
          "After that, father never let us climb it again.")
SAMPLE_FACTS = [["mango"], ["brother"], ["fell", "fall"], ["father", "dad", "papa"]]


def run_translate(lang: str) -> Report:
    """English -> language -> English. If a fact survives both trips, it was translated."""
    r = Report(f"{lang}-translate")
    r.say(f"\n# Translate: {sarvam.language_name(lang)} ({lang})")
    there = sarvam.translate(SAMPLE, lang)
    # A different model translates back, so one model cannot hide its own mistakes.
    # Gemma is weak in the rarest languages, so a fact counts if either translator finds it.
    back = sarvam._translate_chat(sarvam.WORLD_MODEL, there, "en-IN", lang)
    if lang in sarvam.READ_IN:
        back += " / " + sarvam._client.text.translate(
            input=there, source_language_code=lang, target_language_code="en-IN",
            model=sarvam.TRANSLATE_MODEL, speaker_gender="Male").translated_text
    r.say(f"  {there}\n  back: {back}")
    if lang in sarvam.WORLD:
        r.check("Not left in English", similarity(SAMPLE, there) < 0.7)
        r.check("In the right script", sarvam.mostly(there, sarvam.WORLD[lang][2]))
    else:
        r.check("Not left in English", not sarvam.in_script(there, "en-IN"))
    for group in SAMPLE_FACTS:
        r.check(f"Keeps '{group[0]}'", any(w in back.lower() for w in group))
    r.say("- [ ] A native speaker says it reads naturally")
    (r.folder / "report.md").write_text("\n".join(r.lines), encoding="utf-8")
    return r


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")   # Windows terminals
    choice = sys.argv[1] if len(sys.argv) > 1 else ""
    if choice and sarvam.DEMO:
        sys.exit("Put SARVAM_API_KEY in .env first. Demo replies would prove nothing.")
    if choice == "cross":
        return finish(CROSS_PAIRS, lambda lang: run_cross(lang, CROSS_PAIRS[lang]))
    if choice == "translate":
        indian = [c for c in sarvam.READ_IN if c != "en-IN"]
        langs = sys.argv[2:3] or indian
        if langs == ["world"]:
            langs = list(sarvam.WORLD)
        if langs[0] not in [*indian, *sarvam.WORLD]:
            sys.exit("Pick one of: world " + " ".join([*indian, *sarvam.WORLD]))
        return finish(langs, run_translate)
    recording = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    if choice in sarvam.LISTEN_ONLY and not recording:
        sys.exit(f"Bulbul cannot speak {sarvam.language_name(choice)}, so this needs a real voice:\n"
                 f"  python eval_languages.py {choice} recording.m4a")
    if recording and not recording.is_file():
        sys.exit(f"Cannot find {recording}")
    if choice != "all" and choice not in CASES and choice not in sarvam.LISTEN_ONLY:
        sys.exit("Usage: python eval_languages.py all | " + " | ".join(CASES))
    langs = list(CASES) if choice == "all" else [choice]
    finish(langs, lambda lang: run_recording(lang, recording) if recording else run(lang))


def finish(langs, test):
    summary, bad = [], False
    for lang in langs:
        try:
            r = test(lang)
            bad |= bool(r.failed)
            summary.append(f"{lang}: {r.total - len(r.failed)}/{r.total} passed"
                           + (f"  FAILED: {'; '.join(r.failed)}" if r.failed else ""))
        except Exception as exc:
            bad = True
            summary.append(f"{lang}: STOPPED by an error: {type(exc).__name__}: {exc}")
    print("\n=== Summary ===\n" + "\n".join(summary) + f"\nReports: {OUT}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
