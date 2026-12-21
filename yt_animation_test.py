import json
import os
import random
import subprocess
import time
from pathlib import Path

import numpy as np
import requests

# ================== SETTINGS ==================
MOVIE_PATH = Path("assets/movie.mp4")
FONT_PATH = Path("assets/font.ttf")
STATE_PATH = Path("state.json")

MOVIE_NAME = "Movie Name"      # <-- apni movie ka naam
CLIP_LEN = 35                  # 25-45 sec best
INTRO_SKIP = 120               # shuru ke itne sec skip
OUTRO_SKIP = 240               # end ke itne sec skip (credits)
SEQUENTIAL = False             # True = movie ke order me, False = best moment pehle
USE_SUBTITLES = True
SNAP_RANGE = 3                 # cut ko silence ke paas le jane ki range (sec)

FB_PAGE_ID = os.environ["FB_PAGE_ID"]
FB_PAGE_TOKEN = os.environ["FB_PAGE_TOKEN"]
GRAPH_BASE = "https://graph.facebook.com/v26.0"

HOOKS = [
    "ISS SCENE NE SABKO HILA DIYA",
    "YE TWIST KISI NE NAHI SOCHA THA",
    "AAKHIR TAK DEKHNA",
    "YE SCENE BAAR BAAR DEKHOGE",
    "ISKE BAAD KYA HUA?",
    "ISSE BEST SCENE KOI NAHI",
]
QUESTIONS = [
    "Aapko ye scene kaisa laga? Comment me batao",
    "Aap hote to kya karte? Neeche likho",
    "Is scene ko 1 se 10 me rating do",
    "Next part chahiye? Comment me YES likho",
]
HASHTAGS = "#reels #viral #movie #scene #trending #fyp"


# ================== HELPERS ==================
def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get_duration(path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
    ])
    return float(out.decode().strip())


def load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {"used": [], "count": 0}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")


def retry(times: int = 3, wait: int = 10):
    def deco(fn):
        def wrapper(*a, **kw):
            last = None
            for i in range(1, times + 1):
                try:
                    return fn(*a, **kw)
                except Exception as e:
                    last = e
                    print(f"[retry {i}/{times}] {fn.__name__} failed: {e}")
                    time.sleep(wait * i)
            raise last
        return wrapper
    return deco


# ================== BEST MOMENT PICKER ==================
FRAME = 0.5  # sec


def audio_energy(path: Path) -> np.ndarray:
    """Movie ki audio ka har 0.5 sec ka RMS energy."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
         "-ar", "8000", "-f", "s16le", "-"],
        check=True, capture_output=True,
    ).stdout
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    n = int(8000 * FRAME)
    usable = (len(samples) // n) * n
    frames = samples[:usable].reshape(-1, n)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    ref = np.percentile(rms, 95) or 1.0
    return rms / ref


def pick_base(duration: float, energy: np.ndarray, used: list[int], count: int) -> int | None:
    last_start = int(duration) - OUTRO_SKIP - CLIP_LEN
    bases = [b for b in range(INTRO_SKIP, last_start, CLIP_LEN) if b not in used]
    if not bases:
        return None
    if SEQUENTIAL:
        return bases[0]

    w = int(CLIP_LEN / FRAME)

    def score(b: int) -> float:
        i = int(b / FRAME)
        win = energy[i:i + w]
        if len(win) == 0:
            return 0.0
        # tez awaaz + upar-neeche hota energy (action/dialogue) = zyada score
        return float(win.mean() + 0.6 * win.std())

    return max(bases, key=score)


def snap_to_silence(base: int, energy: np.ndarray) -> int:
    """Cut ko sentence/scene ke beech se hata kar sabse shaant jagah par le jao."""
    lo = max(0, int((base - SNAP_RANGE) / FRAME))
    hi = int((base + SNAP_RANGE) / FRAME)
    seg = energy[lo:hi]
    if len(seg) == 0:
        return base
    return int((lo + int(seg.argmin())) * FRAME)


# ================== SUBTITLES ==================
def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def make_subtitles(start: int, srt_path: Path, wav_path: Path) -> bool:
    if not USE_SUBTITLES:
        return False
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("faster-whisper nahi mila, subtitles skip.")
        return False

    run(["ffmpeg", "-y", "-ss", str(start), "-t", str(CLIP_LEN), "-i", str(MOVIE_PATH),
         "-vn", "-ac", "1", "-ar", "16000", str(wav_path)])

    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(wav_path), word_timestamps=True, vad_filter=True)

    words = []
    for seg in segments:
        for w in (seg.words or []):
            words.append((w.start, w.end, w.word.strip()))
    if not words:
        return False

    lines, idx, chunk = [], 1, 4  # 4-4 words ki chhoti lines
    for i in range(0, len(words), chunk):
        part = words[i:i + chunk]
        text = " ".join(p[2] for p in part).upper()
        lines.append(f"{idx}\n{srt_time(part[0][0])} --> {srt_time(part[-1][1])}\n{text}\n")
        idx += 1
    srt_path.write_text("\n".join(lines), encoding="utf-8")
    return True


# ================== VIDEO ==================
def cut_viral_clip(start: int, part_no: int, hook: str, out: Path, srt: Path | None) -> None:
    title_file = Path(f"title_{part_no}.txt")
    part_file = Path(f"partlabel_{part_no}.txt")
    title_file.write_text(hook, encoding="utf-8")
    part_file.write_text(f"PART {part_no}", encoding="utf-8")

    font = f"fontfile={FONT_PATH}:" if FONT_PATH.exists() else ""
    fc = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,boxblur=30:5[bgb];"
        "[fg]scale=1080:-2[fgs];"
        "[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1,"
        f"drawtext={font}textfile={title_file}:fontsize=62:fontcolor=white:"
        "borderw=5:bordercolor=black:x=(w-text_w)/2:y=170,"
        f"drawtext={font}textfile={part_file}:fontsize=54:fontcolor=yellow:"
        "borderw=5:bordercolor=black:x=(w-text_w)/2:y=260"
    )
    if srt:
        fc += (f",subtitles={srt}:force_style="
               "'Alignment=2,FontSize=10,Bold=1,Outline=2,MarginV=60,"
               "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000'")
    fc += "[v]"

    cmd = [
        "ffmpeg", "-y", "-ss", str(start), "-t", str(CLIP_LEN), "-i", str(MOVIE_PATH),
        "-filter_complex", fc, "-map", "[v]", "-map", "0:a:0",
        "-r", "30",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
        str(out),
    ]
    try:
        run(cmd)
    finally:
        title_file.unlink(missing_ok=True)
        part_file.unlink(missing_ok=True)


# ================== FACEBOOK UPLOAD ==================
@retry(times=3, wait=10)
def fb_init() -> dict:
    res = requests.post(
        f"{GRAPH_BASE}/{FB_PAGE_ID}/video_reels",
        params={"upload_phase": "start", "access_token": FB_PAGE_TOKEN},
        timeout=30,
    ).json()
    if "error" in res:
        raise RuntimeError(f"init failed: {res}")
    return res


@retry(times=3, wait=15)
def fb_upload(upload_url: str, path: Path) -> None:
    with open(path, "rb") as f:
        r = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {FB_PAGE_TOKEN}",
                "offset": "0",
                "file_size": str(path.stat().st_size),
            },
            data=f,
            timeout=600,
        )
    r.raise_for_status()
    print("Upload:", r.text)


@retry(times=3, wait=10)
def fb_publish(video_id: str, caption: str) -> dict:
    res = requests.post(
        f"{GRAPH_BASE}/{FB_PAGE_ID}/video_reels",
        params={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption,
            "access_token": FB_PAGE_TOKEN,
        },
        timeout=60,
    ).json()
    if "error" in res:
        raise RuntimeError(f"publish failed: {res}")
    return res


def fb_wait_until_done(video_id: str, tries: int = 20, gap: int = 15) -> None:
    for _ in range(tries):
        r = requests.get(
            f"{GRAPH_BASE}/{video_id}",
            params={"fields": "status", "access_token": FB_PAGE_TOKEN},
            timeout=30,
        ).json()
        status = r.get("status", {})
        print("Status:", status)
        if status.get("video_status") == "error":
            raise RuntimeError(f"Facebook processing error: {status}")
        pub = status.get("publishing_phase", {}).get("status")
        if pub == "complete" or status.get("video_status") == "ready":
            return
        time.sleep(gap)
    print("Warning: status confirm nahi hua, Facebook me manually check karo.")


def upload_reel(path: Path, caption: str) -> None:
    init = fb_init()
    video_id, upload_url = init["video_id"], init["upload_url"]
    fb_upload(upload_url, path)
    fb_publish(video_id, caption)
    fb_wait_until_done(video_id)


# ================== MAIN ==================
def main() -> None:
    if not MOVIE_PATH.exists():
        raise FileNotFoundError(f"Movie nahi mili: {MOVIE_PATH}")

    state = load_state()
    duration = get_duration(MOVIE_PATH)
    print("Audio analyse ho rahi hai...")
    energy = audio_energy(MOVIE_PATH)

    base = pick_base(duration, energy, state["used"], state["count"])
    if base is None:
        print("Saare clips upload ho chuke hain.")
        return

    start = snap_to_silence(base, energy)
    part_no = state["count"] + 1
    hook = random.choice(HOOKS)
    print(f"Part {part_no}: start={start}s (base {base}s)")

    out = Path(f"clip_{part_no}.mp4")
    srt = Path(f"subs_{part_no}.srt")
    wav = Path(f"audio_{part_no}.wav")
    try:
        has_subs = make_subtitles(start, srt, wav)
        cut_viral_clip(start, part_no, hook, out, srt if has_subs else None)

        caption = (
            f"{hook.title()} | {MOVIE_NAME} Part {part_no}\n\n"
            f"{random.choice(QUESTIONS)}\n\n{HASHTAGS}"
        )
        upload_reel(out, caption)

        # sirf successful upload ke baad history save
        state["used"].append(base)
        state["count"] = part_no
        save_state(state)
        print(f"Part {part_no} uploaded.")
    finally:
        for p in (out, srt, wav):
            p.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
