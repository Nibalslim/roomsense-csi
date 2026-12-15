"""Bundle the Vite build and the recorded Python run as a portable HTML file."""
from base64 import b64encode
from pathlib import Path

root = Path(__file__).resolve().parent
dist = root / "dashboard/dist"
script, = (dist / "assets").glob("*.js")
style, = (dist / "assets").glob("*.css")
icon = b64encode((dist / "favicon.svg").read_bytes()).decode()
js = script.read_text(encoding="utf8")
css = style.read_text(encoding="utf8")
run = (dist / "replay-run.json").read_text(encoding="utf8")
if "</script" in (js + run).lower() or "</style" in css.lower():
    raise ValueError("Unexpected closing tag in bundled assets")
html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RoomSense CSI · Rooms &amp; devices</title>
<link rel="icon" href="data:image/svg+xml;base64,{icon}">
<style>{css}</style></head>
<body><div id="root"></div>
<script id="recorded-run" type="application/json">{run}</script>
<script type="module">{js}</script></body></html>"""
(root / 'RoomSense-CSI.html').write_text(html, encoding='utf8')
print("Created RoomSense-CSI.html")
