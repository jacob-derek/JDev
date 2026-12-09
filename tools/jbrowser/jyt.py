"""YouTube no JBrowser sem motor de video: busca com yt-dlp, toca no mpv.

Uso na barra de endereco:
    yt slipknot wait and bleed     -> busca
    yt:slipknot                    -> busca
    link do youtube.com/watch      -> pagina com botao pra tocar no mpv
"""
import html
import json
import shutil
import subprocess
from urllib.parse import parse_qs, quote, unquote, urlsplit

# estilo inline: o parser do JBrowser descarta <style> da pagina
BODY = 'style="background-color:#282828;color:#ebdbb2;font-family:sans-serif;margin:0"'
HEADER = 'style="background-color:#1d2021;padding:22px 32px"'
MAIN = 'style="padding:20px 32px"'
CARD = 'style="background-color:#3c3836;padding:16px 18px;margin-bottom:14px"'
TITLE = 'style="color:#fb4934;margin:0"'
LINK = 'style="color:#fabd2f;font-size:19px"'
META = 'style="color:#a89984"'
PLAY = 'style="color:#b8bb26"'
STYLE = ""


def _ytdlp():
    return shutil.which("yt-dlp")


def _fmt_dur(seconds):
    if not seconds:
        return ""
    seconds = int(seconds)
    h, m, s = seconds // 3600, (seconds % 3600) // 60, seconds % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _fmt_views(n):
    if not n:
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} mi de views"
    if n >= 1_000:
        return f"{n / 1_000:.0f} mil views"
    return f"{n} views"


def search(query, limit=12):
    """Retorna (url_virtual, html) com os resultados da busca."""
    exe = _ytdlp()
    if not exe:
        return "yt:" + quote(query), f"<body {BODY}><main {MAIN}><h1 {TITLE}>Falta o yt-dlp</h1><p>Instala com: pip install -U yt-dlp</p></main></body>"
    proc = subprocess.run(
        [exe, "--flat-playlist", "--dump-json", f"ytsearch{limit}:{query}"],
        capture_output=True, text=True, timeout=60)
    cards = []
    for line in proc.stdout.splitlines():
        try:
            v = json.loads(line)
        except ValueError:
            continue
        vid = v.get("id", "")
        if not vid:
            continue
        meta = " - ".join(x for x in (v.get("channel") or v.get("uploader") or "",
                                      _fmt_dur(v.get("duration")),
                                      _fmt_views(v.get("view_count"))) if x)
        cards.append(
            f'<div {CARD}><a {LINK} href="ytplay:{vid}">{html.escape(v.get("title") or vid)}</a>'
            f'<p {META}>{html.escape(meta)}</p>'
            f'<p {PLAY}>clica no titulo pra tocar no mpv</p></div>')
    if not cards:
        err = html.escape((proc.stderr or "sem resultados").strip()[-400:])
        cards = [f'<div {CARD}><p>Nada encontrado.</p><pre>{err}</pre></div>']
    page = (f"<body {BODY}><header {HEADER}><h1 {TITLE}>YouTube</h1>"
            f"<p>busca: {html.escape(query)}</p></header>"
            f"<main {MAIN}>{''.join(cards)}</main></body>")
    return "yt:" + quote(query), page


def watch_page(url):
    """Pagina pra um link do YouTube: botao pra tocar no mpv."""
    vid = video_id(url)
    if not vid:
        return None
    page = (f"<body {BODY}><header {HEADER}><h1 {TITLE}>YouTube</h1></header><main {MAIN}>"
            f'<div {CARD}><a {LINK} href="ytplay:{vid}">Tocar no mpv</a>'
            f'<p {META}>video {html.escape(vid)}</p>'
            "<p>O JBrowser cuida da interface, o mpv cuida do video.</p></div></main></body>")
    return url, page


def video_id(url):
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
    if host == "youtu.be":
        return parts.path.strip("/").split("/")[0] or None
    if host in ("youtube.com", "music.youtube.com"):
        if parts.path == "/watch":
            return parse_qs(parts.query).get("v", [None])[0]
        for prefix in ("/shorts/", "/embed/", "/live/"):
            if parts.path.startswith(prefix):
                return parts.path[len(prefix):].split("/")[0] or None
    return None


def play(vid):
    """Abre o video no mpv (ele usa o yt-dlp por baixo). Retorna erro ou None."""
    if not shutil.which("mpv"):
        return "mpv nao encontrado. Instala o mpv pra tocar video."
    if not _ytdlp():
        return "yt-dlp nao encontrado. Instala com: pip install -U yt-dlp"
    url = f"https://www.youtube.com/watch?v={vid}"
    subprocess.Popen(
        ["mpv", "--ytdl-format=bestvideo[height<=720]+bestaudio/best[height<=720]/best", url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return None


def handle(url):
    """Se a url e do YouTube/yt:, retorna (url, html). Senao None."""
    if url.startswith("yt:"):
        return search(unquote(url[3:]))
    if url.startswith(("http://", "https://")) and video_id(url):
        return watch_page(url)
    return None
