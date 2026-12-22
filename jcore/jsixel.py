"""jsixel - codifica e decodifica Sixel (JTerm, JPlayer, JFiles). Pillow é opcional.

Suporte: o JTerm exporta JTERM_SIXEL=1; JSIXEL=0 desliga em qualquer programa.
"""
import colorsys
import hashlib
import io
import os
import re
import struct
import sys
import threading
from array import array
from collections import OrderedDict

try:
    from PIL import Image
except ImportError:
    Image = None

MAX_CORPO = 8 * 1024 * 1024      # caracteres de uma sequência
MAX_LADO = 4096
MAX_PIXELS = 4_000_000           # saída (decodificada ou codificada)
MAX_ENTRADA = 50_000_000         # pixels da imagem de origem
MAX_TRABALHO = 24_000_000        # pixels pintados (limita "$" + "!n" repetidos)
MAX_CACHE = 16

CABECALHO_RE = re.compile(r"([0-9;]*)q")
TOKEN_RE = re.compile(r'#([0-9;]*)|!([0-9]*)([?-~])|([?-~]+)|([$-])|"([0-9;]*)')

stats = {"codificacoes": 0}
_cache = OrderedDict()
_trava = threading.Lock()


def suportado():
    if os.environ.get("JSIXEL") == "0" or Image is None:
        return False
    if os.environ.get("TMUX") or os.environ.get("STY"):   # multiplexador no meio: não garante Sixel
        return False
    return os.environ.get("JTERM_SIXEL") == "1"


def celula(fd=1):
    """(largura, altura) da célula em pixels. O tty vale mais: acompanha zoom e resize."""
    try:
        import fcntl
        import termios
        lin, col, px, py = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
        if lin and col and px >= col and py >= lin:
            return px // col, py // lin
    except (ImportError, OSError):
        pass
    try:
        a, b = os.environ.get("JTERM_CELL", "").lower().split("x")
        return max(4, int(a)), max(6, int(b))
    except ValueError:
        return 9, 18


# ── decodificação ────────────────────────────────────────────────────────────
def _numeros(texto):
    return [min(int(p[:7]), 9_999_999) if p else 0 for p in texto.split(";")]


def _cor(r, g, b):
    return int.from_bytes(bytes((r, g, b, 255)), sys.byteorder)


# paleta inicial do VT340, em porcentagem
_VT340 = ((0, 0, 0), (20, 20, 80), (80, 13, 13), (20, 80, 20), (80, 20, 80), (20, 80, 80), (80, 80, 20), (53, 53, 53),
          (26, 26, 26), (33, 33, 60), (60, 26, 26), (33, 60, 33), (60, 33, 60), (33, 60, 60), (60, 60, 33), (80, 80, 80))


def decodificar(seq, fundo=(0, 0, 0)):
    """`seq` é o miolo do DCS ("0;1;0q...", sem ESC P nem ST). Devolve PIL RGBA ou None.

    Com P2=1 o que não foi pintado fica transparente; senão a área dos raster
    attributes é preenchida com `fundo`."""
    if Image is None or len(seq) > MAX_CORPO:
        return None
    cab = CABECALHO_RE.match(seq)
    if not cab:
        return None
    params = _numeros(cab.group(1))
    transparente = len(params) > 1 and params[1] == 1

    paleta = {i: _cor(*(v * 255 // 100 for v in rgb)) for i, rgb in enumerate(_VT340)}
    cor = paleta[0]
    linhas = []                      # array("I") por linha de pixels
    x = y = larg = alt = trabalho = 0
    raster = (0, 0)

    def pintar(mascara, rep):
        nonlocal larg, alt, trabalho
        fim = min(x + rep, MAX_LADO)
        n = fim - x
        if n <= 0 or not mascara:
            return True
        for dy in range(6):
            if not mascara >> dy & 1:
                continue
            py = y + dy
            novo = max(larg, fim)
            if py >= MAX_LADO or novo * max(alt, py + 1) > MAX_PIXELS:
                return False
            while len(linhas) <= py:
                linhas.append(array("I"))
            linha = linhas[py]
            if len(linha) < fim:
                linha.frombytes(bytes(4 * (fim - len(linha))))
            if n == 1:
                linha[x] = cor
            else:
                linha[x:fim] = array("I", (cor,)) * n
            larg, alt = novo, max(alt, py + 1)
            trabalho += n
        return trabalho <= MAX_TRABALHO

    for m in TOKEN_RE.finditer(seq, cab.end()):
        registro, rep, ch, solto, ctrl, rast = m.groups()
        if solto is not None:
            for c in solto:
                if not pintar(ord(c) - 63, 1):
                    return None
                x += 1
        elif ch is not None:
            r = min(int(rep[:7] or 1), MAX_LADO) or 1
            if not pintar(ord(ch) - 63, r):
                return None
            x += r
        elif registro is not None:
            v = _numeros(registro)
            idx = v[0]
            if len(v) >= 5:
                if v[1] == 1:        # HLS; no Sixel o matiz 0 é azul
                    rgb = colorsys.hls_to_rgb(((v[2] - 120) % 360) / 360, min(v[3], 100) / 100,
                                              min(v[4], 100) / 100)
                    paleta[idx] = _cor(*(round(k * 255) for k in rgb))
                else:
                    paleta[idx] = _cor(*(min(k, 100) * 255 // 100 for k in v[2:5]))
            cor = paleta.get(idx, _cor(255, 255, 255))
        elif ctrl == "$":
            x = 0
        elif ctrl == "-":
            x, y = 0, y + 6
        elif rast is not None:
            v = _numeros(rast)
            if len(v) >= 4:
                raster = (min(v[2], MAX_LADO), min(v[3], MAX_LADO))

    w, h = max(larg, raster[0]), max(alt, raster[1])
    if not w or not h or w * h > MAX_PIXELS:
        return None
    vazia = bytes(4 * w)
    dados = bytearray()
    for py in range(h):
        b = linhas[py].tobytes() if py < len(linhas) else b""
        dados += b + vazia[len(b):]
    img = Image.frombytes("RGBA", (w, h), bytes(dados))
    if not transparente and raster[0] and raster[1]:
        base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        base.paste(tuple(fundo) + (255,), (0, 0, raster[0], raster[1]))
        base.alpha_composite(img)
        img = base
    return img


# ── codificação ──────────────────────────────────────────────────────────────
def _rle(n, ch):
    return f"!{n}{ch}" if n > 3 else ch * n


def _sixel(img):
    """PIL RGBA -> sequência Sixel completa; alfa baixo vira pixel não pintado."""
    w, h = img.size
    base = img.convert("RGB")
    paleta_img = base.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    q = base.quantize(palette=paleta_img, dither=Image.Dither.FLOYDSTEINBERG)
    pal = q.getpalette()
    idx = bytearray(q.tobytes())
    alfa = img.getchannel("A").tobytes()
    vazio = alfa.translate(bytes(1 if a < 128 else 0 for a in range(256)))
    usados = sorted({i for i, v in zip(idx, vazio, strict=True) if not v})
    out = [f'\x1bP0;1;0q"1;1;{w};{h}']
    for i in usados:
        r, g, b = pal[i * 3:i * 3 + 3]
        out.append(f"#{i};2;{(r * 100 + 127) // 255};{(g * 100 + 127) // 255};{(b * 100 + 127) // 255}")
    for topo in range(0, h, 6):
        cores = {}                               # cor -> {x: máscara}
        for dy in range(min(6, h - topo)):
            ini = (topo + dy) * w
            bit = 1 << dy
            for x, (c, v) in enumerate(zip(idx[ini:ini + w], vazio[ini:ini + w], strict=True)):
                if not v:
                    colunas = cores.get(c)
                    if colunas is None:
                        colunas = cores[c] = {}
                    colunas[x] = colunas.get(x, 0) | bit
        faixas = []
        for c, colunas in cores.items():
            partes, pos, ant, n = [f"#{c}"], 0, "", 0
            for x in sorted(colunas):
                ch = chr(63 + colunas[x])
                if x == pos and ch == ant:
                    n += 1
                else:
                    if n:
                        partes.append(_rle(n, ant))
                    if x > pos:
                        partes.append(_rle(x - pos, "?"))
                    ant, n = ch, 1
                pos = x + 1
            partes.append(_rle(n, ant))
            faixas.append("".join(partes))
        out.append("$".join(faixas) + "-")
    out.append("\x1b\\")
    return "".join(out)


def codificar(dados, larg, alt, modo="conter", preparar=None):
    """bytes de imagem -> Sixel num quadro de exatamente larg x alt pixels (com cache).

    modo "conter": imagem inteira, encostada no topo/esquerda (sem ampliar);
    modo "quadrado": recorte quadrado central, centralizado no quadro.
    Devolve None sem Pillow ou se a imagem for inválida/grande demais."""
    larg, alt = int(larg), int(alt)
    if Image is None or larg < 1 or alt < 1 or larg * alt > MAX_PIXELS:
        return None
    chave = (hashlib.sha1(dados).digest(), larg, alt, modo, getattr(preparar, "__qualname__", None))
    with _trava:
        if chave in _cache:
            _cache.move_to_end(chave)
            return _cache[chave]
    try:
        with Image.open(io.BytesIO(dados)) as orig:
            if orig.width * orig.height > MAX_ENTRADA:
                return None
            orig.draft("RGB", (larg * 2, alt * 2))     # JPEG enorme: decodifica já reduzido
            img = orig.convert("RGBA")
        if preparar:
            img = preparar(img).convert("RGBA")
        quadro = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
        if modo == "quadrado":
            lado = min(img.size)
            x, y = (img.width - lado) // 2, (img.height - lado) // 2
            novo = min(larg, alt)
            img = img.crop((x, y, x + lado, y + lado)).resize((novo, novo), Image.Resampling.LANCZOS)
            quadro.paste(img, ((larg - novo) // 2, (alt - novo) // 2))
        else:
            img.thumbnail((larg, alt), Image.Resampling.LANCZOS)
            quadro.paste(img, (0, 0))
        seq = _sixel(quadro)
    except Exception:        # arquivo corrompido, formato estranho, falta de memória
        return None
    with _trava:
        stats["codificacoes"] += 1
        _cache[chave] = seq
        while len(_cache) > MAX_CACHE:
            _cache.popitem(last=False)
    return seq
