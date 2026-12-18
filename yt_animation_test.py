"""
India-only Mystery / Dark-History YouTube Shorts autobot  (PRO VERSION)

Kya badla hai (short me):
- 4-channel caption bug fix (pehle caption layer poori video ko kaala/kharab kar sakti thi)
- Caption: ab Devanagari sahi shape hota hai (RAQM), clean white + yellow active word, safe zone me
- Captions ke words ab narration text se aate hain (Whisper sirf timing deta hai) -> spelling galat nahi
- Cinematic color grade + vignette + har cut par alternate zoom-in / zoom-out (Ken Burns)
- Zoom ab center se hota hai (pehle top-left se khiskta tha)
- Har scene me 1-2 alag Pexels clips, same clip dobara use nahi hota
- Landscape clip ko zabardasti stretch/blur nahi karta; portrait ko priority
- SFX/BGM volume professional level par (voice sabse upar), SFX har scene me nahi
- BGM / SFX file na ho to automatic synthetic bana leta hai (silent video nahi banega)
- Foreign-term filter ab word-boundary se (pehle "comparison" me "paris" milne se story reject hoti thi)
- Thumbnail ab stretch nahi hota
- Linux (GitHub Actions) par font / emoji sahi load hote hain
"""
import os
import sys
import json
import random
import asyncio
import math
import time
import re
import glob
import wave
from functools import lru_cache
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import requests
from dotenv import load_dotenv
from groq import Groq
import edge_tts
import numpy as np
from moviepy import (
    VideoFileClip,
    AudioFileClip,
    ImageClip,
    CompositeAudioClip,
    CompositeVideoClip,
    concatenate_videoclips,
    concatenate_audioclips,
)
import moviepy.video.fx as vfx
import moviepy.audio.fx as afx

from PIL import Image, ImageDraw, ImageFont, ImageFilter, features

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request


# ============================================================
# CONFIG
# ============================================================

load_dotenv()

GROQ_KEY = os.getenv("GROQ_API_KEY")
PEXELS_API_KEY = os.getenv("PEXELS_API_KEY")
ELEVENLABS_KEY = os.getenv("ELEVENLABS_API_KEY")
ELEVENLABS_VOICE_ID = os.getenv("ELEVENLABS_VOICE_ID", "21m00Tcm4TlvDq8ikWAM")

if not GROQ_KEY:
    raise ValueError("GROQ_API_KEY missing.")
if not PEXELS_API_KEY:
    raise ValueError("PEXELS_API_KEY missing.")

groq_client = Groq(api_key=GROQ_KEY)

OUTPUT_DIR = Path("output")
CLIPS_DIR = OUTPUT_DIR / "clips"
AUDIO_DIR = OUTPUT_DIR / "audio"
THUMBNAIL_DIR = OUTPUT_DIR / "thumbnails"
SFX_DIR = Path("sfx")
FONT_CACHE_DIR = Path("fonts")

for _folder in (OUTPUT_DIR, CLIPS_DIR, AUDIO_DIR, THUMBNAIL_DIR, SFX_DIR, FONT_CACHE_DIR):
    _folder.mkdir(parents=True, exist_ok=True)

TOKEN_FILE = Path("token.json")
CLIENT_SECRET_FILE = Path("client_secret.json")
USED_TOPICS_FILE = Path("used_topics.json")
LOCAL_NOTO_FONT = FONT_CACHE_DIR / "NotoSansDevanagari-Bold.ttf"

VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 30

VOICE = "hi-IN-MadhurNeural"
VOICE_RATE = "+8%"
VOICE_PITCH = "-2Hz"

YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube.upload"

MAX_SHORT_DURATION = 59.0
SCENE_COUNT = 7

YOUTUBE_UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024
YOUTUBE_UPLOAD_MAX_RETRIES = 6

MAX_FULL_VIDEO_ATTEMPTS = 4
MAX_PEXELS_QUERY_ATTEMPTS = 8

# Audio mix (voice sabse upar rehni chahiye)
SFX_BASE_VOLUME = 0.30
BGM_VOLUME = 0.10
MAX_SFX_DURATION = 1.3

# Captions
CAP_W, CAP_H = 1000, 300
CAP_TOP = 1080              # Shorts UI ke neeche wali jagah se upar (safe zone)
CAPTION_CHUNK = 3
YELLOW = (255, 214, 0, 255)
WHITE = (255, 255, 255, 255)

SFX_NAMES = {"whoosh", "impact", "heartbeat", "hit"}


# ============================================================
# TOPICS (sirf specific, real Indian places - vague topics hata diye
# kyunki AI unpar jhoot/hallucination karta tha)
# ============================================================

MYSTERY_TOPICS = [
    "Bhangarh Fort Rajasthan mystery",
    "Kuldhara abandoned village Rajasthan mystery",
    "Roopkund skeleton lake Uttarakhand mystery",
    "Konark Sun Temple Odisha mystery",
    "Meenakshi Temple Madurai hidden history",
    "Ellora Caves Maharashtra unexplained mystery",
    "Ajanta Caves Maharashtra hidden history",
    "Golconda Fort Hyderabad secret tunnels",
    "Daulatabad Fort Maharashtra secret history",
    "Lepakshi Temple Andhra Pradesh mystery",
    "Padmanabhaswamy Temple Kerala hidden history",
    "Jagannath Temple Puri unexplained mystery",
    "Brihadeeswarar Temple Tamil Nadu mystery",
    "Rani ki Vav Gujarat hidden history",
    "Lothal Gujarat ancient civilization mystery",
    "Dholavira Gujarat ancient city mystery",
    "Nalanda Bihar ancient university mystery",
    "Vikramshila Bihar ancient university mystery",
    "Sanchi Stupa Madhya Pradesh hidden history",
    "Khajuraho Madhya Pradesh hidden history",
    "Hampi Karnataka lost city mystery",
    "Vijayanagara Empire mystery",
    "Shani Shingnapur Maharashtra mystery",
    "Kailasa Temple Ellora construction mystery",
    "Iron Pillar Delhi rust mystery",
    "Agrasen ki Baoli Delhi mystery",
    "Jaisalmer Fort Rajasthan hidden history",
    "Kumbhalgarh Fort Rajasthan secret history",
    "Mehrangarh Fort Rajasthan mystery",
    "Chittorgarh Fort Rajasthan hidden history",
    "Amer Fort Jaipur secret passage mystery",
    "Subhas Chandra Bose historical mystery",
    "Lal Bahadur Shastri historical mystery",
    "Qutub Minar Delhi hidden history",
    "Red Fort Delhi hidden history",
]


# ============================================================
# INDIA VALIDATION (word-boundary - false positive nahi aayega)
# ============================================================

FORBIDDEN_FOREIGN_TERMS = [
    "bermuda", "dyatlov", "roanoke", "mary celeste", "tutankhamun", "egypt",
    "egyptian", "nazca", "antikythera", "voynich", "oak island", "atlantis",
    "stonehenge", "jack the ripper", "amelia earhart", "pompeii",
    "roman empire", "viking", "new york", "london", "paris", "japan",
    "china", "greece", "mesopotamia",
]
FOREIGN_RE = re.compile(
    r"\b(" + "|".join(re.escape(t) for t in FORBIDDEN_FOREIGN_TERMS) + r")\b",
    re.IGNORECASE,
)

INDIA_TERMS = [
    "india", "indian", "rajasthan", "delhi", "uttarakhand", "odisha",
    "karnataka", "kerala", "tamil", "andhra", "telangana", "maharashtra",
    "gujarat", "bihar", "madhya pradesh", "bengal", "punjab", "assam", "goa",
    "hampi", "varanasi", "jaipur", "agra", "hyderabad", "mumbai", "kolkata",
    "chennai", "puri", "konark",
]

NOISE_WORDS = {
    "mystery", "hidden", "history", "unexplained", "secret", "forgotten",
    "unsolved", "historical", "folklore",
}


def ensure_india_query(query):
    query = re.sub(r"[^\x00-\x7F]+", " ", str(query or ""))
    query = " ".join(query.split())
    if not query:
        query = "ancient monument"
    if FOREIGN_RE.search(query):
        raise ValueError(f"Non-Indian visual query rejected: {query}")
    if not any(term in query.lower() for term in INDIA_TERMS):
        query = f"India {query}"
    return query


# ============================================================
# USED TOPIC TRACKING
# ============================================================

def normalize_topic(topic):
    return " ".join(str(topic or "").strip().lower().split())


def load_used_topics():
    if not USED_TOPICS_FILE.exists():
        return set()
    try:
        with open(USED_TOPICS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        topics = data.get("topics", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        return {normalize_topic(t) for t in topics if str(t).strip()}
    except Exception as e:
        print("⚠️ Could not read used_topics.json:", e)
        return set()


def save_used_topics(used_topics):
    data = {
        "topics": sorted({normalize_topic(t) for t in used_topics if str(t).strip()}),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    tmp = USED_TOPICS_FILE.with_suffix(".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp.replace(USED_TOPICS_FILE)
    except Exception as e:
        print("⚠️ Could not save used_topics.json:", e)


def mark_topic_used(topic):
    used = load_used_topics()
    used.add(normalize_topic(topic))
    save_used_topics(used)
    print(f"💾 Topic saved to {USED_TOPICS_FILE}: {topic}")


def choose_unused_topic():
    used = load_used_topics()
    available = [t for t in MYSTERY_TOPICS if normalize_topic(t) not in used]
    print(f"📚 Topic history: {len(used)} used / {len(MYSTERY_TOPICS)} total")
    if not available:
        raise RuntimeError(
            "\n❌ SAARE TOPICS USE HO CHUKE HAIN.\n"
            f"Naye topics MYSTERY_TOPICS me add karo ya {USED_TOPICS_FILE} reset karo."
        )
    topic = random.choice(available)
    print(f"🆕 Unused topic selected: {topic}")
    return topic


# ============================================================
# SFX LOGIC
# ============================================================

def choose_sfx_from_story(narration, reason="", emotion="", reaction="", purpose=""):
    text = " ".join(str(x or "") for x in (narration, reason, emotion, reaction, purpose)).lower()
    groups = [
        ("impact", ["खुलासा", "सच", "चौंक", "हैरान", "पता चला", "खोज", "reveal", "shock", "discover", "truth"]),
        ("hit", ["अचानक", "धमाका", "हमला", "खतरा", "मौत", "सुनसान", "sudden", "attack", "danger", "death"]),
        ("heartbeat", ["डर", "रहस्य", "अनसुलझा", "अंधेरा", "रात", "खौफ", "mystery", "fear", "unknown"]),
        ("whoosh", ["फिर", "सुराग", "रास्ता", "दरवाजा", "सुरंग", "अंदर", "clue", "tunnel", "door"]),
    ]
    for name, words in groups:
        if any(w in text for w in words):
            return name
    return "whoosh"


INTENSITY = {"heartbeat": 0.9, "whoosh": 0.9, "impact": 1.2, "hit": 1.0}


# ============================================================
# STORY VALIDATION + SEO
# ============================================================

def validate_story(data, expected_topic):
    if not isinstance(data, dict):
        raise ValueError("AI response is not a JSON object.")

    scenes = data.get("scenes", [])
    if not isinstance(scenes, list) or len(scenes) != SCENE_COUNT:
        raise ValueError(f"Expected exactly {SCENE_COUNT} scenes, got {len(scenes) if isinstance(scenes, list) else 'invalid'}")

    total_words = 0
    for i, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict):
            raise ValueError("Invalid scene object.")
        narration = str(scene.get("narration", "")).strip()
        if len(narration) < 8:
            raise ValueError(f"Scene {i} narration empty.")
        scene["narration"] = narration
        scene["scene_number"] = i
        total_words += len(narration.split())

        try:
            scene["pexels_query"] = ensure_india_query(scene.get("pexels_query", ""))
        except ValueError:
            scene["pexels_query"] = "India ancient monument"

        sfx = str(scene.get("sfx", "") or "").lower().strip()
        if sfx not in SFX_NAMES and sfx != "none":
            sfx = choose_sfx_from_story(
                narration, scene.get("sfx_reason"), scene.get("emotion"),
                scene.get("reaction"), scene.get("scene_purpose"),
            )
        scene["sfx"] = sfx
        scene.pop("caption", None)

    if total_words > 150:
        raise ValueError(f"Script too long ({total_words} words) for a Short.")
    if total_words < 60:
        raise ValueError(f"Script too short ({total_words} words).")

    hook = str(data.get("hook", "")).strip() or scenes[0]["narration"]
    words = hook.split()
    if len(words) > 16:
        hook = " ".join(words[:16]).rstrip(" ,.!?") + "?"
    scenes[0]["narration"] = hook
    data["hook"] = hook
    data["topic"] = expected_topic
    return data


def clean_hashtag(value):
    value = "".join(c for c in str(value or "").replace("#", "") if c.isalnum() or c == "_")
    return f"#{value}" if value else ""


def _dedupe(items, key=str.lower):
    seen, out = set(), []
    for item in items:
        if item and key(item) not in seen:
            seen.add(key(item))
            out.append(item)
    return out


def normalize_seo(data, topic):
    seo = data.get("seo") if isinstance(data.get("seo"), dict) else {}
    title = str(seo.get("title") or data.get("title") or f"{topic} | Indian Mystery #Shorts").strip()
    description = str(seo.get("description") or data.get("description") or "").strip()

    tags = [str(t).strip() for t in (seo.get("tags") if isinstance(seo.get("tags"), list) else [])]
    tags += ["Indian Mystery", "Indian History", "India Facts", "Hindi Facts", "Hindi Mystery", topic]
    tags = _dedupe(tags)[:30]

    hashtags = [clean_hashtag(h) for h in (seo.get("hashtags") if isinstance(seo.get("hashtags"), list) else [])]
    hashtags += ["#Shorts", "#IndianMystery", "#IndianHistory", "#IndiaFacts"]
    hashtags = _dedupe(hashtags)

    hashtag_text = " ".join(hashtags[:12])
    if hashtag_text and hashtag_text.lower() not in description.lower():
        description = description.rstrip() + "\n\n" + hashtag_text

    title = title[:100]
    data["seo"] = {"title": title, "description": description, "tags": tags, "hashtags": hashtags}
    data["title"] = title
    data["description"] = description
    return data


# ============================================================
# STORY GENERATOR
# ============================================================

SCHEMA = """
{
  "topic": "__TOPIC__",
  "title": "... #Shorts",
  "description": "...",
  "hook": "...",
  "scenes": [
    {
      "scene_number": 1,
      "narration": "...",
      "pexels_query": "ancient stone fort",
      "sfx": "heartbeat",
      "sfx_reason": "suspenseful opening",
      "emotion": "fear",
      "reaction": "curiosity",
      "scene_purpose": "hook"
    }
  ],
  "seo": {
    "title": "... #Shorts",
    "description": "...",
    "tags": ["...", "..."],
    "hashtags": ["#...", "#..."]
  }
}
"""


def generate_mystery_story():
    topic = choose_unused_topic()
    print("\n" + "=" * 75)
    print("🧠 GENERATING HIGH-RETENTION MYSTERY SHORT")
    print("🎯 Topic:", topic)
    print("=" * 75)

    prompt = f"""
You are a top Hindi YouTube Shorts scriptwriter, an Indian history researcher and an SEO specialist.
INDIA ONLY. TOPIC: {topic}

Write ONE factual, gripping Hindi YouTube Short script. Exactly {SCENE_COUNT} scenes.
Total narration: 95-130 Hindi words (about 35-45 seconds when spoken).

LANGUAGE
- Simple, spoken Hindi in Devanagari (like a good storyteller talking to a friend).
- Short punchy sentences. No difficult Sanskritized words. No English words except unavoidable names (write names in Devanagari).
- Write years and numbers in Hindi words so the voice pronounces them naturally.
- No emojis, no hashtags, no stage directions inside narration.

STRUCTURE
1. HOOK (8-12 words, about 3 seconds): the strongest curiosity gap, mention a specific Indian place/object. 
   Never start with greetings, "आज हम बात करेंगे", "क्या आप जानते हैं", "दोस्तों".
2. Setup: where/what, why it is strange (14-24 words).
3-4. Clue chain: one concrete documented fact per scene (14-24 words each).
5. The strongest documented revelation (14-24 words).
6. Theories / folklore, clearly labelled as such (14-24 words).
7. Closing: an unanswered question that makes people comment (10-20 words).
"hook" MUST be exactly the same text as scenes[0].narration.

FACTUAL RULES
Only established facts as facts. For uncertain claims use: "एक सिद्धांत के अनुसार...", "कुछ इतिहासकार मानते हैं...",
"लोककथाओं के अनुसार...", "आज तक इसका पक्का जवाब नहीं मिला...".
NEVER invent dates, people, discoveries, quotes, scientific or archaeological claims. Separate folklore from history.

VISUALS (very important for quality)
"pexels_query" = ENGLISH, 2-4 words, generic and FILMABLE stock footage that matches that scene's mood.
Good: "ancient stone fort", "old temple carvings", "dark cave entrance", "desert ruins sunset", "foggy mountain road",
"old manuscript pages", "aerial ancient city", "candle flame dark", "stone corridor", "river ghat sunrise".
Bad: proper names, long sentences, Hindi text. Every scene must use a DIFFERENT visual idea.
Everything must look Indian; never request foreign visuals.

SFX (use sparingly like a professional editor)
Allowed: whoosh, impact, heartbeat, hit, none.
Use a sound on at most 4 of 7 scenes. "impact" at most once (the big reveal). Others "none".

SEO (specific to this video)
title: Hindi, curiosity-driven, honest, max 100 chars, includes #Shorts.
description: Hindi, 100-180 words, summarises the real story, natural keywords, hashtags at end.
tags: 12-25 search tags. hashtags: 6-12.

Return ONLY valid JSON in exactly this shape (7 scenes, no caption fields):
{SCHEMA.replace("__TOPIC__", topic)}
"""

    response = groq_client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[
            {"role": "system", "content": "You are a factual, high-retention Hindi Indian-history YouTube Shorts writer and SEO specialist. Output valid JSON only."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.7,
        response_format={"type": "json_object"},
    )

    data = json.loads(response.choices[0].message.content)
    data = validate_story(data, topic)
    data = normalize_seo(data, topic)

    print("\n🔥 HOOK:", data["hook"])
    print("🎬 TITLE:", data["seo"]["title"])
    print("💥 SFX PLAN:", [s["sfx"] for s in data["scenes"]])
    return data


# ============================================================
# PEXELS
# ============================================================

USED_VIDEO_IDS = set()


def _pick_file(video, portrait):
    best, best_score = None, None
    for f in video.get("video_files", []):
        link, w, h = f.get("link"), f.get("width") or 0, f.get("height") or 0
        if not link or f.get("file_type", "video/mp4") != "video/mp4":
            continue
        if portrait:
            if h < 1280:
                continue
            score = abs(h - 1920)
        else:
            if h < 1080 or h > 1440:
                continue
            score = -h  # landscape: jitna high-res utna better (crop hota hai)
        if best is None or score < best_score:
            best, best_score = {"url": link, "width": w, "height": h}, score
    return best


def pexels_candidates(query):
    query = ensure_india_query(query)
    print(f"🔎 PEXELS: {query}")
    results = []
    for orientation in ("portrait", "landscape"):
        for attempt in range(1, 4):
            try:
                r = requests.get(
                    "https://api.pexels.com/videos/search",
                    headers={"Authorization": PEXELS_API_KEY, "User-Agent": "Mozilla/5.0"},
                    params={"query": query, "per_page": 15, "orientation": orientation, "size": "medium"},
                    timeout=(20, 45),
                )
                if r.status_code != 200:
                    print(f"❌ Pexels error {r.status_code}")
                    if r.status_code in {429, 500, 502, 503, 504}:
                        time.sleep(2 * attempt)
                        continue
                    break
                for v in r.json().get("videos", []):
                    if v.get("id") in USED_VIDEO_IDS or (v.get("duration") or 0) < 3:
                        continue
                    pick = _pick_file(v, orientation == "portrait")
                    if pick:
                        pick.update(id=v.get("id"), duration=v.get("duration", 0))
                        results.append(pick)
                break
            except Exception as e:
                print(f"⚠️ Pexels attempt {attempt}/3 failed: {e}")
                time.sleep(2 * attempt)
        if len([c for c in results if c["height"] > c["width"]]) >= 3:
            break
    portrait = [c for c in results if c["height"] > c["width"]]
    landscape = [c for c in results if c["height"] <= c["width"]]
    portrait_top = portrait[:6]
    random.shuffle(portrait_top)
    landscape_top = landscape[:4]
    random.shuffle(landscape_top)
    return portrait_top + landscape_top


def download_video(url, filename):
    path = CLIPS_DIR / filename
    try:
        if path.exists():
            path.unlink()
    except Exception:
        pass
    for attempt in range(1, 4):
        try:
            with requests.get(url, stream=True, timeout=(20, 180),
                              headers={"User-Agent": "Mozilla/5.0"}) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            f.write(chunk)
            if path.exists() and path.stat().st_size > 10000:
                return str(path.resolve())
        except Exception as e:
            print(f"⚠️ Download attempt {attempt} failed: {e}")
            time.sleep(3 * attempt)
    return None


GENERIC_FALLBACKS = [
    "India ancient fort", "India ancient temple", "India ancient ruins",
    "India cave temple", "India heritage architecture", "India stone carvings",
    "India historical monument", "India old city",
]


def build_queries(original, topic):
    place = " ".join(w for w in str(topic).split() if w.lower() not in NOISE_WORDS)
    candidates = [original, f"{place} India", place] + random.sample(GENERIC_FALLBACKS, len(GENERIC_FALLBACKS))
    clean = []
    for q in candidates:
        try:
            q = ensure_india_query(q)
        except Exception:
            continue
        if q.lower() not in {c.lower() for c in clean}:
            clean.append(q)
    return clean[:MAX_PEXELS_QUERY_ATTEMPTS]


def get_scene_footage(scene_number, query, topic, need=1):
    paths = []
    for query_i in build_queries(query, topic):
        for cand in pexels_candidates(query_i):
            if cand["id"] in USED_VIDEO_IDS:
                continue
            path = download_video(cand["url"], f"scene_{scene_number}_{len(paths) + 1}.mp4")
            if path:
                USED_VIDEO_IDS.add(cand["id"])
                paths.append(path)
                print(f"✅ Scene {scene_number} clip {len(paths)}: {cand['width']}x{cand['height']}")
                if len(paths) >= need:
                    return paths
        # need=2 par pehla mil gaya to bhi aage badho
        if paths:
            return paths
    return paths


# ============================================================
# VOICE
# ============================================================

async def create_voice(text, output_file):
    for attempt in range(1, 4):
        try:
            await edge_tts.Communicate(text=text, voice=VOICE, rate=VOICE_RATE, pitch=VOICE_PITCH).save(output_file)
            if os.path.exists(output_file) and os.path.getsize(output_file) > 1000:
                return True
        except Exception as err:
            print(f"⚠️ Edge-TTS attempt {attempt} failed: {err}")
            await asyncio.sleep(1.5)
    try:
        from gtts import gTTS
        print("🎙️ Falling back to gTTS Hindi voice...")
        gTTS(text=text, lang="hi").save(output_file)
        return os.path.exists(output_file) and os.path.getsize(output_file) > 1000
    except Exception as gerr:
        print(f"⚠️ gTTS fallback error: {gerr}")
    return False


def generate_elevenlabs_voice(text, output_file):
    if not ELEVENLABS_KEY:
        return False
    try:
        r = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}",
            headers={"xi-api-key": ELEVENLABS_KEY, "Accept": "audio/mpeg", "Content-Type": "application/json"},
            json={"text": str(text), "model_id": "eleven_multilingual_v2",
                  "voice_settings": {"stability": 0.45, "similarity_boost": 0.75, "style": 0.2, "use_speaker_boost": True}},
            params={"output_format": "mp3_44100_128"},
            timeout=(20, 120),
        )
        if r.status_code != 200 or len(r.content) < 1000:
            print(f"⚠️ ElevenLabs failed ({r.status_code}): {r.text[:200]}")
            return False
        Path(output_file).write_bytes(r.content)
        return True
    except Exception as err:
        print(f"⚠️ ElevenLabs error; using fallback TTS: {err}")
        return False


def generate_voice(text, scene_number):
    filename = (AUDIO_DIR / f"voice_{scene_number}.mp3").resolve()
    print(f"🎙️ Voice for scene {scene_number}")
    if ELEVENLABS_KEY and generate_elevenlabs_voice(text, str(filename)):
        return str(filename)
    ok = asyncio.run(create_voice(text, str(filename)))
    if not ok or not filename.exists() or filename.stat().st_size < 1000:
        raise RuntimeError(f"Voice generation failed for scene {scene_number}.")
    return str(filename)


# ============================================================
# SYNTHETIC AUDIO FALLBACK (bgm/sfx files na ho to)
# ============================================================

def find_audio(stem, folder):
    for ext in (".mp3", ".wav"):
        p = Path(folder) / f"{stem}{ext}"
        if p.exists() and p.stat().st_size > 500:
            return str(p)
    return None


def _save_wav(path, data, sr=44100):
    data = np.asarray(data, dtype=np.float64)
    data = data / (np.max(np.abs(data)) + 1e-9) * 0.9
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((data * 32767).astype(np.int16).tobytes())


def ensure_audio_assets():
    sr = 44100
    rng = np.random.default_rng(7)

    def t(d):
        return np.linspace(0, d, int(sr * d), endpoint=False)

    if not find_audio("whoosh", SFX_DIR):
        tt = t(1.0)
        noise = rng.standard_normal(len(tt))
        band = np.convolve(noise, np.ones(30) / 30, "same") - np.convolve(noise, np.ones(500) / 500, "same")
        _save_wav(SFX_DIR / "whoosh.wav", band * np.sin(np.pi * tt) ** 2)
        print("🔧 Generated sfx/whoosh.wav")
    if not find_audio("impact", SFX_DIR):
        tt = t(1.4)
        sig = np.sin(2 * np.pi * (45 + 70 * np.exp(-tt * 8)) * tt) * np.exp(-tt * 3.0)
        sig += 0.25 * rng.standard_normal(len(tt)) * np.exp(-tt * 14)
        _save_wav(SFX_DIR / "impact.wav", sig)
        print("🔧 Generated sfx/impact.wav")
    if not find_audio("heartbeat", SFX_DIR):
        tt = t(1.0)

        def beat(t0):
            dt = np.clip(tt - t0, 0, None)
            return np.where(tt >= t0, np.sin(2 * np.pi * 62 * dt) * np.exp(-dt * 16), 0)

        _save_wav(SFX_DIR / "heartbeat.wav", beat(0.0) + 0.7 * beat(0.28))
        print("🔧 Generated sfx/heartbeat.wav")
    if not find_audio("hit", SFX_DIR):
        tt = t(0.7)
        sig = np.sin(2 * np.pi * (70 + 110 * np.exp(-tt * 25)) * tt) * np.exp(-tt * 9)
        sig += 0.35 * rng.standard_normal(len(tt)) * np.exp(-tt * 40)
        _save_wav(SFX_DIR / "hit.wav", sig)
        print("🔧 Generated sfx/hit.wav")
    if not find_audio("bgm", Path(".")):
        tt = t(45)
        drone = sum(a * np.sin(2 * np.pi * f * tt + p)
                    for f, a, p in ((55, 1.0, 0), (82.4, 0.6, 1.1), (110, 0.4, 2.3), (164.8, 0.15, 0.7)))
        drone *= 0.75 + 0.25 * np.sin(2 * np.pi * 0.08 * tt)
        pad = np.convolve(rng.standard_normal(len(tt)), np.ones(200) / 200, "same") * 0.35
        sig = drone + pad
        fade = np.minimum(1, np.minimum(tt / 2.0, (45 - tt) / 2.0))
        _save_wav(Path("bgm.wav"), sig * fade)
        print("🔧 Generated bgm.wav")


def create_sfx_layer(sfx_name, duration):
    name = str(sfx_name or "").lower().strip()
    if name in ("", "none"):
        return None
    path = find_audio(name, SFX_DIR)
    if not path:
        return None
    try:
        sfx = AudioFileClip(path)
        d = min(sfx.duration, MAX_SFX_DURATION, duration)
        sfx = sfx.subclipped(0, d)
        volume = max(0.15, min(0.6, SFX_BASE_VOLUME * INTENSITY.get(name, 1.0)))
        sfx = sfx.with_volume_scaled(volume).with_effects([afx.AudioFadeOut(min(0.25, d / 2))]).with_start(0.0)
        print(f"💥 SFX {name} vol={volume:.2f}")
        return sfx
    except Exception as e:
        print(f"⚠️ SFX failed ({name}): {e}")
        return None


def make_looped_audio(audio, duration):
    if audio.duration >= duration:
        return audio.subclipped(0, duration)
    pieces, remaining = [], duration
    while remaining > 0:
        part = min(audio.duration, remaining)
        pieces.append(audio.subclipped(0, part))
        remaining -= part
    return concatenate_audioclips(pieces)


def add_background_music(final_video):
    path = find_audio("bgm", Path("."))
    if not path:
        return final_video
    try:
        bgm = make_looped_audio(AudioFileClip(path), final_video.duration)
        bgm = bgm.with_volume_scaled(BGM_VOLUME).with_effects([afx.AudioFadeOut(1.5)])
        audio = CompositeAudioClip([final_video.audio, bgm]) if final_video.audio else bgm
        return final_video.with_audio(audio)
    except Exception as e:
        print("⚠️ BGM failed:", e)
        return final_video


# ============================================================
# FONTS
# ============================================================

_warned_raqm = False


def download_devanagari_font():
    if LOCAL_NOTO_FONT.exists() and LOCAL_NOTO_FONT.stat().st_size > 10000:
        return str(LOCAL_NOTO_FONT.resolve())
    urls = [
        "https://github.com/notofonts/devanagari/raw/main/fonts/NotoSansDevanagari/hinted/ttf/NotoSansDevanagari-Bold.ttf",
        "https://github.com/googlefonts/noto-fonts/raw/main/hinted/ttf/NotoSansDevanagari/NotoSansDevanagari-Bold.ttf",
    ]
    for url in urls:
        try:
            r = requests.get(url, timeout=20)
            if r.status_code == 200 and len(r.content) > 10000:
                LOCAL_NOTO_FONT.write_bytes(r.content)
                return str(LOCAL_NOTO_FONT.resolve())
        except Exception as e:
            print(f"⚠️ Font download failed: {e}")
    return None


@lru_cache(maxsize=1)
def find_font():
    candidates = [
        "C:/Windows/Fonts/NirmalaB.ttf", "C:/Windows/Fonts/Nirmala.ttf",
        "C:/Windows/Fonts/mangalb.ttf", "C:/Windows/Fonts/mangal.ttf",
        str(LOCAL_NOTO_FONT),
    ]
    candidates += glob.glob("/usr/share/fonts/**/NotoSansDevanagari-Bold.ttf", recursive=True)
    candidates += glob.glob("/usr/share/fonts/**/NotoSansDevanagari*.ttf", recursive=True)
    for p in candidates:
        if os.path.exists(p) and os.path.getsize(p) > 10000:
            return p
    downloaded = download_devanagari_font()
    if downloaded:
        return downloaded
    raise RuntimeError("❌ Devanagari font nahi mila. Linux par: sudo apt-get install fonts-noto-core")


@lru_cache(maxsize=1)
def find_emoji_font():
    for p in ("C:/Windows/Fonts/seguiemj.ttf",
              "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
              "/usr/share/fonts/noto/NotoColorEmoji.ttf"):
        if os.path.exists(p):
            return p
    hits = glob.glob("/usr/share/fonts/**/NotoColorEmoji.ttf", recursive=True)
    return hits[0] if hits else None


@lru_cache(maxsize=32)
def get_font(size):
    global _warned_raqm
    engine = ImageFont.Layout.BASIC
    if features.check("raqm"):
        engine = ImageFont.Layout.RAQM
    elif not _warned_raqm:
        _warned_raqm = True
        print("⚠️ RAQM nahi mila: Hindi matras toot sakte hain. Linux: sudo apt-get install libraqm0 libfribidi0 libharfbuzz0b")
    return ImageFont.truetype(find_font(), size, layout_engine=engine)


# ============================================================
# CAPTIONS (word-level, clean, safe zone)
# ============================================================

MATRAS = "ािीुूृेैोौंँः्"
PUNCT = " ,.!?।-—:;\"'()"

CONTEXT_EMOJI_MAP = {
    ("किला", "महल", "मंदिर", "मीनार", "इमारत"): "🏛️",
    ("भूत", "आत्मा", "श्राप", "मौत", "कंकाल", "लाश", "खौफ", "डरावना"): "💀",
    ("रहस्य", "राज", "गुप्त", "छुपा", "पहेली", "अनसुलझा"): "🕵️",
    ("खजाना", "सोना", "दौलत", "हीरा", "धन"): "💰",
    ("आग", "अग्नि", "धमाका", "ज्वाला"): "🔥",
    ("समुद्र", "नदी", "झील", "पानी", "सागर"): "🌊",
    ("युद्ध", "सेना", "लड़ाई", "तलवार", "हमला", "जंग"): "⚔️",
    ("राजा", "रानी", "सम्राट", "बादशाह", "शाही"): "👑",
    ("खतरा", "सावधान", "ज़हर", "विष"): "⚠️",
    ("सांप", "नाग", "सर्प"): "🐍",
    ("रात", "अंधेरा", "अँधेरा", "चांद"): "🌙",
    ("आंख", "आंखें", "नज़र"): "👁️",
    ("इतिहास", "प्राचीन", "पुराना", "सदियों", "सदी"): "⏳",
    ("दरवाजा", "गुफा", "सुरंग", "द्वार"): "🚪",
}


def _norm(word):
    return word.strip(PUNCT).rstrip(MATRAS)


_EMOJI_LOOKUP = {_norm(k): e for keys, e in CONTEXT_EMOJI_MAP.items() for k in keys}


def get_context_emoji(text):
    for token in str(text or "").split():
        e = _EMOJI_LOOKUP.get(_norm(token))
        if e:
            return e
    return None


def render_caption_image(words, active):
    size = 88
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    while True:
        font = get_font(size)
        widths = [probe.textlength(w, font=font) for w in words]
        gap = size * 0.28
        total = sum(widths) + gap * (len(words) - 1)
        if total <= CAP_W - 60 or size <= 52:
            break
        size -= 6

    base = int(CAP_H * 0.62)
    x = (CAP_W - total) / 2
    positions = []
    for w, wd in zip(words, widths):
        positions.append((x, w))
        x += wd + gap

    shadow = Image.new("RGBA", (CAP_W, CAP_H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for px, w in positions:
        sd.text((px, base + 7), w, font=font, fill=(0, 0, 0, 210), anchor="ls",
                stroke_width=9, stroke_fill=(0, 0, 0, 210))
    shadow = shadow.filter(ImageFilter.GaussianBlur(5))

    img = Image.alpha_composite(Image.new("RGBA", (CAP_W, CAP_H), (0, 0, 0, 0)), shadow)
    d = ImageDraw.Draw(img)
    for i, (px, w) in enumerate(positions):
        d.text((px, base), w, font=font, fill=YELLOW if i == active else WHITE, anchor="ls",
               stroke_width=8, stroke_fill=(0, 0, 0, 255))
    return np.array(img)


def render_emoji_image(emoji):
    path = find_emoji_font()
    if not path:
        return None
    try:
        font = ImageFont.truetype(path, 109)  # NotoColorEmoji sirf 109 size support karta hai
        img = Image.new("RGBA", (136, 128), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((0, 0), emoji, font=font, embedded_color=True)
        return np.array(img.resize((110, 104)))
    except Exception:
        return None


def _result_words(transcription):
    words = getattr(transcription, "words", None)
    if words is None and isinstance(transcription, dict):
        words = transcription.get("words")
    if words is None and hasattr(transcription, "model_dump"):
        words = transcription.model_dump().get("words")
    out = []
    for item in words or []:
        get = item.get if isinstance(item, dict) else (lambda k, d=None, _i=item: getattr(_i, k, d))
        w = str(get("word", "") or "").strip()
        if w:
            out.append((w, float(get("start", 0.0) or 0.0), float(get("end", 0.0) or 0.0)))
    return out


def get_word_timings(audio_path, narration, duration):
    """Words hamesha narration text se, timing Whisper se (fail ho to proportional)."""
    words = narration.split()
    if not words:
        return []
    span_start, span_end = 0.0, duration
    try:
        with open(audio_path, "rb") as f:
            tr = groq_client.audio.transcriptions.create(
                file=(os.path.basename(audio_path), f.read()),
                model="whisper-large-v3",
                language="hi",
                prompt=narration[:200],
                response_format="verbose_json",
                timestamp_granularities=["word"],
            )
        heard = _result_words(tr)
        if len(heard) == len(words):
            return [{"word": w, "start": s, "end": max(e, s + 0.12)} for w, (_, s, e) in zip(words, heard)]
        if heard:
            span_start, span_end = heard[0][1], max(heard[-1][2], heard[0][1] + 0.5)
    except Exception as err:
        print(f"⚠️ Whisper timing failed, proportional timing use ho raha hai: {err}")

    weights = [len(w) + 1 for w in words]
    total = sum(weights)
    out, cur = [], span_start
    for w, wt in zip(words, weights):
        dur = (span_end - span_start) * wt / total
        out.append({"word": w, "start": cur, "end": cur + dur})
        cur += dur
    return out


def build_caption_clips(audio_path, narration, duration):
    timings = get_word_timings(audio_path, narration, duration)
    if not timings:
        return []
    chunks = [timings[i:i + CAPTION_CHUNK] for i in range(0, len(timings), CAPTION_CHUNK)]
    clips, last_emoji = [], None
    for ci, chunk in enumerate(chunks):
        texts = [w["word"] for w in chunk]
        chunk_end = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else duration
        for wi, w in enumerate(chunk):
            start = max(0.0, w["start"])
            nxt = chunk[wi + 1]["start"] if wi + 1 < len(chunk) else min(chunk_end, w["end"] + 0.25)
            end = min(duration, max(nxt, start + 0.1))
            if end - start < 0.05:
                continue
            frame = render_caption_image(texts, wi)
            clips.append(
                ImageClip(frame).with_start(start).with_duration(end - start).with_position(("center", CAP_TOP))
            )
        emoji = get_context_emoji(" ".join(texts))
        if emoji and emoji != last_emoji:
            arr = render_emoji_image(emoji)
            if arr is not None:
                es = max(0.0, chunk[0]["start"])
                ee = min(duration, max(chunk[-1]["end"] + 0.2, es + 0.4))
                clips.append(
                    ImageClip(arr).with_start(es).with_duration(ee - es).with_position(("center", CAP_TOP - 120))
                )
        last_emoji = emoji
    return clips


# ============================================================
# VISUAL PROCESSING
# ============================================================

_VIGNETTE = None


def _vignette():
    global _VIGNETTE
    if _VIGNETTE is None:
        y, x = np.ogrid[-1:1:VIDEO_HEIGHT * 1j, -1:1:VIDEO_WIDTH * 1j]
        r = np.sqrt(x * x + (y * 0.8) ** 2)
        _VIGNETTE = (1 - 0.38 * np.clip(r - 0.35, 0, 1) ** 1.4).astype(np.float32)[..., None]
    return _VIGNETTE


def cinematic_grade(frame):
    f = frame.astype(np.float32)
    gray = f.mean(axis=2, keepdims=True)
    f = gray + (f - gray) * 0.90          # halka desaturation
    f = (f - 128.0) * 1.10 + 128.0 - 8.0  # contrast + thoda dark / moody
    f[..., 0] *= 1.03                      # warm tone
    f[..., 2] *= 0.96
    if f.shape[:2] == (VIDEO_HEIGHT, VIDEO_WIDTH):
        f *= _vignette()
    return np.clip(f, 0, 255).astype(np.uint8)


def prepare_clip_for_shorts(clip):
    target = VIDEO_WIDTH / VIDEO_HEIGHT
    w, h = clip.w, clip.h
    if w / h > target:
        nw = int(h * target)
        x1 = (w - nw) // 2
        clip = clip.cropped(x1=x1, x2=x1 + nw)
    else:
        nh = int(w / target)
        y1 = (h - nh) // 2
        clip = clip.cropped(y1=y1, y2=y1 + nh)
    return clip.resized((VIDEO_WIDTH, VIDEO_HEIGHT))


def make_piece(source, piece_dur, start, zoom_in):
    if source.duration < piece_dur + 0.05:
        sub = source.with_effects([vfx.Loop(duration=piece_dur)])
    else:
        start = max(0.0, min(start, source.duration - piece_dur))
        sub = source.subclipped(start, start + piece_dur)
    sub = prepare_clip_for_shorts(sub).image_transform(cinematic_grade)
    if zoom_in:
        scale = lambda t: 1.0 + 0.08 * (t / max(piece_dur, 0.1))
    else:
        scale = lambda t: 1.08 - 0.08 * (t / max(piece_dur, 0.1))
    zoomed = sub.resized(scale).with_position("center")
    return CompositeVideoClip([zoomed], size=(VIDEO_WIDTH, VIDEO_HEIGHT)).with_duration(piece_dur)


# ============================================================
# BUILD SCENE
# ============================================================

def build_scene(video_paths, audio_path, number, sfx_name, narration):
    print(f"\n🎬 Building scene {number}")
    voice = AudioFileClip(audio_path)
    duration = voice.duration + 0.08
    sources = [VideoFileClip(p) for p in video_paths]

    n = max(1, round(duration / 2.6))
    piece_dur = duration / n
    pieces = []
    for i in range(n):
        src = sources[i % len(sources)]
        slot = i // len(sources)
        start = 0.3 + slot * piece_dur
        if src.duration - piece_dur > 0 and start > src.duration - piece_dur:
            start = random.uniform(0, src.duration - piece_dur)
        pieces.append(make_piece(src, piece_dur, start, zoom_in=(i % 2 == 0)))
    video = concatenate_videoclips(pieces, method="compose").with_duration(duration)

    layers = [voice]
    sfx = create_sfx_layer(sfx_name, duration)
    if sfx:
        layers.append(sfx)
    audio = CompositeAudioClip(layers).with_duration(duration)

    captions = build_caption_clips(audio_path, narration, duration)
    scene = CompositeVideoClip([video] + captions, size=(VIDEO_WIDTH, VIDEO_HEIGHT)).with_duration(duration)
    return scene.with_audio(audio)


# ============================================================
# THUMBNAIL
# ============================================================

def wrap_text(draw, text, font, max_width):
    lines, line = [], ""
    for word in text.split():
        test = (line + " " + word).strip()
        if draw.textlength(test, font=font) <= max_width or not line:
            line = test
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines[:3]


def create_thumbnail(video_path, title):
    print("\n🖼️ Creating thumbnail...")
    video = VideoFileClip(video_path)
    try:
        frame = video.get_frame(min(1.2, max(0, video.duration - 0.1)))
        image = Image.fromarray(frame).convert("RGBA").resize((VIDEO_WIDTH, VIDEO_HEIGHT))
        # neeche se dark gradient taaki text saaf dikhe
        grad = Image.new("RGBA", image.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(grad)
        for yy in range(int(VIDEO_HEIGHT * 0.45), VIDEO_HEIGHT):
            a = int(230 * (yy - VIDEO_HEIGHT * 0.45) / (VIDEO_HEIGHT * 0.55))
            gd.line([(0, yy), (VIDEO_WIDTH, yy)], fill=(0, 0, 0, a))
        image = Image.alpha_composite(image, grad)

        clean_title = re.sub(r"#\w+", "", str(title)).strip()
        draw = ImageDraw.Draw(image)
        font = get_font(96)
        lines = wrap_text(draw, clean_title, font, VIDEO_WIDTH - 140)
        y = VIDEO_HEIGHT - 260 - 120 * len(lines)
        for line in lines:
            w = draw.textlength(line, font=font)
            draw.text(((VIDEO_WIDTH - w) / 2, y), line, font=font, fill=YELLOW,
                      stroke_width=8, stroke_fill=(0, 0, 0, 255))
            y += 120
        out = THUMBNAIL_DIR / "mystery_thumbnail.jpg"
        image.convert("RGB").save(out, quality=95)
        print("✅ Thumbnail:", out)
        return str(out)
    finally:
        video.close()


# ============================================================
# VIDEO VALIDATION + ASSEMBLY
# ============================================================

def validate_completed_video(video_path):
    path = Path(video_path)
    if not path.exists() or path.stat().st_size < 100_000:
        raise RuntimeError("Final video missing or too small.")
    video = VideoFileClip(str(path))
    try:
        d = float(video.duration or 0)
        if (video.w, video.h) != (VIDEO_WIDTH, VIDEO_HEIGHT):
            raise RuntimeError(f"Invalid size {video.w}x{video.h}")
        if d < 15:
            raise RuntimeError("Final video is too short.")
        if d > MAX_SHORT_DURATION + 0.5:
            raise RuntimeError(f"Final video too long: {d:.1f}s")
        print(f"✅ Video validation passed: {video.w}x{video.h}, {d:.2f}s")
        return True
    finally:
        video.close()


def assemble_video(story):
    print("\n" + "=" * 75 + "\n🎞️ BUILDING SHORT\n" + "=" * 75)
    USED_VIDEO_IDS.clear()
    scenes = story["scenes"]
    if len(scenes) != SCENE_COUNT:
        raise RuntimeError(f"Expected {SCENE_COUNT} scenes, got {len(scenes)}")

    output = OUTPUT_DIR / "mystery_short.mp4"
    scene_clips = []
    try:
        for scene in scenes:
            number = int(scene["scene_number"])
            narration = scene["narration"]
            print(f"\n🎥 SCENE {number} | {narration}")

            audio_file = generate_voice(narration, number)
            probe = AudioFileClip(audio_file)
            voice_dur = probe.duration
            probe.close()

            need = 2 if voice_dur > 4.5 else 1
            footage = get_scene_footage(number, scene["pexels_query"], story["topic"], need=need)
            if not footage:
                raise RuntimeError(f"Scene {number}: koi related footage nahi mila.")

            scene_clips.append(build_scene(footage, audio_file, number, scene.get("sfx"), narration))
            print(f"✅ Scene {number}/{SCENE_COUNT} done.")

        final = concatenate_videoclips(scene_clips, method="compose")
        if final.duration > MAX_SHORT_DURATION:
            raise RuntimeError(f"Video {final.duration:.1f}s hai (>{MAX_SHORT_DURATION:.0f}s). Nayi story banegi.")

        final = add_background_music(final)
        final = final.with_effects([vfx.FadeOut(0.5)])
        if final.audio:
            final = final.with_audio(final.audio.with_effects([afx.AudioFadeOut(0.5)]))

        if output.exists():
            output.unlink()
        print("\n📤 Exporting:", output)
        final.write_videofile(
            str(output), fps=FPS, codec="libx264", audio_codec="aac", preset="medium",
            bitrate="9M", audio_bitrate="192k", pixel_format="yuv420p", threads=4,
            ffmpeg_params=["-movflags", "+faststart"], logger="bar",
        )
        final.close()
        validate_completed_video(output)
        return str(output)
    except Exception:
        try:
            if output.exists():
                output.unlink()
        except Exception:
            pass
        raise
    finally:
        for c in scene_clips:
            try:
                c.close()
            except Exception:
                pass


# ============================================================
# YOUTUBE
# ============================================================

def get_youtube_service():
    scopes = [YOUTUBE_SCOPE]
    credentials = None

    if TOKEN_FILE.exists():
        try:
            credentials = Credentials.from_authorized_user_file(str(TOKEN_FILE), scopes)
        except Exception as e:
            print("⚠️ token.json load failed:", e)

    if credentials is not None and credentials.expired and credentials.refresh_token:
        try:
            credentials.refresh(Request())
            TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
        except Exception as e:
            print("⚠️ Token refresh failed:", e)
            credentials = None

    if credentials is not None and credentials.valid:
        return build("youtube", "v3", credentials=credentials, cache_discovery=False)

    if not CLIENT_SECRET_FILE.exists():
        raise RuntimeError("client_secret.json missing (GitHub secret CLIENT_SECRET_JSON set karo).")
    if os.getenv("GITHUB_ACTIONS", "").lower() == "true":
        raise RuntimeError("GitHub Actions me token.json expired/missing. Local run karke naya token YOUTUBE_TOKEN_JSON me daalo.")

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_FILE), scopes)
    credentials = flow.run_local_server(port=0, open_browser=True)
    TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def _is_retryable(error):
    text = str(error).lower()
    terms = ["10053", "10054", "10060", "connection aborted", "connection reset", "connection broken",
             "remote end closed", "timed out", "timeout", "temporarily unavailable", "service unavailable",
             "internal error", "backend error", "rate limit", "too many requests"]
    if any(t in text for t in terms):
        return True
    if isinstance(error, HttpError):
        try:
            return int(error.resp.status) in {408, 429, 500, 502, 503, 504}
        except Exception:
            return False
    return False


def _upload_video_resumable(youtube, video_path, body):
    media = MediaFileUpload(str(video_path), chunksize=YOUTUBE_UPLOAD_CHUNK_SIZE,
                            resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response, retries = None, 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status is not None:
                print(f"📤 Upload progress: {int(status.progress() * 100)}%", flush=True)
        except Exception as error:
            if not _is_retryable(error):
                raise
            retries += 1
            if retries > YOUTUBE_UPLOAD_MAX_RETRIES:
                raise RuntimeError(f"Upload failed after {YOUTUBE_UPLOAD_MAX_RETRIES} retries: {error}") from error
            delay = min(60, 2 ** retries)
            print(f"⚠️ Temporary upload error ({error}). Retry {retries} in {delay}s")
            time.sleep(delay)
    if not response.get("id"):
        raise RuntimeError("YouTube upload finished without a video ID.")
    return response["id"]


def _upload_thumbnail(youtube, video_id, thumbnail_path):
    if not thumbnail_path or not os.path.exists(thumbnail_path):
        return
    for attempt in range(1, 4):
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg"),
            ).execute()
            print("✅ Thumbnail uploaded.")
            return
        except Exception as error:
            print(f"⚠️ Thumbnail attempt {attempt}/3 failed: {error}")
            if attempt < 3 and _is_retryable(error):
                time.sleep(2 * attempt)
            else:
                break


def upload_to_youtube(video_path, title, description, thumbnail_path=None, seo=None):
    validate_completed_video(video_path)
    print("\n📤 UPLOADING TO YOUTUBE...")
    youtube = get_youtube_service()
    seo = seo if isinstance(seo, dict) else {}

    final_title = str(seo.get("title", title or "Indian Mystery Short #Shorts")).strip()[:100]
    final_description = str(seo.get("description", description or "")).strip()
    tags = [str(t).strip() for t in (seo.get("tags") or []) if str(t).strip()]
    tags = _dedupe(tags + ["Shorts", "Indian Mystery", "Indian History", "India Facts", "Hindi Facts"])[:30]

    body = {
        "snippet": {"title": final_title, "description": final_description, "tags": tags, "categoryId": "27"},
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
    }
    print("TITLE:", final_title)
    video_id = _upload_video_resumable(youtube, video_path, body)
    print("🎉 UPLOAD SUCCESS: https://www.youtube.com/watch?v=" + video_id)
    _upload_thumbnail(youtube, video_id, thumbnail_path)
    return video_id


# ============================================================
# RETRY + MAIN
# ============================================================

def cleanup_old_scene_files():
    for folder in (CLIPS_DIR, AUDIO_DIR):
        for item in folder.iterdir():
            try:
                if item.is_file():
                    item.unlink()
            except Exception:
                pass
    try:
        (OUTPUT_DIR / "mystery_short.mp4").unlink(missing_ok=True)
    except Exception:
        pass


def generate_complete_video_with_retry():
    last_error = None
    for attempt in range(1, MAX_FULL_VIDEO_ATTEMPTS + 1):
        print("\n" + "=" * 75 + f"\n🔄 VIDEO ATTEMPT {attempt}/{MAX_FULL_VIDEO_ATTEMPTS}\n" + "=" * 75)
        try:
            cleanup_old_scene_files()
            story = generate_mystery_story()
            print(json.dumps(story, ensure_ascii=False, indent=2))
            video_path = assemble_video(story)
            validate_completed_video(video_path)
            return story, video_path
        except Exception as e:
            last_error = e
            print(f"\n⚠️ ATTEMPT {attempt} FAILED: {e}")
            cleanup_old_scene_files()
            if attempt < MAX_FULL_VIDEO_ATTEMPTS:
                time.sleep(min(30, 5 * attempt))
    raise RuntimeError(f"All {MAX_FULL_VIDEO_ATTEMPTS} attempts failed. Last error: {last_error}") from last_error


def main():
    print("=" * 75 + "\n🇮🇳 INDIA-ONLY MYSTERY SHORTS AUTOBOT (PRO)\n" + "=" * 75)
    print("🎙️ Voice:", VOICE, VOICE_RATE, "| 🔊 SFX:", SFX_BASE_VOLUME, "| 🎵 BGM:", BGM_VOLUME)
    print("🔤 RAQM (Hindi shaping):", features.check("raqm"))

    ensure_audio_assets()
    find_font()  # font pehle hi check

    story, video_path = generate_complete_video_with_retry()
    thumbnail = create_thumbnail(video_path, story.get("title", "Mystery"))

    upload_success = False
    try:
        upload_to_youtube(video_path, story.get("title", ""), story.get("description", ""),
                          thumbnail, story.get("seo", {}))
        upload_success = True
    except Exception as e:
        print("\n⚠️ YouTube upload skipped/failed:", e)

    if os.path.exists(video_path):
        mark_topic_used(story["topic"])

    print("\n" + "=" * 75 + "\n🎉 COMPLETE\n" + "=" * 75)
    print("🎬 Video:", os.path.abspath(video_path))
    print("📌 Topic:", story["topic"])
    print("▶️ YouTube upload:", "SUCCESS" if upload_success else "FAILED / SKIPPED")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("\n" + "=" * 75 + "\n❌ FATAL ERROR\n" + "=" * 75)
        print(e)
        raise
