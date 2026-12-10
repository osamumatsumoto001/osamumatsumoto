"""Render article figures (PNG) from content/<slug>/figures.json with the video drawing engine."""
import json, os, sys
sys.argv = ["x"]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import draw_engine as R
from PIL import Image

class FigLayout:
    W, H = 1500, 1000
    def __init__(self):
        self.art = (30, 40, 1470, 960); x0, y0, x1, y1 = self.art
        self.s = min((x1 - x0) / 1000, (y1 - y0) / 700)
        self.ox = x0 + ((x1 - x0) - 1000 * self.s) / 2; self.oy = y0 + ((y1 - y0) - 700 * self.s) / 2

_FLAT = {}
def _flat(w, h):
    if (w, h) not in _FLAT: _FLAT[(w, h)] = Image.new("RGB", (w, h), R.BG)
    return _FLAT[(w, h)]
R.paper = _flat

def crop(im, pad=70):
    """Trim the empty paper around the drawing, keeping a calm margin and a 3:2 to 2:1 shape."""
    import numpy as np
    a = np.asarray(im.convert("RGB")).astype(int); diff = np.abs(a - np.array(R.BG)).sum(2) > 24
    ys, xs = np.where(diff)
    if len(xs) == 0: return im
    x0, x1, y0, y1 = xs.min() - pad, xs.max() + pad, ys.min() - pad, ys.max() + pad
    w, h = x1 - x0, y1 - y0
    if w / h > 2.0:   # too flat: add height
        extra = (w / 2.0 - h) / 2; y0 -= extra; y1 += extra
    elif w / h < 1.5:  # too tall: add width
        extra = (h * 1.5 - w) / 2; x0 -= extra; x1 += extra
    W, H = im.size
    box = (int(max(0, x0)), int(max(0, y0)), int(min(W, x1)), int(min(H, y1)))
    return im.crop(box)

def render(slug, outdir):
    R.STATIC[0] = True; R.L = FigLayout(); R.DUR[0] = 12.0; R.CUES[0] = [(0.3, 3.0), (3.6, 3.0), (7.0, 2.0)]
    figs = json.load(open(f"content/{slug}/figures.json"))
    os.makedirs(outdir, exist_ok=True); made = []
    for i, f in enumerate(figs):
        for lang in ("ja", "en"):
            vis = {"template": f["template"], "params": f[lang]["params"]}
            c = R.Canvas(); R.draw_visual(c, 0.985, vis)
            im = crop(c.im.reduce(R.SS)).convert("P", palette=Image.ADAPTIVE, colors=96)
            path = os.path.join(outdir, f"fig{i+1:02d}-{lang}.png"); im.save(path, optimize=True); made.append(path)
    return made

def masthead(path):
    R.STATIC[0] = True; R.L = FigLayout(); R.DUR[0] = 12.0
    c = R.Canvas(); R.draw_visual(c, 0.985, {"template": "scene", "params": {"name": "n_chess"}})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    crop(c.im.reduce(R.SS), 60).convert("P", palette=Image.ADAPTIVE, colors=96).save(path, optimize=True)

if __name__ == "__main__":
    slug = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] != "x" else "interpretive-cost"
    print(len(render(slug, f"build_figs/{slug}")))
