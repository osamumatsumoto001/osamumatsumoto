"""Build the static bilingual site into public/.
Usage: python3 build.py            (renders figures too)
       python3 build.py --no-figs  (reuse existing figures)
Layout:  /index.html (language chooser) · /ja/ · /en/ · /{lang}/posts/<slug>/ · /assets/
All links are relative, so the site works at a domain root, under a sub-path, or in a preview.
"""
import json, os, re, shutil, sys, html, datetime
import markdown

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "docs")   # GitHub Pages serves this folder
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
LANGS = ("ja", "en")
T = {  # interface text
    "ja": {"posts": "記事", "latest": "記事一覧", "other": "English", "other_lang": "en", "toc": "目次", "comments": "コメント",
           "comments_pending": "コメント欄はまもなく公開します。", "contact": "連絡先", "youtube": "YouTube", "read": "この記事を英語で読む",
           "min": "分で読めます", "back": "記事一覧へ戻る", "lead": "言葉のやり取りの裏で働いている、見えない仕組みを考えるブログ。", "feed": "RSS"},
    "en": {"posts": "Writing", "latest": "All writing", "other": "日本語", "other_lang": "ja", "toc": "Contents", "comments": "Comments",
           "comments_pending": "Comments will open soon.", "contact": "Contact", "youtube": "YouTube", "read": "この記事を日本語で読む",
           "min": "min read", "back": "Back to all writing", "lead": "Essays on the invisible mechanisms at work behind the words we exchange.", "feed": "RSS"},
}
e = lambda s: html.escape(str(s), quote=True)

def rel(depth): return "../" * depth

def head(lang, title, desc, depth, canon_path, alt_path=None):
    base = CFG.get("base_url", "").rstrip("/")
    alt = ""
    if base:
        alt = f'<link rel="canonical" href="{e(base + canon_path)}">'
        if alt_path:
            alt += f'<link rel="alternate" hreflang="{lang}" href="{e(base + canon_path)}"><link rel="alternate" hreflang="{T[lang]["other_lang"]}" href="{e(base + alt_path)}">'
    gc = CFG.get("goatcounter_code", "").strip()
    analytics = f'<script data-goatcounter="https://{e(gc)}.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>' if gc else ""
    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="claude:search" content="{e('A bilingual personal essay blog by ' + CFG['author']['en'] + ' with articles in Japanese and English on how interpretation, power and conversation work. Calm paper-coloured pages with ink-blue line illustrations, a contents list and comments. Similar to an academic-leaning essay site or long-form blog.')}">
<meta name="description" content="{e(desc)}">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(desc)}"><meta property="og:type" content="website">
{alt}
<link rel="alternate" type="application/atom+xml" title="{e(CFG['site_name'][lang])}" href="{rel(depth)}{lang}/feed.xml">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@400;500&family=Noto+Serif+JP:wght@400;700&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,700;1,8..60,400&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{rel(depth)}assets/style.css">
{analytics}
</head>"""

def header(lang, depth, other_href, current="posts"):
    yt = CFG["youtube"].get(lang, "")
    ytl = f'<a href="{e(yt)}">{T[lang]["youtube"]}</a>' if yt else ""
    return f"""<body class="{lang}">
<header class="top">
  <a class="brand" href="{rel(depth)}{lang}/">{e(CFG['site_name'][lang])}</a>
  <nav class="nav" aria-label="{T[lang]['posts']}">
    <a href="{rel(depth)}{lang}/" {'aria-current="page"' if current=='index' else ''}>{T[lang]['posts']}</a>
    {ytl}
    <a class="lang" href="{other_href}" hreflang="{T[lang]['other_lang']}" lang="{T[lang]['other_lang']}">{T[lang]['other']}</a>
  </nav>
</header>"""

def footer(lang, depth):
    mail = CFG.get("email", "").strip()
    contact = ""
    if "@" in mail:   # assembled by script so the address is not sitting in the page for spam harvesters
        u, d = mail.split("@", 1)
        contact = f'<span>{T[lang]["contact"]}: <a class="mail" href="#" data-u="{e(u[::-1])}" data-d="{e(d[::-1])}">…</a></span>'
    return f"""<footer class="foot">
  <span>© {datetime.date.today().year} {e(CFG['author'][lang])}</span>
  {contact}
  <a href="{rel(depth)}{lang}/feed.xml">{T[lang]['feed']}</a>
</footer>
<script>
{{for(const a of document.querySelectorAll('a.mail')){{const m=a.dataset.u.split('').reverse().join('')+'@'+a.dataset.d.split('').reverse().join('');a.textContent=m;a.href='mailto:'+m}}}}
</script>
</body>
</html>"""

# ---------- markdown with figures ----------
def blocks_of(md): return [b.strip() for b in re.split(r"\n\s*\n", md.strip()) if b.strip()]

FIG_DIR = [None]
def fig_size(i, lang):
    from PIL import Image
    try: return Image.open(os.path.join(FIG_DIR[0], f"fig{i+1:02d}-{lang}.png")).size
    except Exception: return (1500, 1000)

def render_body(md, figs, lang):
    blocks = blocks_of(md); sections = []  # [(heading, [paras])]
    pre = []
    for b in blocks:
        if b.startswith("## "): sections.append([b[3:].strip(), []])
        elif sections: sections[-1][1].append(b)
        else: pre.append(b)
    def fig_html(i, f):
        cap = f[lang]["caption"]
        w, h = fig_size(i, lang)
        return f'<figure><img src="fig{i+1:02d}-{lang}.png" width="{w}" height="{h}" loading="lazy" alt="{e(cap)}"><figcaption>{e(cap)}</figcaption></figure>'
    def para(b):
        h = markdown.markdown(b)
        if re.fullmatch(r"[「“\"].*[」”\"]", b.strip()): h = h.replace("<p>", '<p class="q">', 1)
        return h
    out = [para(b) for b in pre]; toc = []
    for si, (hd, paras) in enumerate(sections):
        sid = f"s{si+1}"; toc.append((sid, hd))
        out.append(f'<h2 id="{sid}">{e(hd)}</h2>')
        n = len(paras); place = {}
        for i, f in enumerate(figs):
            if f["section"] != si: continue
            k = f["after"]; k = n if k == -1 else (n - 1 if k == -2 else k)
            place.setdefault(max(0, min(n, k)), []).append(fig_html(i, f))
        for pi, b in enumerate(paras, 1):
            out.append(para(b))
            for fh in place.get(pi, []): out.append(fh)
        for fh in place.get(0, []): out.insert(len(out) - n, fh)
    return "\n".join(out), toc

def reading_minutes(md, lang):
    text = re.sub(r"[#*`>\[\]()]", "", md)
    return max(1, round(len(text) / 500)) if lang == "ja" else max(1, round(len(text.split()) / 230))

# ---------- pages ----------
def load_posts():
    posts = []
    for slug in sorted(os.listdir(os.path.join(ROOT, "content"))):
        d = os.path.join(ROOT, "content", slug)
        if not os.path.isfile(os.path.join(d, "meta.json")): continue
        meta = json.load(open(os.path.join(d, "meta.json"), encoding="utf-8"))
        figs = json.load(open(os.path.join(d, "figures.json"), encoding="utf-8")) if os.path.exists(os.path.join(d, "figures.json")) else []
        md = {l: open(os.path.join(d, f"{l}.md"), encoding="utf-8").read() for l in LANGS if os.path.exists(os.path.join(d, f"{l}.md"))}
        posts.append({"slug": slug, "meta": meta, "figs": figs, "md": md})
    posts.sort(key=lambda p: p["meta"]["date"], reverse=True)
    return posts

def fmt_date(d, lang):
    y, m, dd = map(int, d.split("-"))
    return f"{y}年{m}月{dd}日" if lang == "ja" else datetime.date(y, m, dd).strftime("%-d %B %Y")

def write(path, s):
    if path.endswith(".html"):   # explicit index.html on relative folder links, so links work on any static host
        s = re.sub(r'href="((?!https?:|mailto:|#|/)[^"]*/)"', r'href="\1index.html"', s)
    os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "w", encoding="utf-8").write(s)

def build_article(p, lang):
    slug = p["slug"]; m = p["meta"]; depth = 3
    other = T[lang]["other_lang"]; has_other = other in p["md"]
    FIG_DIR[0] = os.path.join(ROOT, "build_figs", slug)
    body, toc = render_body(p["md"][lang], p["figs"], lang)
    mins = reading_minutes(p["md"][lang], lang)
    rt = f"約{mins}分で読めます" if lang == "ja" else f"{mins} min read"
    other_href = f"../../../{other}/posts/{slug}/" if has_other else f"../../../{other}/"
    toc_html = "".join(f'<li><a href="#{sid}">{e(h)}</a></li>' for sid, h in toc)
    dq = CFG.get("disqus_shortname", "").strip()
    if dq:
        comments = f"""<div id="disqus_thread"></div>
<script>
var disqus_config=function(){{this.page.url=location.origin+location.pathname;this.page.identifier='{e(slug)}-{lang}';this.language='{lang}'}};
(function(){{var d=document,s=d.createElement('script');s.src='https://{e(dq)}.disqus.com/embed.js';s.setAttribute('data-timestamp',+new Date());(d.head||d.body).appendChild(s)}})();
</script>"""
    else:
        comments = f'<p class="pending">{T[lang]["comments_pending"]}</p>'
    page = head(lang, f"{m['title'][lang]} | {CFG['site_name'][lang]}", m["description"][lang], depth,
                f"/{lang}/posts/{slug}/", f"/{other}/posts/{slug}/" if has_other else None)
    page += header(lang, depth, other_href)
    page += f"""
<main class="article">
  <header>
    <h1>{e(m['title'][lang])}</h1>
    <div class="meta"><span>{e(CFG['author'][lang])}</span><time datetime="{m['date']}">{fmt_date(m['date'], lang)}</time><span>{rt}</span>{f'<a href="{other_href}" hreflang="{other}" lang="{other}">{T[lang]["read"]}</a>' if has_other else ''}</div>
    <details class="toc"><summary>{T[lang]['toc']}</summary><ol>{toc_html}</ol></details>
  </header>
  <div class="body">
{body}
  </div>
  <nav class="endnav"><a href="../../">← {T[lang]['back']}</a>{f'<a href="{other_href}" hreflang="{other}" lang="{other}">{T[lang]["read"]}</a>' if has_other else ''}</nav>
  <section class="comments" aria-labelledby="c-h"><h2 id="c-h">{T[lang]['comments']}</h2>{comments}</section>
</main>"""
    page += footer(lang, depth)
    write(os.path.join(OUT, lang, "posts", slug, "index.html"), page)
    for i in range(len(p["figs"])):
        src = os.path.join(ROOT, "build_figs", slug, f"fig{i+1:02d}-{lang}.png")
        if os.path.exists(src): shutil.copy(src, os.path.join(OUT, lang, "posts", slug))

def build_index(posts, lang):
    depth = 1; other = T[lang]["other_lang"]
    items = "".join(f"""<a class="post" href="posts/{p['slug']}/"><time datetime="{p['meta']['date']}">{fmt_date(p['meta']['date'], lang)}</time><h3>{e(p['meta']['title'][lang])}</h3><p>{e(p['meta']['description'][lang])}</p></a>"""
                    for p in posts if lang in p["md"])
    page = head(lang, CFG["site_name"][lang], T[lang]["lead"], depth, f"/{lang}/", f"/{other}/")
    page += header(lang, depth, f"../{other}/", "index")
    from PIL import Image
    MW, MH = Image.open(os.path.join(ROOT, "assets", "masthead.png")).size
    page += f"""
<main>
  <section class="hero">
    <div><h1>{e(CFG['site_name'][lang])}</h1><p>{e(T[lang]['lead'])}</p></div>
    <img src="../assets/masthead.png" width="{MW}" height="{MH}" alt="">
  </section>
  <section class="list" aria-labelledby="l-h"><h2 id="l-h">{T[lang]['latest']}</h2>{items}</section>
</main>"""
    page += footer(lang, depth)
    write(os.path.join(OUT, lang, "index.html"), page)

def build_feed(posts, lang):
    base = CFG.get("base_url", "").rstrip("/") or "."
    entries = "".join(f"""<entry><title>{e(p['meta']['title'][lang])}</title><link href="{e(base)}/{lang}/posts/{p['slug']}/"/><id>{e(base)}/{lang}/posts/{p['slug']}/</id><updated>{p['meta']['date']}T00:00:00Z</updated><summary>{e(p['meta']['description'][lang])}</summary></entry>"""
                      for p in posts if lang in p["md"])
    upd = posts[0]["meta"]["date"] if posts else "2026-01-01"
    write(os.path.join(OUT, lang, "feed.xml"), f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>{e(CFG['site_name'][lang])}</title><link href="{e(base)}/{lang}/"/><id>{e(base)}/{lang}/</id><updated>{upd}T00:00:00Z</updated><author><name>{e(CFG['author'][lang])}</name></author>{entries}</feed>""")

def build_root(posts):
    from PIL import Image
    MW, MH = Image.open(os.path.join(ROOT, "assets", "masthead.png")).size
    page = head("ja", CFG["site_name"]["ja"] + " / " + CFG["site_name"]["en"], T["ja"]["lead"] + " " + T["en"]["lead"], 0, "/")
    page += f"""<body class="ja">
<main class="choose"><div class="box">
  <img src="assets/masthead.png" width="{MW}" height="{MH}" alt="">
  <h1>{e(CFG['site_name']['ja'])} <span lang="en">/ {e(CFG['site_name']['en'])}</span></h1>
  <div class="langs"><a href="ja/" hreflang="ja">日本語で読む</a><a href="en/" hreflang="en" lang="en">Read in English</a></div>
</div></main>
</body></html>"""
    write(os.path.join(OUT, "index.html"), page)
    from urllib.parse import urlparse
    bp = urlparse(CFG.get("base_url", "")).path.rstrip("/")   # e.g. /osamumatsumoto on a project site
    write(os.path.join(OUT, "404.html"), page.replace("<h1>", "<h1>404 · ", 1).replace('href="ja/"', f'href="{bp}/ja/"').replace('href="en/"', f'href="{bp}/en/"').replace('src="assets/', f'src="{bp}/assets/').replace('href="assets/', f'href="{bp}/assets/'))
    base = CFG.get("base_url", "").rstrip("/")
    urls = ["/", "/ja/", "/en/"] + [f"/{l}/posts/{p['slug']}/" for p in posts for l in LANGS if l in p["md"]]
    if base:
        write(os.path.join(OUT, "sitemap.xml"), '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(f"<url><loc>{e(base + u)}</loc></url>" for u in urls) + "</urlset>")
        write(os.path.join(OUT, "robots.txt"), f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n")
    else:
        write(os.path.join(OUT, "robots.txt"), "User-agent: *\nAllow: /\n")
    write(os.path.join(OUT, ".nojekyll"), "")

def main():
    if "--no-figs" not in sys.argv:
        sys.path.insert(0, ROOT); import render_figures
        os.chdir(ROOT)
        for slug in os.listdir("content"):
            if os.path.exists(f"content/{slug}/figures.json"): render_figures.render(slug, f"build_figs/{slug}")
        render_figures.masthead("assets/masthead.png")
    if os.path.exists(OUT): shutil.rmtree(OUT)
    os.makedirs(OUT)
    shutil.copytree(os.path.join(ROOT, "assets"), os.path.join(OUT, "assets"))
    posts = load_posts()
    for lang in LANGS:
        for p in posts:
            if lang in p["md"]: build_article(p, lang)
        build_index(posts, lang); build_feed(posts, lang)
    build_root(posts)
    print("built", len(posts), "posts →", OUT)

if __name__ == "__main__":
    main()
