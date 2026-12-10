"""Video + figure engine for the blog-to-youtube skill (Japanese and English).
Usage: python3 engine.py <scene.json> <out_dir> [--frames-only] [--only s03,s07]
  scene.json: {"lang": "ja"|"en", "kind": "long"|"short", "id": ..., "scenes": [...]}  (see references/CATALOG.md)
  long = 1920x1080, short = 1080x1920, 30 fps. Voice: ja = VOICEVOX 青山龍星 (VV_DIR), en = Kokoro bm_lewis (KOKORO_DIR).
Pictures are drawn by code in a virtual 1000x700 space fitted into the art area. Re-running resumes: finished
scene clips in out_dir/tmp_<id>/ are reused, so delete a clip to re-render only that scene.
"""
import json, math, os, re, subprocess, sys, wave, io, hashlib
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

FPS, SS = 30, 2
BG = (244, 240, 230); INK = (43, 43, 43); AI = (35, 57, 91); SOFT = (150, 146, 138); LIGHT = (226, 220, 206)
FD = "/usr/share/fonts/opentype/noto/"
SERIF_B, SERIF, SANS_M, SANS = "NotoSerifCJK-Bold.ttc", "NotoSerifCJK-Regular.ttc", "NotoSansCJK-Medium.ttc", "NotoSansCJK-Regular.ttc"
_fc = {}
def font(name, px):
    k = (name, int(px))
    if k not in _fc: _fc[k] = ImageFont.truetype(FD + name, max(8, int(px)), index=0)
    return _fc[k]

# ---------- layout ----------
class Layout:
    def __init__(self, kind):
        if kind == "long":
            self.W, self.H = 1920, 1080
            self.art = (120, 40, 1800, 790); self.label = (56, 40); self.telop_y = 832
            self.sub_y = 965; self.sub_w = 1600; self.sub_px = 42; self.sub_lines = 2; self.telop_px = 50
        else:
            self.W, self.H = 1080, 1920
            self.art = (50, 290, 1030, 1210); self.label = (60, 150); self.telop_y = 1300
            self.sub_y = 1560; self.sub_w = 960; self.sub_px = 46; self.sub_lines = 4; self.telop_px = 52
        x0, y0, x1, y1 = self.art
        self.s = min((x1 - x0) / 1000, (y1 - y0) / 700)
        self.ox = x0 + ((x1 - x0) - 1000 * self.s) / 2; self.oy = y0 + ((y1 - y0) - 700 * self.s) / 2
L = None

# ---------- easing / time ----------
def clamp(x): return max(0.0, min(1.0, x))
def smooth(x): x = clamp(x); return x * x * (3 - 2 * x)
def out_cubic(x): x = clamp(x); return 1 - (1 - x) ** 3
def out_back(x, k=1.6): x = clamp(x); return 1 + (k + 1) * (x - 1) ** 3 + k * (x - 1) ** 2
LANG = ["en"]
DUR = [10.0]; CUES = [[]]; LEAD = 0.3; SIG = []; LIVE = [False]
def at(t, start=0.0, d=0.8, fn=None):
    v = (fn or out_cubic)((t * DUR[0] - start * DUR[0] - LEAD) / d); SIG.append(round(v, 3)); return v
def at_s(t, sec, d=0.8, fn=None):   # start at an absolute second within the scene
    v = (fn or out_cubic)((t * DUR[0] - sec) / d); SIG.append(round(v, 3)); return v
def cue(i, f=0.0):
    st, dd = CUES[0][min(i, len(CUES[0]) - 1)]; return st + dd * f
STATIC = [False]   # True when drawing a still figure (shows whole paths instead of motion)
def live(): LIVE[0] = True   # this picture changes every frame
def secs(t): return t * DUR[0]

# ---------- paper ----------
_paper = {}
def paper(w, h):
    if (w, h) not in _paper:
        rng = np.random.default_rng(3)
        n = rng.normal(0, 4, (h // 4, w // 4, 1)); p = np.clip(np.array(BG, float) + n, 0, 255).astype(np.uint8)
        _paper[(w, h)] = Image.fromarray(np.repeat(p, 3, 2) if p.shape[2] == 1 else p).resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(3))
    return _paper[(w, h)]

def mix(col, a): return tuple(int(BG[i] + (col[i] - BG[i]) * clamp(a)) for i in range(3))

class Canvas:
    """Draws in virtual 1000x700 coordinates at SS-times resolution."""
    def __init__(self):
        self.im = paper(L.W * SS, L.H * SS).copy(); self.d = ImageDraw.Draw(self.im)
    def P(self, x, y): return ((L.ox + x * L.s) * SS, (L.oy + y * L.s) * SS)
    def k(self, v): return v * L.s * SS
    def line(self, a, b, p=1.0, col=INK, w=4, alpha=1.0):
        if p <= 0 or alpha <= 0: return
        bx = a[0] + (b[0] - a[0]) * p; by = a[1] + (b[1] - a[1]) * p
        self.d.line([self.P(*a), self.P(bx, by)], fill=mix(col, alpha), width=max(1, int(self.k(w))))
    def poly(self, pts, p=1.0, col=INK, w=4, alpha=1.0):
        segs = list(zip(pts, pts[1:])); Ls = [math.dist(a, b) for a, b in segs]; tot = sum(Ls) * p
        for (a, b), l in zip(segs, Ls):
            if tot <= 0: break
            self.line(a, b, min(1, tot / max(l, 1e-6)), col, w, alpha); tot -= l
    def dashed(self, a, b, p=1.0, col=SOFT, w=3, n=10, alpha=1.0):
        for i in range(n):
            f0, f1 = i / n, i / n + 0.55 / n
            if f0 >= p: break
            f1 = min(f1, p)
            self.line((a[0] + (b[0] - a[0]) * f0, a[1] + (b[1] - a[1]) * f0), (a[0] + (b[0] - a[0]) * f1, a[1] + (b[1] - a[1]) * f1), 1, col, w, alpha)
    def arrow(self, a, b, p=1.0, col=AI, w=7, head=26, alpha=1.0):
        self.line(a, b, p, col, w, alpha)
        if p >= 0.97:
            ang = math.atan2(b[1] - a[1], b[0] - a[0])
            for s in (-1, 1):
                q = (b[0] - head * math.cos(ang + s * 0.45), b[1] - head * math.sin(ang + s * 0.45))
                self.line(b, q, 1, col, w, alpha)
    def rect(self, x0, y0, x1, y1, col=INK, w=3, r=14, fill=None, alpha=1.0):
        if alpha <= 0: return
        self.d.rounded_rectangle([self.P(x0, y0), self.P(x1, y1)], radius=int(self.k(r)), outline=mix(col, alpha) if w else None,
                                 width=max(1, int(self.k(w))) if w else 0, fill=mix(fill, alpha) if fill else None)
    def circle(self, x, y, r, col=INK, w=3, fill=None, alpha=1.0):
        if alpha <= 0 or r <= 0: return
        self.d.ellipse([self.P(x - r, y - r), self.P(x + r, y + r)], outline=mix(col, alpha) if w else None,
                       width=max(1, int(self.k(w))) if w else 0, fill=mix(fill, alpha) if fill else None)
    def ellipse(self, x, y, rx, ry, col=INK, w=3, fill=None, alpha=1.0):
        if alpha <= 0: return
        self.d.ellipse([self.P(x - rx, y - ry), self.P(x + rx, y + ry)], outline=mix(col, alpha) if w else None,
                       width=max(1, int(self.k(w))) if w else 0, fill=mix(fill, alpha) if fill else None)
    def polygon(self, pts, fill=INK, alpha=1.0, outline=None, w=3):
        if alpha <= 0: return
        self.d.polygon([self.P(*q) for q in pts], fill=mix(fill, alpha) if fill else None,
                       outline=mix(outline, alpha) if outline else None, width=max(1, int(self.k(w))) if outline else 0)
    def text(self, xy, s, face, px, col=INK, alpha=1.0, anchor="mm", maxw=None):
        if alpha <= 0 or not s: return
        size = px
        if maxw:
            while size > 14 and font(face, self.k(size)).getlength(s) > self.k(maxw): size -= 2
        self.d.text(self.P(*xy), s, font=font(face, self.k(size)), fill=mix(col, alpha), anchor=anchor)
    def wraptext(self, xy, s, face, px, maxw, col=INK, alpha=1.0, lh=1.25, maxlines=3):
        size = px
        while True:
            f = font(face, self.k(size)); lines = wrap_words(s, f, self.k(maxw))
            widest = max((f.getlength(l) for l in lines), default=0)
            if (len(lines) <= maxlines and widest <= self.k(maxw)) or size <= 18: break
            size -= 2
        y = xy[1] - (len(lines) - 1) * size * lh / 2
        for i, ln in enumerate(lines): self.text((xy[0], y + i * size * lh), ln, face, size, col, alpha)
    def person(self, cx, by, h, col=INK, alpha=1.0, seated=False):
        r = h * 0.13; bh = h * (0.45 if seated else 0.62); top = by - bh
        if alpha > 0:
            c = mix(col, alpha)
            self.d.ellipse([self.P(cx - r, top - 2.3 * r), self.P(cx + r, top - 0.3 * r)], fill=c)
            self.d.rounded_rectangle([self.P(cx - h * 0.2, top), self.P(cx + h * 0.2, by)], radius=int(self.k(h * 0.12)), fill=c)
        return (cx, top - 1.3 * r)

NO_START = "、。，．・：；？！」』）〕】ーぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ々"
def is_cjk(s): return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", s)) and not re.search(r"[A-Za-z]{3,}\s+[A-Za-z]{3,}", s)
def wrap_cjk(s, f, maxw):
    """Japanese: break by width, prefer just after 、/。, never start a line with closing punctuation or small kana."""
    lines, cur = [], ""
    for ch in s:
        if f.getlength(cur + ch) <= maxw or not cur:
            cur += ch; continue
        cut = len(cur)
        for k in range(len(cur) - 1, max(0, len(cur) - 8), -1):   # look back a few chars for a comma
            if cur[k] in "、，": cut = k + 1; break
        head, tail = cur[:cut], cur[cut:] + ch
        while tail and tail[0] in NO_START: head += tail[0]; tail = tail[1:]
        lines.append(head); cur = tail
    if cur:
        if lines and all(c in NO_START for c in cur): lines[-1] += cur
        else: lines.append(cur)
    return lines

def wrap_words(s, f, maxw):
    if is_cjk(s): return wrap_cjk(s, f, maxw)
    words = s.split(); lines, cur = [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if f.getlength(t) <= maxw or not cur: cur = t
        else: lines.append(cur); cur = w
    if cur: lines.append(cur)
    # avoid a single orphan word on the last line
    if len(lines) >= 2 and len(lines[-1].split()) == 1 and len(lines[-2].split()) > 2:
        a = lines[-2].split(); lines[-2] = " ".join(a[:-1]); lines[-1] = a[-1] + " " + lines[-1]
    return lines

# ---------- templates ----------
def T_text_card(c, t, p):
    a = at(t); has = bool(p.get("sub"))
    my = 290 if has else 320
    c.wraptext((500, my - 12 * (1 - a)), p.get("main", ""), SERIF_B, 64, 900, INK, a, maxlines=2)
    if has: c.text((500, 410), p["sub"], SANS, 34, SOFT, at(t, 0.04), maxw=900)
    u = at(t, 0.02, 1.0); y = 470 if has else 410
    c.line((500 - 150 * u, y), (500 + 150 * u, y), 1, AI, 3)

def T_name_card(c, t, p):
    a = at(t); c.rect(130, 170, 870, 500, INK, 3, 18, alpha=a)
    has = bool(p.get("concept"))
    c.text((500, 235), p.get("role", ""), SERIF, 30, SOFT, a, maxw=680)
    c.text((500, 325 if has else 345), p.get("name", ""), SERIF_B, 66, INK, a, maxw=680)
    if has:
        u = at(t, 0.05); c.line((360, 380), (640, 380), u, AI, 2)
        c.text((500, 432), p["concept"], SERIF_B, 40, AI, at(t, 0.07), maxw=680)

def T_flow(c, t, p):
    steps = p.get("steps", [])[:4]; n = len(steps) or 1
    bw = {1: 420, 2: 340, 3: 260, 4: 200}[n]; gap = {1: 0, 2: 170, 3: 90, 4: 60}[n]
    total = n * bw + (n - 1) * gap; x0 = 500 - total / 2
    xs = [x0 + bw / 2 + i * (bw + gap) for i in range(n)]
    y = 270
    for i, (s_, x) in enumerate(zip(steps, xs)):
        a = at(t, 0.04 + i * 0.12, 0.6)
        if a > 0:
            dy = 14 * (1 - a)
            c.rect(x - bw / 2, y - 80 + dy, x + bw / 2, y + 80 + dy, INK, 4, 18, alpha=a)
            c.wraptext((x, y + dy), s_, SERIF_B, 44, bw - 36, INK, a, maxlines=2)
        if i < n - 1: c.arrow((x + bw / 2 + 14, y), (xs[i + 1] - bw / 2 - 14, y), at(t, 0.1 + i * 0.12, 0.5), INK, 5, 20)
    if p.get("note"): c.text((xs[0], y + 120), p["note"], SANS, 26, SOFT, at(t, 0.12), maxw=bw + 160)
    if p.get("bracket"):
        b = at(t, 0.1 + n * 0.12, 0.9); l, r = xs[0] - bw / 2, xs[-1] + bw / 2
        c.poly([(l, 430), (l, 470), (r, 470), (r, 430)], b, AI, 5); c.line((500, 470), (500, 510), b, AI, 5)
        c.text((500, 575), p["bracket"], SERIF_B, 64, AI, at(t, 0.16 + n * 0.12), maxw=900)

def T_balance(c, t, p):
    heavy = -1 if p.get("heavy", "left") == "left" else 1
    tau = secs(t) - (0.3 * DUR[0] + LEAD)
    tilt = 0.30 * (1 - math.exp(-3.0 * tau) * math.cos(5.2 * tau)) if tau > 0 else 0.0
    if 0 < tau < 3: live()
    SIG.append(round(tilt, 3))
    cx, cy, Lb = 500, 210, 300
    lx, ly = cx - Lb * math.cos(tilt), cy - heavy * Lb * math.sin(tilt) * -1
    lx, ly = cx - Lb * math.cos(tilt), cy + (Lb * math.sin(tilt) if heavy < 0 else -Lb * math.sin(tilt))
    rx, ry = cx + Lb * math.cos(tilt), cy - (Lb * math.sin(tilt) if heavy < 0 else -Lb * math.sin(tilt))
    pa = at(t, 0, 0.7)
    c.line((cx, cy), (cx, 620), pa, INK, 6); c.line((410, 620), (590, 620), pa, INK, 6); c.line((lx, ly), (rx, ry), pa, INK, 6)
    for x, y, lab in ((lx, ly, p.get("left", "")), (rx, ry, p.get("right", ""))):
        c.line((x, y), (x - 85, y + 160), pa, INK, 3); c.line((x, y), (x + 85, y + 160), pa, INK, 3)
        c.line((x - 115, y + 160), (x + 115, y + 160), pa, INK, 6)
        c.text((x, y + 200), lab, SANS_M, 30, INK, pa, maxw=230)
    hx, hy = (lx, ly) if heavy < 0 else (rx, ry)
    for i, w in enumerate(p.get("weights", [])[:3]):
        a = at(t, 0.1 + i * 0.06, 0.6, out_back)
        if a > 0:
            yy = hy + 160 - 30 - i * 46 - (1 - a) * 150
            c.rect(hx - 95, yy - 21, hx + 95, yy + 21, None, 0, 8, fill=AI)
            c.text((hx, yy), w, SANS_M, 24, BG, 1, maxw=180)

def T_asym(c, t, p):
    a = at(t, 0, 0.6)
    w = c.person(220, 600, 260, INK, a); s = c.person(780, 600, 430, INK, a)
    c.text((220, 640), p.get("weak", ""), SANS_M, 30, INK, a, maxw=300)
    c.text((780, 640), p.get("strong", ""), SANS_M, 30, INK, a, maxw=300)
    c.arrow((300, 420), (650, 270), at(t, 0.15, 0.9), AI, 9, 30)
    c.text((440, 280), p.get("arrow", ""), SERIF_B, 38, AI, at(t, 0.25), maxw=320)
    c.dashed((650, 400), (310, 530), at(t, 0.45, 1.0), SOFT, 3, 9)
    if p.get("back"): c.text((500, 520), p["back"], SANS, 26, SOFT, at(t, 0.55), maxw=260)

def T_compare(c, t, p):
    rows = p.get("rows", [])[:4]
    a = at(t, 0, 0.6)
    c.text((270, 90), p.get("left_title", ""), SERIF_B, 40, INK, a, maxw=400)
    c.text((730, 90), p.get("right_title", ""), SERIF_B, 40, AI, a, maxw=400)
    c.line((500, 60), (500, 640), at(t, 0.02, 1.0), LIGHT, 3)
    c.line((80, 140), (920, 140), at(t, 0.02, 1.0), INK, 2)
    for i, (l, r) in enumerate(rows):
        y = 220 + i * 115; b = at(t, 0.08 + i * 0.1, 0.6)
        c.wraptext((270, y), l, SANS, 32, 400, INK, b, maxlines=2); c.wraptext((730, y), r, SANS_M, 32, 400, AI, b, maxlines=2)

def T_list(c, t, p):
    items = p.get("items", [])[:4]; hl = p.get("highlight", -1)
    if p.get("title"): c.text((500, 90), p["title"], SERIF, 34, SOFT, at(t, 0, 0.6), maxw=800)
    y0 = 350 - (len(items) - 1) * 60
    for i, it in enumerate(items):
        a = at(t, 0.05 + i * 0.12, 0.6); col = AI if i == hl else INK; y = y0 + i * 120
        c.circle(170, y, 34, col, 3, alpha=a); c.text((170, y), str(i + 1), SERIF_B, 34, col, a)
        c.text((230, y), it, SERIF_B if i == hl else SERIF, 40, col, a, anchor="lm", maxw=700)

def T_thinkers(c, t, p):
    a = at(t, 0, 0.6)
    l = c.person(270, 620, 380, INK, a); r = c.person(730, 620, 380, INK, a)
    c.text((270, 660), p.get("left", ""), SANS_M, 28, INK, a, maxw=360); c.text((730, 660), p.get("right", ""), SANS_M, 28, INK, a, maxw=360)
    hx, hy = (l if p.get("busy", "right") == "left" else r)
    for i in range(7):
        b = at(t, 0.15 + i * 0.05, 0.5, out_back)
        if b > 0:
            ang = -math.pi / 2 + (i - 3) * 0.42; rr = 110 + (i % 2) * 36
            x, y = hx + rr * math.cos(ang), hy - 50 + rr * math.sin(ang)
            c.ellipse(x, y, 24 * b, 18 * b, AI, 4)
    if p.get("arrow"):
        c.arrow((380, 110), (620, 110), at(t, 0.1), AI, 7)
        c.text((500, 60), p["arrow"], SERIF_B, 34, AI, at(t, 0.15), maxw=500)

def T_question(c, t, p):
    a = at(t, 0, 0.7, out_back)
    c.text((500, 290), "?", SERIF_B, 230 * (0.7 + 0.3 * a), AI, clamp(a))
    c.text((500, 520), p.get("text", ""), SERIF_B, 42, INK, at(t, 0.05), maxw=900)

def T_endcard(c, t, p):
    a = at(t, 0, 0.7)
    c.rect(110, 120, 890, 580, AI, 4, 22, alpha=a)
    c.text((500, 195), p.get("head", ""), SANS_M, 34, AI, a, maxw=700)
    lines = p.get("lines", [])[:2]
    for i, ln in enumerate(lines):
        c.text((500, 330 + i * 80 - (len(lines) - 1) * 40), ln, SERIF_B, 54, INK, a, maxw=720)
    if p.get("sub"): c.text((500, 505), p["sub"], SANS, 30, SOFT, at(t, 0.1), maxw=720)

# ---------- custom scenes ----------
def S_servant_master(c, t, p):
    a = at(t, 0, 0.7)
    c.line((60, 620), (940, 620), a, SOFT, 3)
    c.rect(360, 120, 520, 320, SOFT, 3, 2, alpha=a); c.line((440, 120), (440, 320), 1, SOFT, 3, a); c.line((360, 220), (520, 220), 1, SOFT, 3, a)
    c.poly([(620, 620), (620, 470), (820, 470), (820, 620)], a, SOFT, 6); c.line((800, 470), (800, 320), a, SOFT, 6)
    m = c.person(720, 475, 330, INK, a, seated=True); s = c.person(230, 620, 430, INK, a)
    for k in range(5):
        c.line((s[0] + 40, s[1] - 10 + k * 20), (m[0] - 45, m[1] - 25 + k * 16), at(t, 0.18 + k * 0.06, 0.6), AI, 3)
    c.text((m[0] + 120, m[1] - 110), "?", SERIF_B, 100, AI, at(t, 0.55, 0.6, out_back))

def S_hierarchy(c, t, p):
    a = at(t, 0, 0.7)
    c.line((60, 620), (940, 620), a, SOFT, 3); c.poly([(520, 620), (520, 430), (920, 430), (920, 620)], a, SOFT, 4)
    top = c.person(720, 430, 330, INK, a); bot = c.person(270, 620, 300, INK, a)
    c.text((720, 470), p.get("top", ""), SANS_M, 28, INK, a, maxw=300); c.text((270, 660), p.get("bottom", ""), SANS_M, 28, INK, a, maxw=300)
    c.arrow((620, 220), (370, 380), at(t, 0.2), AI, 9)
    c.dashed((330, 470), (600, 300), at(t, 0.4, 1.0), SOFT, 3, 8)

def S_nations(c, t, p):
    a = at(t, 0, 0.8)
    c.circle(700, 330, 220, INK, 4, fill=LIGHT, alpha=a); c.circle(230, 460, 70, INK, 4, fill=LIGHT, alpha=a)
    c.text((700, 330), p.get("big", ""), SERIF_B, 40, INK, a, maxw=360); c.text((230, 580), p.get("small", ""), SANS_M, 28, INK, a, maxw=260)
    for k in range(6):
        ang = -0.9 + k * 0.32
        c.line((230 + 70 * math.cos(ang), 460 + 70 * math.sin(ang)), (700 - 220 * math.cos(0.6 - k * 0.22), 330 + 220 * math.sin(0.6 - k * 0.22)), at(t, 0.15 + k * 0.05, 0.6), AI, 3)

def S_busy_mind(c, t, p, calm=False):
    a = at(t, 0, 0.6); h = c.person(500, 640, 420, INK, a)
    c.text((500, 675), p.get("label", ""), SANS_M, 28, INK, a, maxw=500)
    n = 1 if calm else 9
    for i in range(n):
        b = at(t, 0.12 + i * 0.04, 0.5, out_back)
        ang = -math.pi / 2 + ((i - 4) * 0.36 if not calm else 0.5); rr = 120 + (i % 3) * 40
        c.ellipse(h[0] + rr * math.cos(ang), h[1] - 40 + rr * math.sin(ang), 30 * b, 22 * b, AI, 4)

def S_tennis(c, t, p):
    if STATIC[0]:
        c.rect(250, 40, 750, 660, INK, 3, 0); c.line((250, 350), (750, 350), 1, INK, 5); c.line((500, 40), (500, 660), 1, LIGHT, 2)
        c.circle(500, 600, 16, None, 0, fill=INK)
        pts = [(320 if k % 2 == 0 else 680, 90 + k * 45) for k in range(6)]
        for k in range(len(pts) - 1): c.arrow(pts[k], pts[k + 1], 1, AI, 3, 16, alpha=0.35 + 0.13 * k)
        c.circle(*pts[-1], 16, None, 0, fill=AI)
        return
    a = at(t, 0, 0.7); live()
    c.rect(250, 40, 750, 660, INK, 3, 0, alpha=a); c.line((250, 350), (750, 350), a, INK, 5)
    c.line((500, 40), (500, 660), a, LIGHT, 2)
    still = (500, 600); c.circle(*still, 16, None, 0, fill=INK, alpha=a)
    ts = max(0.0, secs(t) - 0.6); period = 1.6
    pts = []
    for k in range(0, int(ts / period * 2) + 2):
        pts.append((300 if k % 2 == 0 else 700, 110 + (k % 2) * 30))
    ph = (ts % period) / period * 2; idx = int(ts / period * 2)
    xa = 300 if idx % 2 == 0 else 700; xb = 700 if idx % 2 == 0 else 300
    x = xa + (xb - xa) * smooth(ph % 1); y = 120 + 20 * math.sin(math.pi * (ph % 1))
    trail = [(300 + (400 if (idx - j) % 2 else 0), 120) for j in range(min(idx, 5), 0, -1)]
    if a > 0:
        for j in range(len(trail) - 1): c.line(trail[j], trail[j + 1], 1, AI, 2, 0.15 + 0.12 * j)
        if trail: c.line(trail[-1], (x, y), 1, AI, 2, 0.6)
    c.circle(x, y, 16, None, 0, fill=AI, alpha=a)
    bx = still[0] + (x - still[0]) * (ph % 1); by = still[1] + (y - still[1]) * (ph % 1)
    c.circle(bx, by, 7, None, 0, fill=SOFT, alpha=a)

def S_palm(c, t, p):
    a = at(t, 0, 0.8); live()
    c.ellipse(500, 440, 230, 190, INK, 4, alpha=a)
    for i, (fx, h) in enumerate(((330, 190), (430, 240), (530, 250), (630, 210))):
        c.rect(fx - 38, 300 - h, fx + 38, 300, INK, 4, 38, alpha=a)
    c.rect(700, 360, 860, 430, INK, 4, 35, alpha=a)
    ang = secs(t) * 1.6
    x, y = 500 + 150 * math.cos(ang), 450 + 110 * math.sin(ang)
    c.person(x, y + 30, 90, AI, at(t, 0.05))

def S_hourglass(c, t, p):
    a = at(t, 0, 0.7); u = at(t, 0.05, 2.0)
    c.polygon([(380, 120), (620, 120), (505, 350), (495, 350)], fill=None, outline=INK, w=4, alpha=a)
    c.polygon([(495, 350), (505, 350), (620, 580), (380, 580)], fill=None, outline=INK, w=4, alpha=a)
    top_h = 180 * (1 - u)
    if top_h > 2: c.polygon([(500 - (top_h / 230) * 110, 350 - top_h), (500 + (top_h / 230) * 110, 350 - top_h), (502, 345), (498, 345)], fill=SOFT, alpha=a)
    c.line((500, 352), (500, 560), 1, SOFT, 2, a * (1 - u))
    c.text((500, 500), "?", SERIF_B, 120 * max(u, 0.01), AI, u)

def S_ruler(c, t, p):
    a = at(t, 0, 0.6); h = c.person(400, 620, 420, INK, a)
    fade = p.get("fade", False); f = 1 - (at(t, 0.35, 2.5) if fade else 0)
    c.rect(470, 380, 690, 420, AI, 3, 4, alpha=a * f)
    for k in range(9): c.line((485 + k * 25, 380), (485 + k * 25, 395 if k % 2 else 402), 1, AI, 2, a * f)
    c.line((470, 400), (440, 420), a, INK, 10)

def S_fog(c, t, p):
    a = at(t, 0, 0.7); live()
    c.person(230, 620, 420, INK, a)
    o = c.person(740, 620, 400, INK, 0.25 * a)
    ts = secs(t)
    for k in range(6):
        x = 560 + ((ts * 14 + k * 120) % 420); y = 260 + k * 60
        c.ellipse(x, y, 150, 22, None, 0, fill=LIGHT, alpha=0.6 * a)
    c.text((o[0], o[1]), "?", SERIF_B, 90, AI, at(t, 0.2))

def S_faded_line(c, t, p):
    a = at(t, 0, 0.7); fade = 1 - 0.85 * at(t, 0.4, 2.5)
    for k in range(14):
        y0 = 80 + k * 40; al = a * fade * (1 - k / 18)
        c.line((620, y0), (620, y0 + 22), 1, SOFT, 4, al)
    x = 200 + 280 * at(t, 0.1, 2.2)
    c.circle(x, 420, 34, INK, 0, fill=INK, alpha=a)
    c.text((x, 330), "?", SERIF_B, 70, AI, at(t, 0.45))

def S_dealer(c, t, p):
    st = p.get("stage", "ask"); a = at(t, 0, 0.6)
    c.line((60, 620), (940, 620), a, SOFT, 3)
    c.rect(330, 430, 670, 455, INK, 3, 4, fill=LIGHT, alpha=a); c.line((360, 455), (360, 620), a, INK, 4); c.line((640, 455), (640, 620), a, INK, 4)
    sales_a = a * (0.25 if st == "decide" else 1)
    c.person(640, 430, 300, INK, sales_a, seated=True)
    lean = 30 * at(t, 0.1) if st == "ask" else 0
    cust = c.person(240 + lean, 620, 400, INK, a)
    c.polygon([(470, 380), (540, 380), (555, 400), (540, 420), (470, 420)], fill=None, outline=INK, w=3, alpha=a)
    c.text((508, 400), "$", SANS_M, 28, INK, a)
    if st == "ask":
        b = at(t, 0.15, 0.5, out_back); c.rect(260, 150, 470, 230, AI, 3, 30, alpha=b); c.text((365, 190), p.get("ask_label", "Lower?"), SANS_M, 34, AI, b, maxw=190)
    if st == "locked":
        b = at(t, 0.15, 0.6, out_back); cx, cy = 505, 320
        c.rect(cx - 40, cy - 10, cx + 40, cy + 50, None, 0, 6, fill=AI, alpha=b)
        c.d.arc([c.P(cx - 26, cy - 52), c.P(cx + 26, cy + 8)], 180, 360, fill=mix(AI, b), width=max(1, int(c.k(9))))
    if st == "decide":
        c.arrow((cust[0] + 40, cust[1] - 20), (cust[0] + 220, cust[1] - 140), at(t, 0.15), AI, 6)
        c.text((cust[0] + 260, cust[1] - 170), p.get("buy_label", "Buy"), SERIF_B, 36, AI, at(t, 0.2))
        c.arrow((cust[0] - 40, cust[1] + 20), (cust[0] - 160, cust[1] + 120), at(t, 0.25), SOFT, 6)
        c.text((cust[0] - 160, cust[1] + 170), p.get("leave_label", "Leave"), SERIF_B, 36, SOFT, at(t, 0.3))
        for i in range(5):
            b = at(t, 0.35 + i * 0.05, 0.5, out_back); ang = -math.pi / 2 + (i - 2) * 0.45
            c.ellipse(cust[0] + 110 * math.cos(ang), cust[1] - 40 + 110 * math.sin(ang), 20 * b, 15 * b, AI, 3)

def _car(c, x, y, facing, a):
    if a <= 0: return
    w = 260
    c.rect(x - w / 2, y - 80, x + w / 2, y, None, 0, 26, fill=INK, alpha=a)
    rx = x - 26 * facing
    c.rect(rx - 70, y - 140, rx + 70, y - 70, None, 0, 22, fill=INK, alpha=a)
    c.rect(rx - 48 + 10 * facing, y - 128, rx + 48 + 10 * facing, y - 84, None, 0, 8, fill=BG, alpha=1)
    for wx in (x - 82, x + 82): c.circle(wx, y, 33, INK, 9, fill=BG, alpha=a)

def _wheel(c, x, y, r, ang, a):
    c.circle(x, y, r, AI, 6, alpha=a); c.circle(x, y, 6, None, 0, fill=AI, alpha=a)
    for k in range(3):
        th = ang + k * 2 * math.pi / 3; c.line((x, y), (x + r * math.cos(th), y + r * math.sin(th)), 1, AI, 5, a)

def S_chicken(c, t, p):
    ts = secs(t); live(); sp = 110 / DUR[0]
    c.line((20, 560), (980, 560), at(t), SOFT, 4)
    for k in range(7): c.line((40 + k * 140, 600), (100 + k * 140, 600), at(t, 0.01 * k), SOFT, 3)
    lx = lambda s: 200 + sp * s; rx = lambda s: 800 - sp * s
    _car(c, lx(ts), 560, 1, at(t, 0, 0.6)); _car(c, rx(ts), 560, -1, at(t, 0, 0.6))
    thr = cue(1, 0.82) if len(CUES[0]) > 1 else 0.45 * DUR[0]; tt = ts - thr
    if tt > 0:
        x0, y0 = lx(thr) - 10, 440; vx, vy, g = -60, -640, 1300
        for lag, al in ((0.06, 0.18), (0.0, 1.0)):
            u = tt - lag
            if u <= 0: continue
            x, y = x0 + vx * u, y0 + vy * u + 0.5 * g * u * u; r = 28 + 14 * min(1.0, u / 1.4)
            if y - r < 900: _wheel(c, x, y, r, 1.3 * u, al)
SFX_HOOKS = {"chicken": lambda: [(cue(1, 0.82) if len(CUES[0]) > 1 else 0.45 * DUR[0], "whoosh")]}

def S_mast(c, t, p):
    a = at(t, 0, 0.7); live()
    c.line((500, 60), (500, 560), a, INK, 8); c.line((380, 140), (620, 140), a, INK, 6)
    c.person(500, 520, 300, INK, a)
    r = at(t, 0.15, 0.9)
    for k in range(3): c.line((440, 360 + k * 45), (560, 380 + k * 45), r, AI, 6)
    ts = secs(t)
    for row in range(3):
        y = 580 + row * 35; pts = [(x, y + 10 * math.sin(x / 50 + ts * 1.5 + row)) for x in range(60, 950, 20)]
        c.poly(pts, a, AI if row == 0 else SOFT, 3)

def S_child(c, t, p):
    a = at(t, 0, 0.6)
    tall = c.person(640, 620, 460, INK, a); kid = c.person(420, 620, 230, INK, a)
    tug = 8 * math.sin(secs(t) * 6) if secs(t) > 1 else 0
    if secs(t) > 1: live()
    c.line((460, 470), (560 + tug, 430), a, INK, 8)
    for i in range(4):
        b = at(t, 0.1 + i * 0.12, 0.5, out_back)
        x, y = 260 + (i % 2) * 60, 120 + i * 70
        c.rect(x - 85 * b, y - 28 * b, x + 85 * b, y + 28 * b, AI, 3, 26, alpha=min(1, b))
        c.text((x, y), p.get("plea", "please!"), SANS_M, 28 * max(b, 0.01), AI, min(1, b), maxw=160)

def S_recorder(c, t, p):
    a = at(t, 0, 0.6)
    c.person(250, 640, 340, INK, a); c.person(750, 640, 340, INK, a)
    for i, (x, y) in enumerate(((330, 280), (670, 300))):
        b = at(t, 0.08 + i * 0.08, 0.5, out_back); c.rect(x - 60 * b, y - 26 * b, x + 60 * b, y + 26 * b, INK, 3, 24, alpha=min(1, b))
    b = at(t, 0.2, 0.7)
    c.rect(430, 330, 570, 560, INK, 4, 18, fill=BG, alpha=b); c.rect(445, 360, 555, 520, LIGHT, 0, 6, fill=LIGHT, alpha=b)
    pulse = 0.55 + 0.45 * math.sin(secs(t) * 4); live()
    c.circle(470, 380, 9, None, 0, fill=AI, alpha=b * pulse); c.text((515, 381), "REC", SANS_M, 22, AI, b)
    for k in range(5):
        hgt = 20 + 30 * abs(math.sin(secs(t) * 3 + k)); c.line((470 + k * 15, 460 - hgt / 2), (470 + k * 15, 460 + hgt / 2), 1, AI, 6, b)

def S_audience(c, t, p):
    a = at(t, 0, 0.6)
    c.person(440, 560, 260, INK, a); c.person(560, 560, 260, INK, a)
    for i in range(14):
        ang = math.pi + i * (math.pi * 2 / 14); x = 500 + 420 * math.cos(ang); y = 430 + 220 * math.sin(ang) * 0.9
        c.person(x, y + 50, 100, SOFT if i % 4 else AI, at_s(t, 0.6 + i * 0.07, 0.5))
    if p.get("label"): c.text((500, 660), p["label"], SANS_M, 30, INK, at(t, 0.3), maxw=700)

def S_referee_board(c, t, p):
    a = at(t, 0, 0.7); x0, y0, sz = 260, 110, 420
    for i in range(8):
        for j in range(8):
            if (i + j) % 2: c.rect(x0 + i * sz / 8, y0 + j * sz / 8, x0 + (i + 1) * sz / 8, y0 + (j + 1) * sz / 8, None, 0, 0, fill=LIGHT, alpha=a)
    c.rect(x0, y0, x0 + sz, y0 + sz, INK, 4, 0, alpha=a)
    for (i, j, col) in ((2, 6, INK), (5, 1, AI), (4, 4, INK), (1, 2, AI)):
        c.circle(x0 + (i + .5) * sz / 8, y0 + (j + .5) * sz / 8, 18, None, 0, fill=col, alpha=at(t, 0.05))
    if p.get("referee"):
        b = at(t, 0.2, 0.7); h = c.person(820, 620, 380, INK, b)
        r = at(t, 0.35, 0.6, out_back)
        c.line((860, 420), (900, 420 - 170 * r), 1, INK, 6, b); c.polygon([(900, 420 - 170 * r), (970, 400 - 170 * r), (900, 380 - 170 * r)], fill=AI, alpha=b * clamp(r))

def S_crowd(c, t, p):
    rng = np.random.default_rng(5)
    for row in range(4):
        n = 7 + row; h = 120 + row * 45; y = 300 + row * 110
        for i in range(n):
            x = 80 + (840 / (n - 1)) * i + (row % 2) * 20 + rng.uniform(-10, 10)
            col = AI if (row * 7 + i) % 9 == 4 else INK
            c.person(x, y, h, col, at(t, 0.02 * row + 0.01 * i, 0.5))

def S_line_wait(c, t, p):
    if STATIC[0]:
        c.rect(250, 80, 750, 680, INK, 3, 0); c.line((250, 380), (750, 380), 1, INK, 5)
        c.circle(500, 630, 16, None, 0, fill=INK)
        c.dashed((520, 600), (690, 40), 1, AI, 3, 14); c.circle(690, 40, 13, None, 0, fill=AI)
        c.text((830, 50), "OUT", SERIF_B, 54, AI)
        return
    a = at(t, 0, 0.7)
    c.rect(250, 40, 750, 660, INK, 3, 0, alpha=a); c.line((250, 350), (750, 350), a, INK, 5)
    u = at(t, 0.2, 2.6, smooth)
    x, y = 520 + 120 * u, 600 - 640 * u
    c.circle(x, y, 12, None, 0, fill=AI, alpha=a)
    c.circle(500, 610, 16, None, 0, fill=INK, alpha=a)
    if u > 0.93: c.text((720, 40), "OUT", SERIF_B, 54, AI, at(t, 0.2 + 2.6 / max(DUR[0], 1) * 0.95, 0.4, out_back))

def S_gaze_everywhere(c, t, p):
    a = at(t, 0, 0.6); c.person(500, 600, 320, INK, a); live()
    for i in range(10):
        ang = -math.pi + i * (math.pi / 9); x = 500 + 380 * math.cos(ang); y = 360 + 280 * math.sin(ang) * 0.85
        b = at(t, 0.08 + i * 0.04, 0.5, out_back); blink = 1 if (int(secs(t) * 2 + i) % 7) else 0.25
        c.ellipse(x, y, 42 * b, 22 * b * blink, AI, 3); c.circle(x, y, 9 * b * blink, None, 0, fill=AI, alpha=min(1, b))

def S_king(c, t, p):
    a = at(t, 0, 0.7)
    c.rect(330, 400, 670, 440, INK, 3, 4, fill=LIGHT, alpha=a)
    k = c.person(500, 400, 300, INK, a)
    c.polygon([(455, k[1] - 50), (470, k[1] - 95), (485, k[1] - 60), (500, k[1] - 105), (515, k[1] - 60), (530, k[1] - 95), (545, k[1] - 50)], fill=AI, alpha=at(t, 0.1))
    for i in range(9):
        x = 110 + i * 97; h = c.person(x, 650, 120, SOFT, at(t, 0.15 + i * 0.03, 0.5))
        c.line((x, h[1] - 20), (500 + (x - 500) * 0.3, 380), at(t, 0.3 + i * 0.03, 0.5), LIGHT, 2)

def S_stage(c, t, p):
    a = at(t, 0, 0.7); opened = p.get("curtain", "closed") == "open"
    c.line((60, 580), (940, 580), a, INK, 5); c.line((60, 600), (940, 600), a, SOFT, 2)
    c.person(330, 580, 320, INK, a)
    back = c.person(780, 580, 290, INK, a * (0.6 if not opened else 1))
    c.text((330, 630), p.get("front_label", "front stage"), SANS_M, 28, INK, a); c.text((780, 630), p.get("back_label", "backstage"), SANS_M, 28, SOFT if not opened else AI, a)
    o = at(t, 0.25, 1.6) if opened else 0
    top = 90 + 400 * o
    if top < 575:
        for k in range(7):
            x = 560 + k * 14
            c.poly([(x + 8 * math.sin((y / 40) + k), y) for y in range(int(top), 575, 15)], a, AI, 5)
    c.line((520, 80), (980, 80), a, INK, 5)

def S_walls(c, t, p):
    a = at(t, 0, 0.7); fade = 1 - (at(t, 0.35, 2.0) if p.get("fade") else 0)
    c.rect(100, 150, 900, 600, INK, 3, 4, alpha=a)
    c.line((500, 150), (500, 600), 1, INK, 10, a * fade)
    c.text((300, 200), p.get("left_label", "staff room"), SANS_M, 30, SOFT, a); c.text((700, 200), p.get("right_label", "classroom"), SANS_M, 30, SOFT, a)
    c.person(300, 560, 270, INK, a)
    for i in range(3): c.person(620 + i * 90, 560, 170, SOFT, a)
    c.person(780, 560, 260, INK, a * (0.15 if fade > 0.5 else 1))

def S_spiral(c, t, p):
    a = at(t, 0, 2.2)
    pts = [(500 + (280 - th * 15) * math.cos(th), 350 + (280 - th * 15) * 0.8 * math.sin(th)) for th in np.linspace(0, 17, 220)]
    c.poly(pts, a, AI, 4)
    for i in range(7):
        th = 1 + i * 2.2; r = 280 - th * 15; x, y = 500 + r * math.cos(th), 350 + r * 0.8 * math.sin(th)
        b = at(t, 0.05 + i * 0.05, 0.5, out_back); sz = 34 * (1 - i / 8)
        c.ellipse(x, y - 30, sz * 1.3 * b, sz * b, INK, 3)

def S_stalemate(c, t, p):
    a = at(t, 0, 0.6); live()
    l = c.person(230, 620, 380, INK, a); r = c.person(770, 620, 380, INK, a)
    ts = secs(t)
    for k in range(2):
        ph = ((ts * 0.45) + k * 0.5) % 1.0; d = 1 if int(ts * 0.45 + k * 0.5) % 2 == 0 else -1
        u = smooth(ph); x = (300 + 400 * u) if d > 0 else (700 - 400 * u); y = 220 - 90 * math.sin(math.pi * u)
        c.circle(x, y, 38, AI, 4, alpha=a); c.text((x, y), "?", SERIF_B, 46, AI, a)

def S_n_chess(c, t, p):
    live()
    for k in range(4):
        b = at(t, 0.04 + k * 0.08, 0.7); sk = 0.35 + 0.08 * k + 0.02 * math.sin(secs(t) * 0.6 + k)
        ox, oy, sz = 260 + k * 70, 140 + k * 70, 300
        quad = lambda u, v: (ox + u * sz + v * sz * sk, oy + v * sz * 0.55)
        for i in range(6):
            for j in range(6):
                if (i + j) % 2:
                    c.polygon([quad(i / 6, j / 6), quad((i + 1) / 6, j / 6), quad((i + 1) / 6, (j + 1) / 6), quad(i / 6, (j + 1) / 6)], fill=AI if k == 3 else LIGHT, alpha=b * (0.9 if k == 3 else 0.8))
        c.poly([quad(0, 0), quad(1, 0), quad(1, 1), quad(0, 1), quad(0, 0)], b, INK, 3)

def S_screenshot(c, t, p):
    a = at(t, 0, 0.6)
    c.rect(120, 140, 360, 600, INK, 4, 24, alpha=a)
    c.rect(150, 230, 310, 290, None, 0, 18, fill=LIGHT, alpha=a); c.rect(170, 320, 330, 380, None, 0, 18, fill=LIGHT, alpha=a)
    b = at(t, 0.15, 0.7); c.dashed((160, 310), (340, 310), b, AI, 3, 8); c.dashed((160, 390), (340, 390), b, AI, 3, 8)
    c.dashed((160, 310), (160, 390), b, AI, 3, 4); c.dashed((340, 310), (340, 390), b, AI, 3, 4)
    c.rect(520, 120, 900, 420, INK, 4, 10, alpha=a); c.line((710, 420), (710, 480), a, INK, 4); c.line((640, 480), (780, 480), a, INK, 4)
    m = at(t, 0.3, 1.2)
    x = 250 + (710 - 250) * m; y = 350 + (270 - 350) * m; sc = 1 + 1.3 * m
    c.rect(x - 80 * sc, y - 30 * sc, x + 80 * sc, y + 30 * sc, None, 0, 18 * sc, fill=AI, alpha=clamp(b))
    for i in range(5): c.person(560 + i * 80, 650, 110, SOFT, at(t, 0.5 + i * 0.03, 0.5))

SCENES = {k[2:]: v for k, v in globals().items() if k.startswith("S_")}
SCENES["calm_mind"] = lambda c, t, p: S_busy_mind(c, t, p, calm=True)
TEMPLATES = {k[2:]: v for k, v in globals().items() if k.startswith("T_")}

def draw_visual(c, t, vis):
    tpl = vis.get("template", "text_card"); p = vis.get("params", {})
    if tpl == "scene": SCENES.get(p.get("name"), lambda c, t, p: T_text_card(c, t, {"main": p.get("name", "")}))(c, t, p)
    else: TEMPLATES.get(tpl, T_text_card)(c, t, p)

# ---------- overlay (1x, on the zoomed art) ----------
LABELS = {"en": {"prior_work": "Prior work", "author": "My view"}, "ja": {"prior_work": "先行研究", "author": "私の考え"}}
def overlay(im, sc, t, sub, kind):
    d = ImageDraw.Draw(im)
    lab = LABELS[LANG[0]].get(sc["claim_type"])
    if lab:
        f = font(SANS_M, 30 if kind == "long" else 34); w = f.getlength(lab) + 56; x, y = L.label
        d.rounded_rectangle([x, y, x + w, y + 60], radius=30, outline=AI, width=3); d.text((x + w / 2, y + 31), lab, font=f, fill=AI, anchor="mm")
    tel = sc["visual"].get("telop", "")
    if tel:
        a = out_cubic((secs(t) - 0.7) / 0.7)
        if a > 0:
            f = font(SERIF_B, L.telop_px)
            while f.getlength(tel) > L.W - 120 and f.size > 24: f = font(SERIF_B, f.size - 2)
            d.text((L.W / 2, L.telop_y), tel, font=f, fill=mix(INK, a), anchor="mm")
            uw = 200 * a; d.line([(L.W / 2 - uw, L.telop_y + 42), (L.W / 2 + uw, L.telop_y + 42)], fill=mix(AI, a), width=3)
    if sub:
        px = L.sub_px
        while True:
            f = font(SANS_M, px); lines = wrap_words(sub, f, L.sub_w)
            if len(lines) <= L.sub_lines or px <= 26: break
            px -= 2
        lh = px * 1.45; y0 = L.sub_y - (len(lines) - 1) * lh / 2
        for i, ln in enumerate(lines): d.text((L.W / 2, y0 + i * lh), ln, font=f, fill=INK, anchor="mm")

# ---------- voice ----------
_k = None
def kokoro():
    global _k
    if _k is None:
        from kokoro_onnx import Kokoro
        D = os.environ.get("KOKORO_DIR", os.path.expanduser("~/kokoro"))
        _k = Kokoro(f"{D}/kokoro-v1.0.onnx", f"{D}/voices-v1.0.bin")
    return _k
VOICE = os.environ.get("VOICE", "bm_lewis"); SPEED = float(os.environ.get("SPEED", "0.95"))
JA_STYLE = int(os.environ.get("VOICE_STYLE", "13"))   # 青山龍星: 13 = normal, 84 = しっとり
SPLIT = re.compile(r"(?:(?<=[.?!])|(?<=[.?!][\u201d\u2019\"']))\s+(?=[A-Z\"'(\u201c\u2018])")
def sentences(s):
    if LANG[0] == "ja": return [x.strip() for x in re.split(r"(?<=[。？！])", s.strip()) if x.strip()]
    return [x.strip() for x in SPLIT.split(s.strip()) if x.strip()]
def _resample(x, sr):
    t_new = np.arange(int(len(x) * 48000 / sr)) * sr / 48000
    return np.interp(t_new, np.arange(len(x)), x).astype(np.float32)
def tts(text):
    if LANG[0] == "ja":
        sys.path.insert(0, os.environ.get("VV_DIR", os.path.expanduser("~/vv"))); import vv
        with wave.open(io.BytesIO(vv.tts(text, JA_STYLE)), "rb") as w:
            sr = w.getframerate(); x = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768.0
        return _resample(x, sr), 48000
    x, sr = kokoro().create(text, voice=VOICE, speed=SPEED, lang="en-gb" if VOICE.startswith("b") else "en-us")
    return _resample(x, sr), 48000
GAP = 0.32
def tts_scene(sc, cache_dir):
    disp = sentences(sc["narration"]); rd = sentences(sc.get("tts_text") or sc["narration"])
    if len(rd) != len(disp): rd = disp
    parts, chunks = [], []
    for dsp, r in zip(disp, rd):
        tag = f"ja|{JA_STYLE}" if LANG[0] == "ja" else f"{VOICE}|{SPEED}"
        key = os.path.join(cache_dir, hashlib.md5(f"{tag}|{r}".encode()).hexdigest() + ".npy")
        if os.path.exists(key): x = np.load(key)
        else: x, _ = tts(r); np.save(key, x)
        chunks.append((dsp, len(x) / 48000)); parts += [x, np.zeros(int(48000 * GAP), np.float32)]
    audio = np.concatenate([np.zeros(int(48000 * 0.3), np.float32)] + parts + [np.zeros(int(48000 * 0.4), np.float32)])
    return audio, 48000, chunks

# ---------- music / sfx ----------
def ambient(dur, sr=48000):
    t = np.arange(int(dur * sr)) / sr; out = np.zeros_like(t)
    chords = [[146.83, 220.0, 293.66, 369.99], [130.81, 196.0, 261.63, 329.63], [110.0, 164.81, 220.0, 277.18], [123.47, 185.0, 246.94, 293.66]]
    seg = 8.0
    for i in range(int(dur // seg) + 2):
        st = i * seg; ch = chords[i % len(chords)]
        lo, hi = max(0, int((st - seg * 0.2) * sr)), min(len(t), int((st + seg * 1.2) * sr))
        if lo >= hi: continue
        tt = t[lo:hi]; env = np.clip(1 - np.abs((tt - st - seg / 2) / (seg * 0.62)), 0, 1) ** 1.5
        for f in ch:
            for dt in (-0.7, 0.7): out[lo:hi] += env * np.sin(2 * np.pi * (f + dt) * tt) * 0.03
    out *= 0.75 + 0.25 * np.sin(2 * np.pi * 0.07 * t)
    for d_, g in ((0.31, 0.35), (0.53, 0.25)):
        k = int(d_ * sr); out[k:] += out[:-k] * g
    return out * np.minimum(1, np.minimum(t / 2.0, (dur - t) / 2.5)) * 0.5
def chime(sr=48000):
    t = np.arange(int(1.6 * sr)) / sr
    return sum(np.sin(2 * np.pi * f * t) * a for f, a in ((880, .5), (1318.5, .25), (1760, .12))) * np.exp(-t * 3.2) * 0.10
def whoosh(sr=48000, dur=0.7):
    n = int(dur * sr); t = np.arange(n) / sr; x = np.random.default_rng(7).normal(0, 1, n)
    out = np.zeros(n); y1 = y2 = 0.0; fc = 2200 * np.exp(-t * 2.2) + 300
    for i in range(n):
        f = 2 * math.sin(math.pi * fc[i] / sr); hp = x[i] - y2 - 0.9 * y1; y1 += f * hp; y2 += f * y1; out[i] = y1
    return out / (np.abs(out).max() + 1e-9) * np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 2 * 0.05
SOUNDS = {"whoosh": whoosh}
def write_wav(path, x, sr):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())

# ---------- main ----------
def set_scene(dur, ch):
    DUR[0] = dur; acc = 0.3; CUES[0] = []
    for _, d in ch: CUES[0].append((acc, d)); acc += d + GAP

def render_art(sc, t):
    SIG.clear(); LIVE[0] = False
    c = Canvas(); draw_visual(c, t, sc["visual"])
    return c.im.reduce(SS), tuple(SIG), LIVE[0]

def zoom1x(im, z):
    if z <= 1.0005: return im.copy()
    w, h = im.size; cw, ch = w / z, h / z; x0 = (w - cw) / 2; y0 = (h - ch) * 0.42
    return im.transform((w, h), Image.EXTENT, (x0, y0, x0 + cw, y0 + ch), Image.BILINEAR)

def main():
    global L
    src, out = sys.argv[1], sys.argv[2]; frames_only = "--frames-only" in sys.argv
    only = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else None
    data = json.load(open(src)); kind = data.get("kind", "long"); L = Layout(kind); LANG[0] = data.get("lang", "en")
    os.makedirs(out, exist_ok=True); tmp = os.path.join(out, "tmp_" + data["id"]); os.makedirs(tmp, exist_ok=True)
    cache = os.environ.get("TTS_CACHE", os.path.expanduser("~/.cache/blog-to-youtube/tts")); os.makedirs(cache, exist_ok=True)
    voice, timeline = [], []
    for sc in data["scenes"]:
        a, sr, ch = tts_scene(sc, cache); voice.append(a); timeline.append((sc, len(a) / sr, ch))
    total = sum(d for _, d, _ in timeline); print(data["id"], "duration", round(total, 1), "s", flush=True)
    if frames_only:
        for sc, dur, ch in timeline:
            if only and sc["id"] not in only: continue
            set_scene(dur, ch); art, _, _ = render_art(sc, 0.97)
            im = art.copy(); overlay(im, sc, 0.97, ch[-1][0] if ch else "", kind)
            im.save(os.path.join(out, f"{data['id']}_{sc['id']}.png"))
        return
    parts = []; prev_last = None; XF = 9
    for si, (sc, dur, ch) in enumerate(timeline):
        set_scene(dur, ch); n = int(round(dur * FPS))
        path = os.path.join(tmp, f"{si:03d}_{sc['id']}.mp4")
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            parts.append(path)
            if si + 1 < len(timeline):   # need the last frame for the next crossfade
                art, _, _ = render_art(sc, (n - 1) / FPS / dur); im = zoom1x(art, 1.03); overlay(im, sc, (n - 1) / FPS / dur, ch[-1][0] if ch else "", kind)
                prev_last = np.asarray(im).astype(np.float32)
            continue
        part = path + ".part.mp4"
        p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{L.W}x{L.H}", "-r", str(FPS), "-i", "-",
                              "-c:v", "libx264", "-crf", "19", "-preset", "veryfast", "-pix_fmt", "yuv420p", part], stdin=subprocess.PIPE)
        bounds = [(CUES[0][i][0], ch[i][0]) for i in range(len(ch))]
        cache_art, cache_sig = None, None
        for f in range(n):
            ts = f / FPS; t = ts / dur
            if cache_art is None or LIVE_prev or True:
                SIG.clear(); LIVE[0] = False
            art, sig, lv = render_art(sc, t) if (cache_art is None or need_redraw(sc, t, cache_sig)) else (cache_art, cache_sig, False)
            cache_art, cache_sig = art, sig
            im = zoom1x(art, 1 + 0.03 * smooth(t))
            cur = bounds[0][1] if bounds else ""
            for b, dsp in bounds:
                if ts >= b - 0.05: cur = dsp
            overlay(im, sc, t, cur, kind)
            arr = np.asarray(im)
            if f < XF:
                base = prev_last if prev_last is not None else np.full_like(arr, BG, dtype=np.float32)
                w = smooth((f + 1) / XF); arr = (arr * w + base * (1 - w)).astype(np.uint8)
            if f == n - 1: prev_last = arr.astype(np.float32)
            p.stdin.write(arr.tobytes())
        p.stdin.close(); assert p.wait() == 0; os.replace(part, path); parts.append(path); print("done", sc["id"], flush=True)
    lst = os.path.join(tmp, "list.txt"); open(lst, "w").write("".join(f"file '{os.path.abspath(x)}'\n" for x in parts))
    silent = os.path.join(tmp, "video.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", silent], check=True)
    v = np.concatenate(voice).astype(np.float64); sr = 48000; mixv = v * 0.95 + ambient(len(v) / sr, sr)[: len(v)]
    def add(x, s):
        k = int(s * sr); e = min(len(mixv), k + len(x))
        if k < len(mixv): mixv[k:e] += x[: e - k]
    pos = 0.0; prev_sec = None
    for sc, dur, ch in timeline:
        if prev_sec is not None and sc["section"] != prev_sec: add(chime(sr), pos)
        prev_sec = sc["section"]; set_scene(dur, ch)
        nm = sc["visual"].get("params", {}).get("name") if sc["visual"].get("template") == "scene" else None
        for tr, kd in (SFX_HOOKS.get(nm, lambda: [])() if nm else []): add(SOUNDS[kd](sr), pos + tr)
        pos += dur
    wav = os.path.join(tmp, "mix.wav"); write_wav(wav, mixv * 0.9, sr)
    final = os.path.join(out, data["id"] + ".mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", silent, "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-af", "loudnorm=I=-15:TP=-1.5:LRA=11", "-ar", "48000", "-c:a", "aac", "-b:a", "192k", "-shortest", final + ".part.mp4"], check=True)
    os.replace(final + ".part.mp4", final); print("OUT", final, flush=True)

LIVE_prev = False
def need_redraw(sc, t, prev_sig):
    """Redraw unless the picture is static: probe the animation signature cheaply by drawing on a dummy canvas."""
    SIG.clear(); LIVE[0] = False
    draw_visual(_Probe(), t, sc["visual"])
    return LIVE[0] or tuple(SIG) != prev_sig

class _Probe:
    """Same API as Canvas, draws nothing (used to read the animation state)."""
    def __getattr__(self, name):
        if name in ("person",): return lambda cx, by, h, *a, **k: (cx, by - h * 0.62 - 1.3 * h * 0.13)
        if name in ("P",): return lambda x, y: (0, 0)
        if name == "k": return lambda v: v
        if name == "d": return _NullDraw()
        return lambda *a, **k: None
class _NullDraw:
    def __getattr__(self, name): return lambda *a, **k: None

if __name__ == "__main__":
    main()
