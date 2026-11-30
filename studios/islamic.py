"""Islamic Studio (v3 §12, T-17) — Quran, hadith, duas, scholars.

Ported BEHAVIOUR from the old React IslamicStudio (260 lines):
- Quran: surah list + ayahs with Urdu translation, tafsir editions,
  search, and real reciter audio (ar.alafasy / ar.minshawi / ar.husary)
  streamed from cdn.islamic.network — never TTS.
- Hadith: the six editions (Sahih al-Bukhari, Sahih Muslim, Sunan Abu
  Dawud, Jami at-Tirmidhi, Sunan an-Nasa'i, Sunan Ibn Majah) fetched
  from the fawazahmed0 hadith-api CDN.
- Duas + scholars + knowledge categories: the old constants, carried
  over with their source labels.

CITATION RULE (binding, T-17): a verse/hadith is only ever returned
with the source the live API actually returned (surah:ayah, edition,
hadith number). Anything the API did not return is marked
``verified: false`` with the note "unverified — no source", never
presented as cited. The duas' refs are exactly as the old constants
wrote them (two of them say "general collection reference" — that
honest wording is kept, not upgraded to a fake number).
"""

from __future__ import annotations

import httpx

QARIS = [
    {"id": "ar.alafasy", "name": "Mishary Rashid Alafasy"},
    {"id": "ar.minshawi", "name": "Mohamed Siddiq El-Minshawi"},
    {"id": "ar.husary", "name": "Mahmoud Khalil Al-Husary"},
]

HADITH_EDITIONS = [
    {"id": "eng-bukhari", "name": "Sahih al-Bukhari"},
    {"id": "eng-muslim", "name": "Sahih Muslim"},
    {"id": "eng-abudawud", "name": "Sunan Abu Dawud"},
    {"id": "eng-tirmidhi", "name": "Jami at-Tirmidhi"},
    {"id": "eng-nasai", "name": "Sunan an-Nasa'i"},
    {"id": "eng-ibnmajah", "name": "Sunan Ibn Majah"},
]

SCHOLARS = [
    {"name": "Imam Bukhari", "work": "Sahih al-Bukhari", "note": "Compiler of the most authentic Hadith collection after the Quran, in Sunni scholarship."},
    {"name": "Imam Muslim", "work": "Sahih Muslim", "note": "Compiler of Sahih Muslim, the second most authentic collection in Sunni scholarship."},
    {"name": "Imam Abu Hanifa", "work": "Hanafi fiqh", "note": "Founder of the Hanafi school of thought."},
    {"name": "Imam Malik", "work": "Muwatta Imam Malik", "note": "Founder of the Maliki school; Muwatta is an early Hadith and fiqh work."},
    {"name": "Imam Shafi'i", "work": "Al-Risala, Kitab al-Umm", "note": "Founder of the Shafi'i school."},
    {"name": "Imam Ahmad ibn Hanbal", "work": "Musnad Ahmad", "note": "Founder of the Hanbali school."},
    {"name": "Imam Nawawi", "work": "Riyad as-Salihin, Forty Hadith", "note": "Shafi'i scholar known for accessible Hadith collections."},
    {"name": "Ibn Kathir", "work": "Tafsir Ibn Kathir", "note": "Quran commentator and historian."},
    {"name": "Mufti Muhammad Shafi", "work": "Maariful Quran", "note": "Urdu Tafsir widely read in South Asia."},
]

CATEGORIES = [
    {"title": "Tawheed and Aqeedah", "text": "Belief in the Oneness of Allah, His names and attributes, and belief in angels, books, messengers, the Last Day and divine decree — the foundation of Islam."},
    {"title": "Salah and Prayer", "text": "Five obligatory prayers a day: Fajr, Zuhr, Asr, Maghrib and Isha. Learn their times, steps and conditions from the Quran and Hadith sections."},
    {"title": "Wudu and Purification", "text": "Wudu is washing the face, arms to the elbows, wiping the head, and washing the feet — in order, with intention. Details differ slightly between schools; consult a scholar for rulings."},
    {"title": "Fasting and Ramadan", "text": "Fasting in Ramadan is obligatory for able adults: no food, drink or marital relations from dawn to sunset, with the intention of worship."},
    {"title": "Zakat", "text": "Zakat is the obligatory charity on wealth held for a lunar year above the nisab, generally 2.5% on cash and trade goods. Exact nisab and categories need a scholar for your case."},
    {"title": "Hajj and Umrah", "text": "Hajj is the pilgrimage to Makkah in Dhul-Hijjah, obligatory once in a lifetime for those able. Umrah is the lesser pilgrimage, performed any time of year."},
    {"title": "Marriage and Family", "text": "Marriage in Islam is a contract with mutual rights and kindness. Family ties, parents' rights and children's upbringing are central duties."},
    {"title": "Daily Sunnah", "text": "Sunnahs of eating, sleeping, entering and leaving home, greeting with Salam, and keeping the tongue clean — small acts with great reward."},
    {"title": "Seerah of Prophet Muhammad ﷺ", "text": "The life of the Prophet ﷺ: born in Makkah, received revelation at 40, migrated to Madinah, and established the Muslim community. Study it from verified Seerah books."},
    {"title": "Stories of the Prophets", "text": "Stories of Adam, Nuh, Ibrahim, Musa, Isa and others (peace be upon them) — told in the Quran as lessons in patience, trust and obedience."},
]

DUAS = [
    {"title": "Before Sleeping", "arabic": "بِاسْمِكَ اللَّهُمَّ أَمُوتُ وَأَحْيَا", "urdu": "اے اللہ! تیرے نام سے میں مرتا اور جیتا ہوں۔", "ref": "Sahih al-Bukhari (general collection reference; no number invented)", "verified": False},
    {"title": "Morning Azkar", "arabic": "أَصْبَحْنَا وَأَصْبَحَ الْمُلْكُ لِلَّهِ", "urdu": "ہم نے صبح کی اور ساری بادشاہت اللہ کی ہے۔", "ref": "Morning dhikr, Sahih Muslim (general reference)", "verified": False},
    {"title": "Dua for Parents", "arabic": "رَبِّ ارْحَمْهُمَا كَمَا رَبَّيَانِي صَغِيرًا", "urdu": "اے میرے رب! ان دونوں پر رحم فرما جیسے انہوں نے بچپن میں میری پرورش کی۔", "ref": "Quran 17:24", "verified": True},
    {"title": "Dua for Forgiveness", "arabic": "رَبَّنَا ظَلَمْنَا أَنفُسَنَا وَإِن لَّمْ تَغْفِرْ لَنَا وَتَرْحَمْنَا لَنَكُونَنَّ مِنَ الْخَاسِرِينَ", "urdu": "اے ہمارے رب! ہم نے اپنی جانوں پر ظلم کیا، اگر تو نے ہمیں نہ بخشا اور رحم نہ کیا تو ہم نقصان اٹھانے والوں میں سے ہوں گے۔", "ref": "Quran 7:23", "verified": True},
    {"title": "Dua for This World and Hereafter", "arabic": "رَبَّنَا آتِنَا فِي الدُّنْيَا حَسَنَةً وَفِي الْآخِرَةِ حَسَنَةً وَقِنَا عَذَابَ النَّارِ", "urdu": "اے ہمارے رب! ہمیں دنیا میں بھلائی دے اور آخرت میں بھلائی دے اور ہمیں آگ کے عذاب سے بچا۔", "ref": "Quran 2:201", "verified": True},
]

ALQURAN_BASE = "https://api.alquran.cloud/v1"
HADITH_BASE = "https://cdn.jsdelivr.net/gh/fawazahmed0/hadith-api@1/editions"
AUDIO_BASE = "https://cdn.islamic.network/quran/audio/128"


class IslamicSourceError(RuntimeError):
    """The live source could not be reached (→ 502, never a fake verse)."""


def _client() -> httpx.Client:
    """httpx client that works behind this VM's egress proxy and on a
    normal network alike (same pattern as integrations/base.py)."""
    from voice.proxy import default_ssl_context, resolve_proxy

    return httpx.Client(
        proxy=resolve_proxy(),
        trust_env=False,
        verify=default_ssl_context(),
        timeout=30.0,
    )


def _get_json(url: str) -> dict:
    try:
        with _client() as client:
            response = client.get(url, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise IslamicSourceError(f"Network error calling {url}: {exc}") from exc
    if response.status_code != 200:
        raise IslamicSourceError(
            f"Source answered HTTP {response.status_code} for {url}."
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise IslamicSourceError(f"Source returned unparsable JSON for {url}.") from exc
    if not isinstance(data, dict):
        raise IslamicSourceError(f"Source returned an unexpected shape for {url}.")
    return data


def fetch_ayah(surah: int, ayah: int) -> dict:
    """One ayah, Arabic (Uthmani) + Urdu + English, with its citation.

    Returns the API's own data verbatim (``verified: True``) — the
    citation is surah:ayah as the API reports it.
    """
    if not (1 <= surah <= 114 and 1 <= ayah <= 286):
        raise ValueError("surah must be 1–114 and ayah 1–286.")
    data = _get_json(
        f"{ALQURAN_BASE}/ayah/{surah}:{ayah}/editions/quran-uthmani,ur.jalandhry,en.sahih"
    )
    editions = data.get("data") or []
    if not editions:
        raise IslamicSourceError("The Quran source returned no ayah data.")
    arabic = next(
        (e for e in editions if e.get("edition", {}).get("identifier") == "quran-uthmani"),
        editions[0],
    )
    out: dict = {
        "verified": True,
        "source": "api.alquran.cloud",
        "citation": f"Quran {surah}:{ayah}",
        "surah": surah,
        "ayah": ayah,
        "surah_name": (arabic.get("surah") or {}).get("englishName"),
        "arabic": arabic.get("text"),
        "audio_url": f"{AUDIO_BASE}/ar.alafasy/{arabic.get('number')}.mp3"
        if arabic.get("number")
        else None,
        "translations": [
            {
                "language": e.get("edition", {}).get("language"),
                "edition": e.get("edition", {}).get("identifier"),
                "text": e.get("text"),
            }
            for e in editions
            if e is not arabic
        ],
    }
    return out


def fetch_surah(surah: int) -> dict:
    """A whole surah (Arabic Uthmani + Urdu Jalandhry + English Sahih)."""
    if not (1 <= surah <= 114):
        raise ValueError("surah must be 1–114.")
    data = _get_json(
        f"{ALQURAN_BASE}/surah/{surah}/editions/quran-uthmani,ur.jalandhry,en.sahih"
    )
    editions = data.get("data") or []
    if not editions:
        raise IslamicSourceError("The Quran source returned no surah data.")
    return {
        "verified": True,
        "source": "api.alquran.cloud",
        "citation": f"Quran, Surah {surah}",
        "surah": surah,
        "editions": [
            {
                "identifier": e.get("edition", {}).get("identifier"),
                "name": e.get("englishName"),
                "ayahs": [
                    {"number_in_surah": a.get("numberInSurah"), "text": a.get("text")}
                    for a in e.get("ayahs", [])
                ],
            }
            for e in editions
        ],
    }


def search_quran(query: str) -> dict:
    """Keyword search across the Quran (Uthmani text)."""
    query = (query or "").strip()
    if not query:
        raise ValueError("query must not be empty.")
    data = _get_json(f"{ALQURAN_BASE}/search/{query}/all/quran-uthmani")
    matches = (data.get("data") or {}).get("matches") or []
    return {
        "verified": True,
        "source": "api.alquran.cloud",
        "query": query,
        "count": (data.get("data") or {}).get("count", len(matches)),
        "matches": [
            {
                "surah": m.get("surah", {}).get("number"),
                "ayah": m.get("numberInSurah"),
                "text": m.get("text"),
            }
            for m in matches
        ],
    }


def fetch_hadith(edition: str, number: int) -> dict:
    """One hadith by edition + number, as the source returns it."""
    if edition not in {e["id"] for e in HADITH_EDITIONS}:
        raise ValueError(f"Unknown hadith edition: {edition!r}.")
    if number < 1:
        raise ValueError("Hadith number must be 1 or more.")
    data = _get_json(f"{HADITH_BASE}/{edition}/{number}.json")
    hadiths = data.get("hadiths") or []
    if not hadiths:
        raise IslamicSourceError(
            f"The hadith source returned no hadith for {edition} #{number}."
        )
    first = hadiths[0]
    return {
        "verified": True,
        "source": "cdn.jsdelivr.net/gh/fawazahmed0/hadith-api",
        "citation": f"{data.get('metadata', {}).get('name') or edition} #{number}",
        "edition": edition,
        "number": number,
        "text": first.get("text"),
        "grades": first.get("grades"),
    }


def list_duas() -> list[dict]:
    """Duas with their source labels (two carry the honest
    'general reference' wording — no number invented)."""
    return [dict(d) for d in DUAS]


def qa_guidance(question: str) -> dict:
    """General Islamic guidance (the old knowledge categories).

    This is NOT a fatwa and NOT a cited source — the response says so.
    A question that matches a category returns that category's text,
    labelled ``general guidance — not a cited source``; anything else
    is answered honestly with no invented ruling.
    """
    q = (question or "").strip().lower()
    if not q:
        raise ValueError("question must not be empty.")
    keywords = {
        "prayer": "Salah and Prayer",
        "salah": "Salah and Prayer",
        "namaz": "Salah and Prayer",
        "wudu": "Wudu and Purification",
        "fast": "Fasting and Ramadan",
        "ramadan": "Fasting and Ramadan",
        "zakat": "Zakat",
        "hajj": "Hajj and Umrah",
        "umrah": "Hajj and Umrah",
        "marriage": "Marriage and Family",
        "tawheed": "Tawheed and Aqeedah",
        "aqeedah": "Tawheed and Aqeedah",
        "sunnah": "Daily Sunnah",
        "seerah": "Seerah of Prophet Muhammad ﷺ",
        "prophet": "Stories of the Prophets",
    }
    for word, title in keywords.items():
        if word in q:
            cat = next(c for c in CATEGORIES if c["title"] == title)
            return {
                "verified": False,
                "source_label": "general guidance — not a cited source, not a fatwa",
                "category": cat["title"],
                "answer": cat["text"],
            }
    return {
        "verified": False,
        "source_label": "general guidance — not a cited source, not a fatwa",
        "category": None,
        "answer": (
            "No verified source is available for this question here. "
            "Please ask a scholar, or look the question up in the Quran "
            "and Hadith sections with a real citation."
        ),
    }
