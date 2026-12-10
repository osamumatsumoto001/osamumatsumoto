# 松本治 / Osamu Matsumoto

日本語と英語の論考を載せる静的サイト。公開されるのは `docs/` フォルダ（GitHub Pages）。

- 記事: `content/<slug>/` に `ja.md`・`en.md`・`meta.json`・`figures.json`（記事中の図）
- 設定: `config.json`（サイト名、URL、連絡先、Disqus、GoatCounter、YouTube）
- 生成: `python3 build.py`（図も描き直す）／ `python3 build.py --no-figs`
- 図は `draw_engine.py`（動画と同じ描画エンジン）で描く
