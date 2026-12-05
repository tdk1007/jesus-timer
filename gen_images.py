#!/usr/bin/env python3
"""Generate the 5 timer images with Nano Banana (Google's Gemini image model).

Route: the Antigravity CLI (`agy`) FIRST. Its built-in image-generator subagent is Nano
Banana and bills the included Antigravity quota, so it costs nothing extra. If agy reports
it is out of quota, the script switches to the paid Gemini API for the rest of the run.

Usage:
  python3 gen_images.py                       # all states, 2 candidates each, via agy
  python3 gen_images.py running final5        # just these states
  python3 gen_images.py -n 3 ready            # 3 candidates
  python3 gen_images.py --api ready           # force the paid API
  # allow the paid-API fallback when agy runs dry (key comes from the vault, never a file):
  secret run --keys GEMINI_API_KEY -- python3 gen_images.py
  python3 gen_images.py --finalize            # picks.json -> assets/<state>.webp + icons + contact sheet

How consistency works:
  "ready" is drawn from the reference photos alone. Every other state also gets the
  picked "ready" image as an ANCHOR, so style, background, framing and shirt stay the
  same and only the expression/pose changes. So: pick ready first (picks.json), then
  generate the others.

Swap an image: edit picks.json (e.g. "final5": "final5_2"), then run --finalize.
"""
import argparse, base64, io, json, os, re, subprocess, sys, threading, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent
REFS = ROOT / "refs"
CAND = ROOT / "assets" / "candidates"
ASSETS = ROOT / "assets"
PICKS = ROOT / "picks.json"

# Paid-API fallback model. Checked against Google's docs + the live models list on
# 2026-12-04: "Nano Banana 2.1" is recommended for new projects and multi-image
# character consistency. "gemini-3-pro-image" is Nano Banana Pro.
MODEL = "gemini-nano-banana-2.1"
ASPECT = "3:4"
SIZE = "1K"
FINAL_PX = 800  # long edge of the shipped WebP

AGY = "agy"
AGY_BRAIN = Path.home() / ".gemini" / "antigravity-cli" / "brain"
QUOTA_RE = re.compile(r"quota|RESOURCE_EXHAUSTED|rate.?limit|\b429\b|exhausted|out of credit", re.I)

# ---- Prompts: tweak these and re-run -----------------------------------------
STYLE = (
    "Clean modern anime / cartoon illustration, cel-shaded with crisp dark line art, bright saturated colors, "
    "big expressive face. NOT photorealistic, not a 3D render, not a sticker (no white outline border), "
    "no text, no watermark."
)
BASE = (
    "Draw the man shown in the reference photos as a character. "
    "Keep his likeness: same face shape, brown eyes, dark wavy swept-back hair, full reddish-brown beard, build. "
    "Chest-up framing, centered, facing the viewer, head and shoulders fully in frame with some headroom. "
    "He wears a plain heather-gray crew-neck t-shirt with no logo or print. "
    "Background: a flat, plain, light warm-gray background with nothing else in it. "
    "Aspect ratio 3:4 portrait. Style: " + STYLE
)
ANCHOR_NOTE = (
    "The ANCHOR image is the same character from the same series. Match it exactly: the same art style, "
    "line weight, coloring, background color, camera distance, framing, crop and shirt. "
    "Only change his facial expression and pose as described."
)
STATES = {
    "ready":   "Expression: calm, relaxed, friendly half-smile. Pose: one hand raised at chest height giving a clear thumbs up.",
    "running": "Expression: focused and determined, eyes locked on the viewer, lips pressed together, slight frown of concentration. Pose: arms relaxed at his sides, no hands in frame.",
    "halfway": "Expression: much more intense, brow furrowed hard, eyes wide, jaw clenched, a drop of sweat on his forehead. Pose: both fists clenched up near his chest.",
    "final5":  "Expression: urgent, panicked, eyes huge, mouth wide open in alarm, eyebrows raised high, sweat drops flying. Pose: both hands grabbing the sides of his head.",
    "timesup": "Expression: ecstatic, celebrating, huge open-mouth grin, happy squeezed eyes. Pose: both arms raised straight up in victory, hands open; pull the framing back just enough to show his raised hands.",
}
ORDER = list(STATES)
# ------------------------------------------------------------------------------


class OutOfQuota(Exception):
    pass


def jpeg_b64(path: Path, max_px=1024) -> str:
    im = Image.open(path)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    im = im.convert("RGB")
    im.thumbnail((max_px, max_px))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode()


def call_agy(prompt_text, image_paths, out: Path):
    """One image via Antigravity's image-generator. agy saves the image in its
    brain/<conversation_id>/ folder; headless mode blocks its own copy step, so we
    pick the newest image up from there."""
    paths = " ".join(str(p) for p in image_paths)
    prompt = (
        "Use your built-in image-generator subagent (Nano Banana) to generate ONE image. "
        "Do NOT call any external APIs or use API keys. Do not run shell commands.\n\n"
        f"Input images (pass them all to image-generator as references): {paths}\n\n"
        f"{prompt_text}\n\n"
        "When image-generator returns, reply with the saved file path."
    )
    cmd = [AGY]
    for d in sorted({str(Path(p).parent) for p in image_paths}):
        cmd += ["--add-dir", d]
    cmd += ["--print-timeout", "300s", "--output-format", "json", "-p", prompt]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=420)
    blob = (r.stdout or "") + (r.stderr or "")
    try:
        conv = json.loads(r.stdout)["conversation_id"]
    except Exception:
        conv = None
    imgs = []
    if conv and (AGY_BRAIN / conv).is_dir():
        imgs = sorted((p for p in (AGY_BRAIN / conv).iterdir()
                       if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")),
                      key=lambda p: p.stat().st_mtime)
    if not imgs:
        if QUOTA_RE.search(blob):
            raise OutOfQuota(blob[-300:])
        raise RuntimeError("agy produced no image: " + blob[-400:])
    Image.open(imgs[-1]).convert("RGB").save(out, "PNG")


def call_api(parts, key, tries=4):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
    body = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {"aspectRatio": ASPECT, "imageSize": SIZE},
        },
    }
    data = json.dumps(body).encode()
    for attempt in range(tries):
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                resp = json.load(r)
            for c in resp.get("candidates", []):
                for p in c.get("content", {}).get("parts", []):
                    d = p.get("inlineData") or p.get("inline_data")
                    if d and not p.get("thought"):
                        return base64.b64decode(d["data"])
            raise RuntimeError("no image in response: " + json.dumps(resp)[:400])
        except (urllib.error.HTTPError, urllib.error.URLError, RuntimeError, TimeoutError) as e:
            msg = e.read().decode()[:400] if isinstance(e, urllib.error.HTTPError) else str(e)
            print(f"  attempt {attempt+1} failed: {msg}", file=sys.stderr)
            if isinstance(e, urllib.error.HTTPError) and e.code in (400, 401, 403):
                raise
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("gave up")


def load_picks():
    if PICKS.exists():
        return json.loads(PICKS.read_text())
    return {s: f"{s}_1" for s in ORDER}


def generate(states, n, use_api=False):
    refs = sorted(p for p in REFS.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    if not refs:
        sys.exit("No reference photos in ./refs/")
    picks = load_picks()
    anchor = CAND / f"{picks.get('ready', 'ready_1')}.png"
    mode = {"api": use_api}
    lock = threading.Lock()
    jobs = []
    for s in states:
        if s != "ready" and not anchor.exists():
            sys.exit(f"Generate and pick 'ready' first (missing anchor {anchor.name}).")
        jobs += [(s, i) for i in range(1, n + 1)]

    def api_parts(s):
        parts = [{"text": BASE}] + [{"inline_data": {"mime_type": "image/jpeg", "data": jpeg_b64(p)}} for p in refs]
        if s != "ready":
            parts += [{"text": ANCHOR_NOTE + " The ANCHOR is the last image."},
                      {"inline_data": {"mime_type": "image/jpeg", "data": jpeg_b64(anchor)}}]
        return parts + [{"text": STATES[s]}]

    def run(job):
        s, i = job
        out = CAND / f"{s}_{i}.png"
        if not mode["api"]:
            text = BASE + "\n" + (f"ANCHOR image: {anchor}. {ANCHOR_NOTE}\n" if s != "ready" else "") + STATES[s]
            imgs = refs + ([anchor] if s != "ready" else [])
            for attempt in range(2):
                try:
                    print(f"[agy] {out.name} ...", flush=True)
                    call_agy(text, imgs, out)
                    print(f"  saved {out.relative_to(ROOT)} (agy)", flush=True)
                    return
                except OutOfQuota as e:
                    with lock:
                        mode["api"] = True
                    print(f"  Antigravity is out of quota, switching to the paid API. ({e})", flush=True)
                    break
                except Exception as e:
                    print(f"  agy attempt {attempt+1} failed: {e}", flush=True)
            else:
                raise RuntimeError(f"agy failed twice for {out.name}")
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("Antigravity is out of quota and no Gemini key is set. Re-run with: "
                               "secret run --keys GEMINI_API_KEY -- python3 gen_images.py ...")
        print(f"[api] {out.name} ...", flush=True)
        img = call_api(api_parts(s), key)
        Image.open(io.BytesIO(img)).save(out, "PNG")
        print(f"  saved {out.relative_to(ROOT)} (api)", flush=True)

    CAND.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(run, jobs))


def finalize():
    picks = load_picks()
    PICKS.write_text(json.dumps(picks, indent=2) + "\n")
    for s in ORDER:
        src = CAND / f"{picks[s]}.png"
        im = Image.open(src).convert("RGB")
        im.thumbnail((FINAL_PX, FINAL_PX), Image.LANCZOS)
        im.save(ASSETS / f"{s}.webp", "WEBP", quality=82, method=6)
        print(f"{s}: {src.name} -> assets/{s}.webp ({(ASSETS / f'{s}.webp').stat().st_size // 1024} KB)")
    # icons from the ready image: square crop near the top (face)
    im = Image.open(CAND / f"{picks['ready']}.png").convert("RGB")
    w, h = im.size
    side = min(w, h)
    top = max(0, int((h - side) * 0.15))
    sq = im.crop(((w - side) // 2, top, (w - side) // 2 + side, top + side))
    for px, name in ((180, "apple-touch-icon.png"), (192, "icon-192.png"), (512, "icon-512.png")):
        sq.resize((px, px), Image.LANCZOS).save(ASSETS / name, "PNG", optimize=True)
    # small thumbnails for the contact sheet (full PNGs stay local)
    thumbs = ASSETS / "thumbs"
    thumbs.mkdir(exist_ok=True)
    for old in thumbs.glob("*.webp"):
        old.unlink()
    for p in sorted(CAND.glob("*.png")):
        t = Image.open(p).convert("RGB")
        t.thumbnail((420, 420))
        t.save(thumbs / f"{p.stem}.webp", "WEBP", quality=78)
    contact_sheet(picks)


def contact_sheet(picks):
    rows = []
    for s in ORDER:
        cells = []
        for p in sorted(CAND.glob(f"{s}_*.png")):
            picked = p.stem == picks[s]
            cells.append(
                f'<figure class="{"pick" if picked else ""}"><img src="assets/thumbs/{p.stem}.webp" loading="lazy">'
                f'<figcaption>{p.stem}{" ✓ in use" if picked else ""}</figcaption></figure>')
        rows.append(f'<section><h2>{s}</h2><p class="p">{STATES[s]}</p><div class="row">{"".join(cells)}</div></section>')
    html = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="robots" content="noindex,nofollow">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Contact sheet</title>
<style>body{{font:15px system-ui;background:#111;color:#eee;margin:24px}}h1{{margin:0 0 4px}}h2{{margin:28px 0 2px;text-transform:uppercase;letter-spacing:.08em}}
.p{{color:#999;margin:0 0 10px;max-width:900px}}.row{{display:flex;gap:12px;flex-wrap:wrap}}figure{{margin:0;padding:6px;border:3px solid transparent;border-radius:10px;background:#1b1b1b}}
figure.pick{{border-color:#3ddc84}}img{{width:240px;display:block;border-radius:6px}}figcaption{{text-align:center;padding-top:6px;font-family:ui-monospace,monospace}}code{{background:#222;padding:2px 6px;border-radius:4px}}</style></head>
<body><h1>Contact sheet</h1><p>Nano Banana via Antigravity. Green border = in use. To swap, edit <code>picks.json</code> and run <code>python3 gen_images.py --finalize</code>.</p>
{"".join(rows)}</body></html>"""
    (ROOT / "contact_sheet.html").write_text(html)
    print("wrote contact_sheet.html")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("states", nargs="*", help="any of: " + " ".join(ORDER))
    ap.add_argument("-n", type=int, default=2, help="candidates per state")
    ap.add_argument("--api", action="store_true", help="skip agy and use the paid Gemini API")
    ap.add_argument("--finalize", action="store_true")
    a = ap.parse_args()
    bad = [s for s in a.states if s not in STATES]
    if bad:
        ap.error(f"unknown state(s): {bad}")
    if a.finalize:
        finalize()
        sys.exit()
    generate(a.states or ORDER, a.n, use_api=a.api)
