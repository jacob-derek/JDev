#!/usr/bin/env python3
"""JPlayer - player de musica 100% terminal, local + YouTube, com capa.

Uso:
  JPlayer.py [pasta]                 musicas locais (padrao: pasta atual)
  JPlayer.py yt slipknot eeyore      busca no YouTube e toca via mpv
  JPlayer.py --yt "slipknot eeyore"  idem
  JPlayer.py --256 ...               capa em 256 cores

Teclas:
  /       buscar no YouTube          l       voltar pra fila local
  espaco  pausa / continua           n / p   proxima / anterior
  <- / -> volta / avanca 5s          cima/baixo navegar, enter toca
  + / -   volume                     s       aleatorio
  r       repetir faixa              q       sair

Dependencias (Void): python3-Pillow, mpv, yt-dlp
  sudo xbps-install -S python3-Pillow mpv yt-dlp
Streaming apenas: nada e baixado nem guardado.
"""
import io, json, os, random, re, select, shutil, signal, socket
import subprocess, sys, tempfile, termios, threading, time, tty
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    Image = None

AUDIO_EXT = {".mp3", ".flac", ".ogg", ".opus", ".wav", ".m4a", ".aac", ".wma"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
COVER_NAMES = ("cover", "folder", "front", "album", "artwork")
MAX_IMAGE = 30 * 1024 * 1024
ESC = "\x1b"; RESET = ESC + "[0m"; BOLD = ESC + "[1m"; REV = ESC + "[7m"
def c256(n): return f"{ESC}[38;5;{n}m"
GREEN, DIM, LINE, TEXT, RED = c256(71), c256(242), c256(238), c256(252), c256(167)
WINE = "\x1b[38;2;114;47;55m"
UP, DOWN = ("\x1b[A", "\x1bOA", "k"), ("\x1b[B", "\x1bOB", "j")
RIGHT, LEFT = ("\x1b[C", "\x1bOC"), ("\x1b[D", "\x1bOD")
PGUP, PGDN = ("\x1b[5~",), ("\x1b[6~",)
HOME, END = ("\x1b[H", "\x1b[1~", "\x1bOH"), ("\x1b[F", "\x1b[4~", "\x1bOF")
KEY_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z~]|\x1bO[A-Za-z]|\x1b|.", re.S)

def natural(t): return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", str(t))]
def fmt(s):
    s = max(0, int(s or 0)); return f"{s // 60}:{s % 60:02d}"
def clip(t, w): return t if len(t) <= w else (t[:max(0, w - 1)] + "…" if w > 0 else "")

@dataclass
class Track:
    title: str
    artist: str = ""
    duration: float = 0.0
    path: object = None          # Path local
    url: str = ""                # pagina do YouTube
    thumb: str = ""
    label: str = ""
    @property
    def is_yt(self): return bool(self.url)

def scan(folder):
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in files:
            p = Path(root) / name
            if not name.startswith(".") and p.suffix.lower() in AUDIO_EXT:
                out.append(Track(p.stem, path=p,
                                 label=p.stem if p.parent == folder else f"{p.parent.name} · {p.stem}"))
    out.sort(key=lambda t: natural(t.path.relative_to(folder)))
    return out

def yt_search(query, limit=12):
    """Busca com yt-dlp (so metadados, nada baixa)."""
    if not shutil.which("yt-dlp"):
        raise RuntimeError("yt-dlp nao encontrado: sudo xbps-install -S yt-dlp")
    cmd = ["yt-dlp", "--flat-playlist", "--no-warnings", "-J",
           f"ytsearch{limit}:{query}"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "yt-dlp falhou").strip().splitlines()[-1][:120])
    data = json.loads(r.stdout)
    tracks = []
    for e in data.get("entries") or []:
        if not e or not e.get("id"):
            continue
        dur = float(e.get("duration") or 0)
        title = e.get("title") or e["id"]
        chan = e.get("channel") or e.get("uploader") or ""
        tracks.append(Track(title, chan, dur,
                            url=f"https://www.youtube.com/watch?v={e['id']}",
                            thumb=f"https://i.ytimg.com/vi/{e['id']}/maxresdefault.jpg",
                            label=f"{title}  [{fmt(dur)}]" if dur else title))
    if not tracks:
        raise RuntimeError("nenhum resultado no YouTube")
    return tracks

def fetch_thumb(url):
    # maxresdefault nem sempre existe; cai pra hqdefault
    for u in (url, url.replace("maxresdefault", "hqdefault")):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "JPlayer/2"})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = r.read(MAX_IMAGE)
            if data and len(data) > 2000:  # placeholder cinza do YouTube e minusculo
                return data
        except Exception:
            continue
    return None

# ------------------------------------------------- capa: leitura dos arquivos
def syncsafe(b):
    return ((b[0] & 0x7F) << 21) | ((b[1] & 0x7F) << 14) | ((b[2] & 0x7F) << 7) | (b[3] & 0x7F)


def parse_apic(body, v22):
    if not body:
        return None
    enc = body[0]
    if v22:
        pos = 4
    else:
        end = body.find(b"\x00", 1)
        if end < 0:
            return None
        pos = end + 1
    pos += 1  # tipo da imagem
    if enc in (1, 2):  # descricao em UTF-16
        while pos + 1 < len(body) and body[pos:pos + 2] != b"\x00\x00":
            pos += 2
        pos += 2
    else:
        end = body.find(b"\x00", pos)
        pos = end + 1 if end >= 0 else len(body)
    return body[pos:] or None


def id3_cover(f):
    head = f.read(10)
    if len(head) < 10 or head[:3] != b"ID3":
        return None
    ver, flags = head[3], head[5]
    data = f.read(syncsafe(head[6:10]))
    if ver < 4 and flags & 0x80:
        data = data.replace(b"\xff\x00", b"\xff")
    pos = 0
    if flags & 0x40 and len(data) >= 4:  # cabecalho estendido
        pos = syncsafe(data[:4]) if ver == 4 else int.from_bytes(data[:4], "big") + 4
    hdr = 6 if ver == 2 else 10
    while pos + hdr <= len(data):
        if ver == 2:
            fid = data[pos:pos + 3]
            size = int.from_bytes(data[pos + 3:pos + 6], "big")
            fflags = b"\x00\x00"
        else:
            fid = data[pos:pos + 4]
            raw = data[pos + 4:pos + 8]
            size = syncsafe(raw) if ver == 4 else int.from_bytes(raw, "big")
            fflags = data[pos + 8:pos + 10]
        if not fid.strip(b"\x00"):
            break
        body = data[pos + hdr:pos + hdr + size]
        if fid in (b"APIC", b"PIC"):
            if ver == 4:
                if fflags[1] & 0x01:
                    body = body[4:]
                if fflags[1] & 0x02:
                    body = body.replace(b"\xff\x00", b"\xff")
            img = parse_apic(body, ver == 2)
            if img:
                return img
        pos += hdr + size
    return None


def flac_cover(f):
    if f.read(4) != b"fLaC":
        return None
    while True:
        h = f.read(4)
        if len(h) < 4:
            return None
        last, typ = h[0] & 0x80, h[0] & 0x7F
        length = int.from_bytes(h[1:4], "big")
        if typ == 6:
            b = f.read(length)
            i = 4
            i += 4 + int.from_bytes(b[i:i + 4], "big")      # mime
            i += 4 + int.from_bytes(b[i:i + 4], "big")      # descricao
            i += 16                                          # largura/altura/prof./cores
            n = int.from_bytes(b[i:i + 4], "big")
            return b[i + 4:i + 4 + n] or None
        f.seek(length, 1)
        if last:
            return None


def mp4_cover(f):
    f.seek(0, 2)
    end = f.tell()

    def find(start, stop, name):
        pos = start
        while pos + 8 <= stop:
            f.seek(pos)
            h = f.read(8)
            size = int.from_bytes(h[:4], "big")
            hdr = 8
            if size == 1:
                size = int.from_bytes(f.read(8), "big")
                hdr = 16
            elif size == 0:
                size = stop - pos
            if size < hdr:
                return None
            if h[4:8] == name:
                return pos + hdr, pos + size
            pos += size
        return None

    loc = (0, end)
    for name in (b"moov", b"udta", b"meta"):
        loc = find(loc[0], loc[1], name)
        if not loc:
            return None
    loc = (loc[0] + 4, loc[1])  # 'meta' tem 4 bytes de versao/flags
    for name in (b"ilst", b"covr", b"data"):
        loc = find(loc[0], loc[1], name)
        if not loc:
            return None
    f.seek(loc[0] + 8)
    return f.read(loc[1] - loc[0] - 8) or None


def embedded_cover(path):
    try:
        with open(path, "rb") as f:
            magic = f.read(12)
            f.seek(0)
            if magic[:3] == b"ID3":
                data = id3_cover(f)
            elif magic[:4] == b"fLaC":
                data = flac_cover(f)
            elif magic[4:8] == b"ftyp":
                data = mp4_cover(f)
            else:
                data = None
        if data and len(data) <= MAX_IMAGE:
            return data
    except Exception:
        pass
    return None


def folder_cover(path):
    try:
        files = [f for f in path.parent.iterdir()
                 if f.is_file() and f.suffix.lower() in IMAGE_EXT and not f.name.startswith(".")]
    except OSError:
        return None
    if not files:
        return None
    named = {f.stem.lower(): f for f in files}
    pick = next((named[n] for n in COVER_NAMES if n in named), None)
    if pick is None:  # ex.: AlbumArt_{GUID}_Large.jpg do Windows Media Player
        pick = max(files, key=lambda f: f.stat().st_size)
    try:
        if pick.stat().st_size <= MAX_IMAGE:
            return pick.read_bytes()
    except OSError:
        pass
    return None


def find_cover(path):
    return embedded_cover(path) or folder_cover(path)


# ------------------------------------------------ capa: desenho no terminal
def to256(p):
    r, g, b = p
    return 16 + 36 * round(r / 255 * 5) + 6 * round(g / 255 * 5) + round(b / 255 * 5)


QUAD = {0: " ", 1: "▘", 2: "▝", 3: "▀", 4: "▖", 5: "▌", 6: "▞", 7: "▛",
        8: "▗", 9: "▚", 10: "▐", 11: "▜", 12: "▄", 13: "▙", 14: "▟", 15: "█"}
# bits: 1=cima-esq 2=cima-dir 4=baixo-esq 8=baixo-dir

def _avg(pxs):
    n = len(pxs)
    return tuple(sum(c[i] for c in pxs) // n for i in range(3))

def _err(pxs, cor):
    return sum((c[0]-cor[0])**2 + (c[1]-cor[1])**2 + (c[2]-cor[2])**2 for c in pxs)

def build_cover(data, cols, truecolor):
    """Quadrantes: cada celula vira 2x2 pixels (o dobro de definicao do
    meio-bloco), escolhendo as 2 cores que melhor representam os 4 pixels."""
    from PIL import ImageEnhance, ImageOps
    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
    img = Image.open(io.BytesIO(data)).convert("RGB")
    gray = img.convert("L").point(lambda v: 255 if v > 12 else 0)
    box = gray.getbbox()
    if box:
        img = img.crop(box)
    w, h = img.size
    lado = min(w, h)
    left, top = (w - lado) // 2, (h - lado) // 2
    img = img.crop((left, top, left + lado, top + lado))
    img = ImageOps.autocontrast(img, cutoff=1)
    img = ImageEnhance.Color(img).enhance(1.25)
    img = ImageEnhance.Contrast(img).enhance(1.08)
    img = ImageEnhance.Sharpness(img).enhance(1.4)
    # 2 pixels por celula nos dois eixos; linhas = cols/2
    img = img.resize((cols * 2, cols), resample)
    px = img.load()

    def code(fg, bg):
        if truecolor:
            return f"{ESC}[38;2;{fg[0]};{fg[1]};{fg[2]};48;2;{bg[0]};{bg[1]};{bg[2]}m"
        return f"{ESC}[38;5;{to256(fg)};48;5;{to256(bg)}m"

    lines = []
    for r in range(cols // 2):
        parts, last = [], None
        for c in range(cols):
            quad = [px[2*c, 2*r], px[2*c+1, 2*r], px[2*c, 2*r+1], px[2*c+1, 2*r+1]]
            melhor = None
            for mask in range(1, 15):
                fg_px = [quad[i] for i in range(4) if mask >> i & 1]
                bg_px = [quad[i] for i in range(4) if not mask >> i & 1]
                fg, bg = _avg(fg_px), _avg(bg_px)
                e = _err(fg_px, fg) + _err(bg_px, bg)
                if melhor is None or e < melhor[0]:
                    melhor = (e, mask, fg, bg)
            _, mask, fg, bg = melhor
            cod = code(fg, bg)
            if cod != last:
                parts.append(cod); last = cod
            parts.append(QUAD[mask])
        parts.append(RESET)
        lines.append("".join(parts))
    return lines


def sixel_cover(data, cols):
    """Codifica a capa como Sixel (pixel de verdade) do tamanho da area da capa.
    Tamanho da celula via JPLAYER_CELL=9x18 (padrao 9x18)."""
    from PIL import ImageEnhance, ImageOps
    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
    img = Image.open(io.BytesIO(data)).convert("RGB")
    gray = img.convert("L").point(lambda v: 255 if v > 12 else 0)
    box = gray.getbbox()
    if box:
        img = img.crop(box)
    w, h = img.size; lado = min(w, h)
    img = img.crop(((w-lado)//2, (h-lado)//2, (w-lado)//2+lado, (h-lado)//2+lado))
    img = ImageEnhance.Color(ImageOps.autocontrast(img, cutoff=1)).enhance(1.15)
    cw, ch = 9, 18
    try:
        a, b = os.environ.get("JPLAYER_CELL", "9x18").lower().split("x")
        cw, ch = max(4, int(a)), max(6, int(b))
    except Exception:
        pass
    W, H = cols * cw, (cols // 2) * ch
    img = img.resize((W, H), resample)
    q = img.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()[:255 * 3]
    px = q.load()
    out = [f"{ESC}Pq", f'"1;1;{W};{H}']
    usados = sorted(set(q.getdata()))
    for i in usados:
        r, g, b = pal[i*3:i*3+3]
        out.append(f"#{i};2;{r*100//255};{g*100//255};{b*100//255}")
    for band in range(0, H, 6):
        altura = min(6, H - band)
        for i in usados:
            chars = []
            for x in range(W):
                mask = 0
                for dy in range(altura):
                    if px[x, band + dy] == i:
                        mask |= 1 << dy
                chars.append(chr(63 + mask))
            linha = "".join(chars).rstrip("?")
            if not linha:
                continue
            # RLE simples
            rle, run, last = [], 1, linha[0]
            for c in linha[1:]:
                if c == last:
                    run += 1
                else:
                    rle.append(f"!{run}{last}" if run > 3 else last * run)
                    last, run = c, 1
            rle.append(f"!{run}{last}" if run > 3 else last * run)
            out.append(f"#{i}" + "".join(rle) + "$")
        out.append("-")
    out.append(f"{ESC}\\")
    return "".join(out)


def placeholder(cols, text):
    rows = cols // 2
    lines = []
    for r in range(rows):
        body = text.center(cols) if r == rows // 2 else " " * cols
        lines.append(f"{ESC}[48;5;235m{c256(242)}{body}{RESET}")
    return lines



# --------------------------------------------------------------- mpv backend
class MpvAudio:
    """Um mpv so, controlado por IPC. Toca arquivo local e stream do YouTube
    (via yt-dlp embutido no mpv), sem baixar nada."""
    def __init__(self, volume=80):
        if not shutil.which("mpv"):
            raise SystemExit("mpv nao encontrado. Instale: sudo xbps-install -S mpv yt-dlp")
        self.sock_path = os.path.join(tempfile.gettempdir(), f"jplayer-{os.getpid()}.sock")
        self.proc = subprocess.Popen(
            ["mpv", "--idle=yes", "--no-video", "--no-terminal", "--really-quiet",
             f"--input-ipc-server={self.sock_path}", f"--volume={volume}",
             "--ytdl-format=bestaudio/best"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.sock = None
        for _ in range(100):
            try:
                self.sock = socket.socket(socket.AF_UNIX)
                self.sock.connect(self.sock_path)
                break
            except OSError:
                time.sleep(0.05)
        if self.sock is None:
            raise SystemExit("mpv nao abriu o socket IPC")
        self.sock.settimeout(0.3)
        self.buf = b""
        self.paused = False
        self.duration = 0.0
        self.pos = 0.0
        self.ended = False
        self.volume = volume

    def _send(self, *cmd):
        try:
            self.sock.sendall((json.dumps({"command": list(cmd)}) + "\n").encode())
        except OSError:
            pass

    def _get(self, prop):
        self._send("get_property", prop)
        deadline = time.time() + 0.4
        while time.time() < deadline:
            try:
                chunk = self.sock.recv(65536)
            except OSError:
                return None
            if not chunk:
                return None
            self.buf += chunk
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("event") == "end-file" and msg.get("reason") == "eof":
                    self.ended = True
                if "data" in msg and msg.get("error") == "success":
                    return msg["data"]
        return None

    def load_and_play(self, track):
        self.ended = False
        self.pos = 0.0
        self.duration = track.duration or 0.0
        self._send("loadfile", track.url if track.is_yt else str(track.path), "replace")
        self._send("set_property", "pause", False)
        self.paused = False

    def poll(self):
        p = self._get("time-pos")
        if isinstance(p, (int, float)):
            self.pos = float(p)
        d = self._get("duration")
        if isinstance(d, (int, float)) and d > 0:
            self.duration = float(d)
        return self.pos

    def pause_toggle(self):
        self.paused = not self.paused
        self._send("set_property", "pause", self.paused)

    def seek(self, seconds):
        self._send("seek", seconds, "relative")

    def set_volume(self, volume):
        self.volume = max(0, min(130, int(volume)))
        self._send("set_property", "volume", self.volume)

    def close(self):
        self._send("quit")
        try:
            self.proc.wait(timeout=2)
        except Exception:
            self.proc.kill()
        try:
            os.unlink(self.sock_path)
        except OSError:
            pass


# ------------------------------------------------------------------- app
class App:
    def __init__(self, folder, truecolor, yt_query=""):
        self.root = Path(folder)
        self.local_queue = scan(self.root) if self.root.is_dir() else []
        self.queue = self.local_queue
        self.mode = "local"
        self.truecolor = truecolor
        self.index = -1; self.sel = 0; self.scroll = 0
        self.pos = self.dur = 0.0; self.paused = False
        self.volume = 80; self.shuffle = False; self.repeat = False
        self.title = self.artist = self.album = ""
        self.cover_data = None; self.cover_hash = None; self.cache = {}
        self.notice = ""; self.notice_until = 0.0
        self.last_sec = -1; self.resized = False; self.need = set()
        self.searching = False; self.query = ""
        self.audio = MpvAudio(self.volume)
        if Image is None:
            self.say("sem capa: instale python3-Pillow", 3600)
        if yt_query:
            self.do_search(yt_query)

    def say(self, text, seconds=6):
        self.notice = text; self.notice_until = time.time() + seconds
        self.need.add("info")

    def do_search(self, query):
        self.say(f"buscando no YouTube: {query} ...", 60)
        self.render(force=True)
        try:
            tracks = yt_search(query)
        except Exception as exc:
            self.say(f"busca falhou: {exc}", 10)
            return
        self.queue = tracks; self.mode = "youtube"
        self.index = -1; self.sel = 0; self.scroll = 0
        self.say(f"{len(tracks)} resultado(s) · enter toca", 6)
        self.need.add("all")
        self.play(0)

    def back_to_local(self):
        self.queue = self.local_queue; self.mode = "local"
        self.index = -1; self.sel = 0; self.scroll = 0
        self.say("fila local" if self.queue else "nenhuma musica local aqui", 5)
        self.need.add("all")

    def play(self, i):
        if not 0 <= i < len(self.queue):
            return
        track = self.queue[i]
        self.index = self.sel = i
        self.pos = 0.0; self.dur = track.duration or 0.0
        self.last_sec = -1; self.paused = False
        self.title, self.artist = track.title, track.artist
        self.album = "YouTube" if track.is_yt else ""
        self.cover_data = None; self.cover_hash = None
        if track.is_yt:
            self.say("carregando stream...", 8)
            threading.Thread(target=self._thumb, args=(track,), daemon=True).start()
        else:
            self.cover_data = find_cover(track.path)
            self.cover_hash = hash(self.cover_data) if self.cover_data else None
        self.audio.load_and_play(track)
        self.ensure_visible(); self.need.add("all")

    def _thumb(self, track):
        data = fetch_thumb(track.thumb)
        if data and self.index >= 0 and self.queue[self.index] is track:
            self.cover_data = data; self.cover_hash = hash(data)
            self.need.add("cover")

    def advance(self, step=1):
        n = len(self.queue)
        if not n:
            return
        if self.repeat and step > 0 and self.index >= 0:
            self.play(self.index); return
        if self.shuffle and step > 0 and n > 1:
            i = random.choice([k for k in range(n) if k != self.index])
        else:
            i = (self.index + step) % n if self.index >= 0 else 0
        self.play(i)

    def previous(self):
        if self.index >= 0 and self.pos > 3:
            self.audio.seek(-self.pos)
        else:
            self.advance(-1)

    def move(self, delta):
        if self.queue:
            self.sel = max(0, min(len(self.queue) - 1, self.sel + delta))
            self.ensure_visible(); self.need.add("queue")

    def ensure_visible(self):
        qrows = max(1, shutil.get_terminal_size((80, 24)).lines - 11)
        if self.sel < self.scroll:
            self.scroll = self.sel
        elif self.sel >= self.scroll + qrows:
            self.scroll = self.sel - qrows + 1
        self.scroll = max(0, self.scroll)

    def on_key(self, k):
        if self.searching:
            if k in ("\r", "\n"):
                q, self.searching, self.query = self.query.strip(), False, ""
                self.need.add("footer")
                if q:
                    self.do_search(q)
            elif k == "\x1b":
                self.searching = False; self.query = ""; self.need.add("footer")
            elif k in ("\x7f", "\x08"):
                self.query = self.query[:-1]; self.need.add("footer")
            elif len(k) == 1 and k.isprintable():
                self.query += k; self.need.add("footer")
            return True
        if k in ("q", "Q"):
            return False
        elif k == "/":
            self.searching = True; self.query = ""; self.need.add("footer")
        elif k in ("l", "L"):
            self.back_to_local()
        elif k == " ":
            if self.index < 0:
                self.play(self.sel)
            else:
                self.audio.pause_toggle(); self.paused = self.audio.paused
                self.need.add("info")
        elif k in ("\r", "\n"):
            self.play(self.sel)
        elif k in ("n", "N"):
            self.advance(1)
        elif k in ("p", "P"):
            self.previous()
        elif k in RIGHT:
            self.audio.seek(5)
        elif k in LEFT:
            self.audio.seek(-5)
        elif k in UP:
            self.move(-1)
        elif k in DOWN:
            self.move(1)
        elif k in PGUP:
            self.move(-10)
        elif k in PGDN:
            self.move(10)
        elif k in HOME:
            self.move(-10 ** 6)
        elif k in END:
            self.move(10 ** 6)
        elif k in ("+", "="):
            self.volume = min(130, self.volume + 5)
            self.audio.set_volume(self.volume); self.need.add("info")
        elif k in ("-", "_"):
            self.volume = max(0, self.volume - 5)
            self.audio.set_volume(self.volume); self.need.add("info")
        elif k in ("s", "S"):
            self.shuffle = not self.shuffle; self.need.add("info")
        elif k in ("r", "R"):
            self.repeat = not self.repeat; self.need.add("info")
        return True

    # ---- desenho
    def layout(self, W, H):
        teto = 44 if W >= 110 else 30 if W >= 80 else 24
        cover = min((W - 6) // 2, 2 * (H - 5), teto)
        cover -= cover % 2
        if cover < 16:
            cover = 0
        x0 = 2 + (cover + 3 if cover else 0)
        return {"W": W, "H": H, "cover": cover, "x0": x0,
                "rw": max(10, W - x0 - 1), "qrows": max(0, H - 11)}

    def cover_lines(self, cols):
        key = (self.cover_hash, cols, self.truecolor, Image is not None)
        if key not in self.cache:
            lines = None
            if self.cover_data and Image is not None:
                try:
                    lines = build_cover(self.cover_data, cols, self.truecolor)
                except Exception:
                    lines = None
            if lines is None:
                msg = "sem Pillow" if (self.cover_data and Image is None) else "sem capa"
                lines = placeholder(cols, msg)
            if len(self.cache) > 12:
                self.cache.clear()
            self.cache[key] = lines
        return self.cache[key]

    def part_header(self, L):
        W = L["W"]
        right = "YouTube" if self.mode == "youtube" else str(self.root)
        right = clip(right, W - 14)
        return (f"{ESC}[1;1H{ESC}[2K{ESC}[1;2H{WINE}{BOLD}JPLAYER{RESET}"
                f"{ESC}[1;{max(10, W - len(right))}H{DIM}{right}{RESET}"
                f"{ESC}[2;1H{ESC}[2K{ESC}[2;2H{LINE}{'─' * (W - 2)}{RESET}")

    def part_cover(self, L):
        if not L["cover"]:
            return ""
        if os.environ.get("JPLAYER_SIXEL") == "1" and self.cover_data and Image is not None:
            try:
                return f"{ESC}[3;2H" + sixel_cover(self.cover_data, L["cover"])
            except Exception:
                pass
        return "".join(f"{ESC}[{3 + i};2H{line}" for i, line in enumerate(self.cover_lines(L["cover"])))

    def part_info(self, L):
        x0, rw = L["x0"], L["rw"]
        if self.index >= 0:
            title, artist, album = self.title, self.artist, self.album
        else:
            title, artist, album = "Nada tocando", "enter toca · / busca no YouTube", ""
        state = "■ parado" if self.index < 0 else ("⏸ pausado" if self.paused else "▶ tocando")
        status = f"{state}  vol {self.volume}%"
        if rw >= 34:
            status += f"  aleatório {'on' if self.shuffle else 'off'}  repetir {'on' if self.repeat else 'off'}"
        notice = self.notice if time.time() < self.notice_until else ""
        return (f"{ESC}[3;{x0}H{BOLD}{TEXT}{clip(title, rw)}{RESET}{ESC}[K"
                f"{ESC}[4;{x0}H{DIM}{clip(artist, rw)}{RESET}{ESC}[K"
                f"{ESC}[5;{x0}H{DIM}{clip(album, rw)}{RESET}{ESC}[K"
                f"{ESC}[6;{x0}H{ESC}[K"
                f"{ESC}[8;{x0}H{GREEN}{clip(status, rw)}{RESET}{ESC}[K"
                f"{ESC}[9;{x0}H{RED}{clip(notice, rw)}{RESET}{ESC}[K")

    def part_progress(self, L):
        x0, rw = L["x0"], L["rw"]
        cur, tot = fmt(self.pos), fmt(self.dur)
        bar_w = max(8, rw - len(cur) - len(tot) - 2)
        filled = int(bar_w * min(1.0, self.pos / self.dur)) if self.dur > 0 else 0
        return (f"{ESC}[7;{x0}H{DIM}{cur}{RESET} {GREEN}{'━' * filled}{LINE}{'━' * (bar_w - filled)}"
                f"{RESET} {DIM}{tot}{RESET}{ESC}[K")

    def part_queue(self, L):
        x0, rw = L["x0"], L["rw"]
        nome = "YOUTUBE" if self.mode == "youtube" else "FILA"
        out = [f"{ESC}[10;{x0}H{DIM}{nome} · {len(self.queue)} faixa(s){RESET}{ESC}[K"]
        for i in range(L["qrows"]):
            row, idx = 11 + i, self.scroll + i
            if idx < len(self.queue):
                text = clip(("▶ " if idx == self.index else "  ") + self.queue[idx].label, rw).ljust(rw)
                style = (GREEN if idx == self.index else TEXT) + (REV if idx == self.sel else "")
                out.append(f"{ESC}[{row};{x0}H{style}{text}{RESET}")
            else:
                out.append(f"{ESC}[{row};{x0}H{ESC}[K")
        return "".join(out)

    def part_footer(self, L):
        W, H = L["W"], L["H"]
        if self.searching:
            text = f"buscar no YouTube: {self.query}▌   (enter busca · esc cancela)"
            style = GREEN
        else:
            text = ("/ youtube · l local · espaço pausa · n/p faixa · ←/→ ±5s · "
                    "↑/↓ fila · enter toca · +/- volume · s aleatório · r repetir · q sai"
                    if W >= 100 else
                    "/ youtube · espaço pausa · n/p · enter toca · q sai")
            style = DIM
        return f"{ESC}[{H};1H{ESC}[2K{ESC}[{H};2H{style}{clip(text, W - 2)}{RESET}"

    def render(self, force=False):
        if force:
            self.need.add("all")
        if not self.need:
            return
        W, H = shutil.get_terminal_size((80, 24))
        need, self.need = self.need, set()
        if W < 44 or H < 12:
            os.write(1, f"{ESC}[2J{ESC}[1;1Hterminal pequeno demais ({W}x{H})".encode())
            return
        L = self.layout(W, H)
        out = []
        if "all" in need:
            out.append(f"{RESET}{ESC}[2J")
            need = {"header", "cover", "info", "progress", "queue", "footer"}
        for name in ("header", "cover", "info", "progress", "queue", "footer"):
            if name in need:
                out.append(getattr(self, "part_" + name)(L))
        os.write(1, "".join(out).encode())

    def run(self):
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        signal.signal(signal.SIGWINCH, lambda *a: setattr(self, "resized", True))
        tty.setcbreak(fd)
        os.write(1, f"{ESC}[?1049h{ESC}[?25l{ESC}[?7l".encode())
        try:
            self.need.add("all")
            if self.mode == "local" and self.queue and self.index < 0:
                self.play(0)
            while True:
                if self.resized:
                    self.resized = False; self.ensure_visible(); self.need.add("all")
                if self.notice and time.time() >= self.notice_until:
                    self.notice = ""; self.need.add("info")
                self.render()
                if self.index >= 0 and not self.paused:
                    self.pos = self.audio.poll()
                    self.dur = self.audio.duration or self.dur
                    if int(self.pos) != self.last_sec:
                        self.last_sec = int(self.pos); self.need.add("progress")
                    if self.audio.ended:
                        self.audio.ended = False
                        self.advance(1)
                ready, _, _ = select.select([fd], [], [], 0.20)
                if fd in ready:
                    raw = os.read(fd, 64)
                    if not raw:
                        break
                    for key in KEY_RE.findall(raw.decode("utf-8", "ignore")):
                        if self.on_key(key) is False:
                            return
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
            os.write(1, f"{RESET}{ESC}[?7h{ESC}[?25h{ESC}[?1049l".encode())
            self.audio.close()


def main():
    args = sys.argv[1:]
    if "-h" in args or "--help" in args:
        print(__doc__); return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("JPlayer precisa rodar num terminal de verdade.")
    force = os.environ.get("JPLAYER_COLOR", "").lower()
    # Truecolor SO se o terminal anunciar (COLORTERM) ou for forcado.
    # JTerm e varios terminais nao parseiam 38;2 e a capa vira bloco solido.
    truecolor = force == "truecolor" or (
        force != "256" and "--256" not in args
        and os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"))
    args = [a for a in args if a != "--256"]
    yt_query = ""
    if args and args[0] in ("yt", "--yt"):
        yt_query = " ".join(args[1:]).strip()
        folder = Path.cwd()
    elif args:
        folder = Path(args[0]).expanduser()
        if not folder.is_dir():
            sys.exit(f"pasta nao encontrada: {folder}")
    elif Path("/mnt/sd").is_dir() and any(Path("/mnt/sd").iterdir()):
        folder = Path("/mnt/sd")
    else:
        folder = Path.cwd()
    try:  # aparece no dock; sem barramento (ou sem jipc) toca como sempre
        raiz_jdev = Path(__file__).resolve().parent.parent
        if str(raiz_jdev) not in sys.path:
            sys.path.insert(0, str(raiz_jdev))
        import jcore.jipc as jipc
        jipc.registrar("jplayer")
    except Exception:
        pass
    App(folder.resolve() if folder.is_dir() else folder, truecolor, yt_query).run()


if __name__ == "__main__":
    main()
