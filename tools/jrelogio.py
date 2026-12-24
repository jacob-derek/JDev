#!/usr/bin/env python3
"""jrelogio - relógio selva: um tucano fofo espera enquanto a areia da ampulheta cai (1 volta por minuto).

    python3 jrelogio.py               janela normal (o JWM trata como qualquer janela)
    python3 jrelogio.py --rapido      a ampulheta vira a cada 10 s (para ver a animação sem esperar)
    python3 jrelogio.py --ciclo 5m    a ampulheta vira a cada 5 min (aceita 90, 45s, 5m, 1h30m, 1:30)
    python3 jrelogio.py --timer 25m   conta de agora até 25 min, mostra o tempo que falta e avisa (JToast) no fim
    python3 jrelogio.py --sem-borda --pos 40,40     janelinha sem moldura (override-redirect) numa posição
    JRELOGIO_ESCALA=6 muda o tamanho (padrão 5)
    Botões na janela: hora atual, cronômetro, pausar/continuar, zerar e timer de 5/10/25/60 min.
    A janela é responsiva: arraste a borda e a cena/painel acompanham mantendo a proporção.
    python3 jrelogio.py --terminal    tela cheia no terminal (truecolor + meio-bloco; h/c/espaço/z/1-4/q)

Tudo é desenhado com quadradinhos (pixel art) a partir de funções puras, então dá para testar sem tela.
A ampulheta vira de cabeça para baixo no segundo 0; o tucano pisca, respira, e dorme à noite (21h às 6h).
As cores vêm do jtheme ativo (fundo, pílula, texto, folhas, vidro e areia); sem JDev por perto,
ele cai para a paleta selva original. A moldura e os 60 pontinhos do minuto seguem o tema também.
"""
from __future__ import annotations

import math
import os
import random
import select
import shutil
import sys
import time

W, H = 52, 64                      # tamanho da cena em "pixels lógicos"
CX = 19                            # eixo da ampulheta
TOPO0, TOPO1 = 12, 24              # bulbo de cima (linhas)
PESCOCO = 25
BASE0, BASE1 = 26, 38              # bulbo de baixo
NLIN = TOPO1 - TOPO0 + 1           # 13 linhas de areia em cada bulbo
FLIP_S = 0.8                       # duração da virada

CORES_BASE = {
    "bg": "#f4f9e9", "pill": "#e2efc9", "texto": "#3b5d3a", "moldura": "#7fc4de",
    "f1": "#6fbf5a", "f2": "#3f9a4a", "f3": "#a5d96b", "vine": "#4f9f55",
    "madeira": "#a8723b", "madeira2": "#7d5128",
    "vidro": "#b9e3f2", "borda": "#7fc4de", "areia": "#f2c14e", "areia2": "#e0a232",
    "ponto": "#7fae6a", "ponto_aceso": "#f2c14e", "ceu": "#ffd23f",
    "K": "#2b2b33", "W": "#fbf7ee", "Y": "#ffd23f", "O": "#ff8c2a", "R": "#e0443a",
    "B": "#4aa8d8", "P": "#15151a", "F": "#f08a24", "zz": "#7fa9c9",
}


def _mix(a: str, b: str, k: float) -> str:
    """Mistura duas cores '#rrggbb' (k=0 → a, k=1 → b)."""
    va, vb = (int(a[i:i + 2], 16) for i in (1, 3, 5)), (int(b[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * k):02x}" for x, y in zip(va, vb))


def com_cenario(c: dict) -> dict:
    """Acrescenta as cores do cenário (céu, morros, brilhos), derivadas da paleta."""
    noite, lua = "#141a38", "#e8ecff"
    return {
        **c,
        "ceu1": _mix(c["bg"], c["borda"], .55), "ceu2": _mix(c["bg"], c["borda"], .32),
        "ceu3": _mix(c["bg"], c["borda"], .14),
        "n_ceu1": noite, "n_ceu2": _mix(noite, c["borda"], .14), "n_ceu3": _mix(noite, c["borda"], .27),
        "monte": _mix(c["bg"], c["f1"], .42), "monte2": _mix(c["bg"], c["f2"], .62),
        "n_monte": _mix(noite, c["f2"], .28), "n_monte2": _mix(noite, c["f2"], .46),
        "brilho": _mix(c["vidro"], "#ffffff", .75), "nuvem": _mix(c["bg"], "#ffffff", .7),
        "estrela": lua, "realce": _mix(c["pill"], c["moldura"], .45), "apagado": _mix(c["bg"], c["texto"], .3), "flor": _mix(c["R"], "#ffffff", .35), "sombra": _mix(c["madeira2"], "#000000", .25),
    }


CORES = com_cenario(CORES_BASE)
_TEMA_ATUAL = None


def _raiz_jdev():
    """Procura a raiz do JDev a partir deste arquivo (tools/, raiz ou Downloads)."""
    aqui = os.path.dirname(os.path.abspath(__file__))
    for cand in (aqui, os.path.dirname(aqui), os.path.expanduser("~/JDev")):
        if os.path.isfile(os.path.join(cand, "jcore", "jtheme.py")):
            return cand
    return None


def cores_do_tema(t: dict) -> dict:
    """Traduz os papéis do jtheme para a cena do relógio, sem apagar a identidade do tucano."""
    claro = bool(t.get("light"))
    return {
        **CORES_BASE,
        "bg": t["bg_deep"] if not claro else t["bg"],
        "pill": t["bg_alt"] if not claro else t["bg_hover"],
        "texto": t["fg_bright"],
        "moldura": t["border"],
        "f1": t["green"], "f2": t["cyan"], "f3": t["yellow"], "vine": t["green"],
        "madeira": t["orange"], "madeira2": t["focus"],
        "vidro": t["bg_hover"], "borda": t["cyan"],
        "areia": t["yellow"], "areia2": t["orange"],
        "ponto": t["dim"], "ponto_aceso": t["focus"], "ceu": t["yellow"],
        "zz": t["cyan2"],
    }


def atualizar_tema() -> bool:
    """Relê o tema escolhido; devolve True se as cores mudaram (troca ao vivo)."""
    global CORES, _TEMA_ATUAL
    raiz = _raiz_jdev()
    if not raiz:
        return False
    try:
        if raiz not in sys.path:
            sys.path.insert(0, raiz)
        import jcore.jtheme as jtheme
        nome = jtheme.escolhido()
        if nome == _TEMA_ATUAL:
            return False
        tema = jtheme.THEMES.get(nome)
        if not tema:
            return False
        CORES = com_cenario(cores_do_tema(tema))
        _TEMA_ATUAL = nome
        return True
    except Exception:
        return False

# ── tucano 16x15, olhando para a esquerda (para a ampulheta) ──────────────────
TUCANO = [
    "......KKKK......",
    ".....KKKKKK.....",
    "..YYYYKKKKKK....",
    ".YYYYYYBPKKK....",
    "YYYYYYYYBKKKK...",
    "OOOOOOYWWKKKKK..",
    ".ROOOOWWWWKKKK..",
    "..RO..WWWWKKKKK.",
    "......WWWWKKKKK.",
    ".......WWKKKKK..",
    ".......KKKKKKK..",
    "........KKKKK..K",
    ".........KKKK.KK",
    "........F..F..K.",
    "........FF.FF...",
]
TUC_X, TUC_Y = 34, 26              # canto do sprite (pés ficam em y=39..40, em cima do galho)

# ── fonte 5x7 dos dígitos ─────────────────────────────────────────────────────
DIGITOS = {
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    ":": ["0", "0", "1", "0", "1", "0", "0"],
}


# ── lógica pura ───────────────────────────────────────────────────────────────
def eh_noite(hora: int) -> bool:
    return hora >= 21 or hora < 6


def parse_duracao(texto: str) -> float:
    """'90' → 90 s; '45s', '5m', '1h30m', '1:30' (= 1 min 30 s; '1:02:03' = 1 h 2 min 3 s) → segundos."""
    t = (texto or "").strip().lower().replace(" ", "")
    if not t:
        raise ValueError("duração vazia")
    if ":" in t:
        partes = [int(p) for p in t.split(":")]
        if len(partes) > 3 or any(p < 0 for p in partes):
            raise ValueError(texto)
        seg = 0
        for p in partes:
            seg = seg * 60 + p
        return float(seg)
    total, num = 0.0, ""
    for ch in t:
        if ch.isdigit() or ch == ".":
            num += ch
        elif ch in "hms" and num:
            total += float(num) * {"h": 3600, "m": 60, "s": 1}[ch]
            num = ""
        else:
            raise ValueError(texto)
    if num:
        total += float(num)
    if total <= 0:
        raise ValueError(texto)
    return total


def texto_restante(restante: float) -> str:
    """'MM:SS' do que falta (ou 'H:MM' com horas → 'HH:MM'): sempre 5 caracteres para caber na pílula."""
    r = max(0, int(math.ceil(restante)))
    if r >= 3600:
        return f"{min(99, r // 3600):02d}:{(r % 3600) // 60:02d}"
    return f"{r // 60:02d}:{r % 60:02d}"


def progresso(ts: float, ciclo: float = 60.0) -> tuple[float, float]:
    """(p, t_desde_virada): p de 0 a 1 ao longo do ciclo; t_desde_virada em segundos desde o começo do ciclo."""
    t = ts % ciclo
    return t / ciclo, t


def _meia_largura(y: int) -> int:
    """Meia-largura do vidro (contorno) na linha y; 0 no pescoço."""
    if TOPO0 <= y <= TOPO1:
        return 1 + round(6 * (TOPO1 - y) / (NLIN - 1))
    if BASE0 <= y <= BASE1:
        return 1 + round(6 * (y - BASE0) / (NLIN - 1))
    return 0


def ampulheta_pixels(p: float, t: float = 0.0, fluxo: bool = True):
    """[(x, y, cor)] da ampulheta com a areia em p (0 = tudo em cima, 1 = tudo embaixo)."""
    px = []
    for x in range(CX - 9, CX + 10):
        for y in (10, 11, 39, 40):
            px.append((x, y, "madeira2" if y in (10, 40) else "madeira"))
    for y in range(12, 39):
        px += [(CX - 9, y, "madeira"), (CX + 9, y, "madeira")]
    for y in list(range(TOPO0, TOPO1 + 1)) + list(range(BASE0, BASE1 + 1)):
        hw = _meia_largura(y)
        px += [(CX - hw, y, "borda"), (CX + hw, y, "borda")]
        for x in range(CX - hw + 1, CX + hw):
            px.append((x, y, "vidro"))
    px.append((CX, PESCOCO, "borda"))
    topo_n = round(NLIN * (1 - p))
    base_n = round(NLIN * p)
    for i in range(topo_n):                       # areia de cima: sobe a partir do fundo do bulbo
        y = TOPO1 - i
        hw = _meia_largura(y)
        for x in range(CX - hw + 1, CX + hw):
            px.append((x, y, "areia" if (x + y) % 5 else "areia2"))
    for i in range(base_n):                       # areia de baixo: monte (a camada de cima é mais estreita)
        y = BASE1 - i
        hw = _meia_largura(y)
        folga = 1 if i == base_n - 1 and base_n > 2 else 0
        for x in range(CX - hw + 1 + folga, CX + hw - folga):
            px.append((x, y, "areia" if (x + y) % 5 else "areia2"))
    for y in (TOPO0 + 1, TOPO0 + 2, TOPO0 + 3, BASE1 - 3, BASE1 - 2):    # reflexo no vidro
        px.append((CX - _meia_largura(y) + 2, y, "brilho"))
    if fluxo and 0 < topo_n and base_n < NLIN:
        y_fim = BASE1 - base_n
        fase = int(t * 8)
        for y in range(PESCOCO, y_fim + 1):
            if (y + fase) % 3:
                px.append((CX, y, "areia"))
    return px


def virar(pixels, s: float):
    """Espelha a cena verticalmente em torno do pescoço com fator s (1 → -1): efeito de virar a ampulheta."""
    out = []
    for x, y, c in pixels:
        out.append((x, round(PESCOCO + (y - PESCOCO) * s), c))
    return out


def tucano_pixels(t: float, noite: bool, rng_semente: int = 0):
    """Pixels do tucano: respira (cabeça sobe/desce 1px), pisca de tempos em tempos, dorme à noite."""
    ciclo = 4.6 + (rng_semente % 3) * 0.4
    fase = t % ciclo
    pisca = noite or fase > ciclo - 0.25
    olhando_fora = (int(t // 11) % 3 == 2) and not noite     # de vez em quando olha para frente
    bob = 1 if int(t / 0.9) % 2 else 0
    out = []
    for j, linha in enumerate(TUCANO):
        for i, ch in enumerate(linha):
            if ch == ".":
                continue
            if j == 3 and i in (7, 8) and (pisca or olhando_fora):
                ch = "K" if pisca and i == 8 else ("B" if i == 7 else "P")
            elif j == 3 and i == 7 and not pisca:
                ch = "B"
            dy = bob if j <= 9 else 0
            out.append((TUC_X + i, TUC_Y + j + dy, ch))
    if noite:                                                      # zZ subindo
        k = int(t / 0.8) % 3
        out += [(TUC_X + 5, TUC_Y - 2 - k, "zz"), (TUC_X + 6, TUC_Y - 2 - k, "zz"),
                (TUC_X + 6, TUC_Y - 3 - k, "zz"), (TUC_X + 7, TUC_Y - 3 - k, "zz")]
    return out


def texto_pixels(hhmm: str, dois_pontos: bool = True):
    """Pixels do 'HH:MM' (fonte 5x7) centrado em x, linhas 52..58."""
    largura = sum((len(DIGITOS[c][0]) if c != ":" else 1) + 1 for c in hhmm) - 1
    x = (W - largura) // 2
    out = []
    for c in hhmm:
        g = DIGITOS[c]
        if c == ":" and not dois_pontos:
            x += 2
            continue
        for j, linha in enumerate(g):
            for i, bit in enumerate(linha):
                if bit == "1":
                    out.append((x + i, 52 + j, "texto"))
        x += len(g[0]) + 1
    return out


def moldura_pixels():
    """Moldura fina do tema, com cantos cortados para não virar caixa corporativa."""
    out = []
    for x in range(2, W - 2):
        out += [(x, 0, "moldura"), (x, H - 1, "moldura")]
    for y in range(2, H - 2):
        out += [(0, y, "moldura"), (W - 1, y, "moldura")]
    out += [(1, 1, "moldura"), (W - 2, 1, "moldura"), (1, H - 2, "moldura"), (W - 2, H - 2, "moldura")]
    return out


def minuto_pixels(p: float):
    """60 pontinhos em volta da ampulheta: o minuto vira relógio de verdade, não só areia."""
    out = []
    acesos = int(round(max(0.0, min(1.0, p)) * 60))
    for i in range(60):
        ang = -math.pi / 2 + (i / 60) * math.tau
        x = round(19 + math.cos(ang) * 15)
        y = round(25 + math.sin(ang) * 19)
        out.append((x, y, "ponto_aceso" if i < acesos else "ponto"))
    return out


def _disco(cx: int, cy: int, r: int, cor: str):
    return [(x, y, cor) for x in range(cx - r, cx + r + 1) for y in range(cy - r, cy + r + 1)
            if (x - cx) ** 2 + (y - cy) ** 2 <= r * r + 1]


def ceu_pixels(noite: bool, t: float):
    """Céu em faixas, com sol e nuvens de dia; lua, estrelas piscando de noite."""
    pre = "n_" if noite else ""
    out = []
    for y in range(1, 47):
        for x in range(1, W - 1):
            faixa = 1 if y < 15 else 2 if y < 28 else 3
            if y in (14, 27) and (x + y) % 2:                  # pontilhado entre as faixas
                faixa += 1
            out.append((x, y, f"{pre}ceu{faixa}"))
    if noite:
        for i, (x, y) in enumerate(((7, 8), (15, 5), (27, 3), (33, 9), (31, 19), (46, 17), (40, 22), (8, 21))):
            if (int(t * 1.5) + i * 3) % 7:
                out.append((x, y, "estrela"))
        out += _disco(43, 9, 3, "ceu") + _disco(45, 8, 3, "n_ceu1")
    else:
        out += _disco(43, 9, 3, "ceu")
        raios = ((43, 4), (43, 14), (38, 9), (48, 9)) if int(t) % 2 else ((40, 6), (46, 6), (40, 12), (46, 12))
        out += [(x, y, "ceu") for x, y in raios]
        desl = int(t / 4) % (W + 12)
        for base, y in ((4, 7), (30, 17)):                     # nuvens passando
            x = (base + desl) % (W + 12) - 8
            out += [(x + i, y, "nuvem") for i in range(8)] + [(x + i, y - 1, "nuvem") for i in range(2, 6)]
    return out


def cenario_pixels(t: float, p: float = 0.0, noite: bool = False):
    """Fundo selva no tema: céu, morros, folhas, cipó, galho, minuto em pontinhos e pílula."""
    pre = "n_" if noite else ""
    out = ceu_pixels(noite, t)
    for x in range(1, W - 1):                     # morros ao fundo e na frente
        for y in range(round(35 + 3 * math.sin(x / 7)), 47):
            out.append((x, y, f"{pre}monte"))
        for y in range(round(43 + 2 * math.sin(x / 4 + 2)), H - 1):
            out.append((x, y, f"{pre}monte2"))
    bal = int(t / 1.3) % 2
    for cx, cy, r, cor in ((2, 1, 4, "f2"), (8, 0, 3, "f1"), (13, 0, 2, "f2"), (4, 0, 2, "f3"),
                           (50, 0, 4, "f2"), (44, 0, 2, "f1"), (39, 0, 1, "f2"), (49, 1, 2, "f1")):
        out += _disco(cx, cy, r, cor)             # copas
    for y in range(5, 34):                        # cipó
        x = 3 + round(math.sin(y / 4))
        out.append((x, y, "vine"))
        if y % 7 == 3:
            lado = 1 if y % 2 else -1
            out += [(x + lado, y, "f1"), (x + 2 * lado, y - bal, "f3"), (x + lado, y + 1, "f2")]
    for x in range(31, W - 1):                    # galho
        out += [(x, 41, "madeira"), (x, 42, "madeira2")]
    out += [(x, 43, "sombra") for x in range(44, W - 1)]
    out += [(47 + bal, 38, "f1"), (48 + bal, 38, "f3"), (49, 39, "f2"), (48, 40, "f1"), (49, 40, "f3")]
    out += [(32, 43, "f2"), (33, 43, "f1"), (33, 44, "f2"), (48, 36, "flor"), (47, 37, "flor"),
            (49, 37, "flor"), (48, 37, "ponto_aceso")]
    if noite:                                     # vaga-lumes
        for i, (x, y) in enumerate(((7, 44), (33, 33), (46, 46))):
            if (int(t * 2) + i) % 3:
                out.append((x + round(math.sin(t / 2 + i * 2) * 2), y + round(math.cos(t / 3 + i)), "ponto_aceso"))
    for x in range(8, 44):                        # pílula do horário com borda e sombra
        for y in range(49, 62):
            if not ((x in (8, 43)) and (y in (49, 61))):
                borda = x in (8, 43) or y in (49, 61)
                out.append((x, y, "moldura" if borda else "pill"))
    out += [(x, 62, "sombra") for x in range(10, 43)]
    out += moldura_pixels() + minuto_pixels(p)
    return out


def cena_pixels(agora: float, ciclo: float = 60.0, noite: bool | None = None,
                timer: tuple[float, float] | None = None, cronometro: float | None = None):
    """Lista final de (x, y, cor) em ordem de desenho, para o instante `agora` (timestamp).
    `timer` = (inicio, duracao): contagem regressiva. `cronometro` = segundos decorridos."""
    tm = time.localtime(agora)
    if noite is None:
        noite = eh_noite(tm.tm_hour)
    if timer:
        inicio, dur = timer
        p, t = min(1.0, max(0.0, (agora - inicio) / dur)), 99.0
        texto = texto_restante(dur - (agora - inicio))
        pontos = p >= 1.0 or int(agora) % 2 == 0
    elif cronometro is not None:
        decorrido = max(0.0, cronometro)
        p, t = (decorrido % 60.0) / 60.0, 99.0
        texto = texto_restante(math.floor(decorrido))
        pontos = int(decorrido) % 2 == 0
    else:
        p, t = progresso(agora, ciclo)
        texto, pontos = time.strftime("%H:%M", tm), int(agora) % 2 == 0
    px = cenario_pixels(agora, p, noite)
    if t < FLIP_S:                                # virando: desenha o estado anterior (tudo embaixo) espelhando
        s = math.cos(math.pi * t / FLIP_S)
        px += virar(ampulheta_pixels(1.0, t, fluxo=False), s)
    else:
        px += ampulheta_pixels(p, agora)
    px += tucano_pixels(agora, noite)
    px += texto_pixels(texto, dois_pontos=pontos)
    return px


def agrupar(pixels):
    """Junta pixels vizinhos da mesma cor na mesma linha em retângulos (x, y, w, cor): bem menos itens no Canvas.
    Ordem de desenho preservada: quem vem depois cobre quem veio antes."""
    mapa: dict[tuple[int, int], str] = {}
    ordem: list[tuple[int, int]] = []
    for x, y, c in pixels:
        if 0 <= x < W and 0 <= y < H:
            if (x, y) not in mapa:
                ordem.append((x, y))
            mapa[(x, y)] = c
    por_linha: dict[int, list[tuple[int, str]]] = {}
    for x, y in ordem:
        por_linha.setdefault(y, []).append((x, mapa[(x, y)]))
    saida = []
    for y, itens in sorted(por_linha.items()):
        itens.sort()
        i = 0
        while i < len(itens):
            x, c = itens[i]
            j = i
            while j + 1 < len(itens) and itens[j + 1][1] == c and itens[j + 1][0] == itens[j][0] + 1:
                j += 1
            saida.append((x, y, itens[j][0] - x + 1, c))
            i = j + 1
    return saida


# ── painel de botões (pixel art, mesma cara da cena) ──────────────────────────
PAINEL_H = 55                      # altura do painel em unidades
LETRAS = {                         # fonte 3x5 dos botões (linhas separadas por espaço)
    "A": "010 101 111 101 101", "C": "011 100 100 100 011", "E": "111 100 110 100 111",
    "H": "101 101 111 101 101", "I": "111 010 010 010 111", "M": "101 111 111 101 101",
    "N": "110 101 101 101 101", "O": "010 101 101 101 010", "P": "110 101 110 100 100",
    "R": "110 101 110 101 101", "S": "011 100 010 001 110", "T": "111 010 010 010 010",
    "U": "101 101 101 101 111", "Z": "111 001 010 100 111",
    "0": "111 101 101 101 111", "1": "010 110 010 010 111", "2": "111 001 111 100 111",
    "5": "111 100 111 001 111", "6": "111 100 111 101 111",
}


def botoes_layout(largura: int, modo: str, duracao: float, pausado: bool):
    """[(nome, x, y, w, h, texto, ativo, habilitado)] em unidades do painel."""
    def fileira(y, h, itens, vao=3):
        util = largura - 8 - vao * (len(itens) - 1)
        for i, (nome, texto, ativo, ok) in enumerate(itens):
            x0, x1 = util * i // len(itens), util * (i + 1) // len(itens)
            yield nome, 4 + x0 + vao * i, y, x1 - x0, h, texto, ativo, ok

    relogio = modo != "hora"
    return [
        *fileira(3, 14, [("hora", "HORA", modo == "hora", True),
                         ("cronometro", "CRONÔMETRO", modo == "cronometro", True)]),
        *fileira(20, 14, [(f"timer{m * 60}", f"{m} MIN", modo == "timer" and duracao == m * 60, True)
                          for m in (5, 10, 25, 60)]),
        *fileira(37, 14, [("pausar", "CONTINUAR" if pausado else "PAUSAR", pausado, relogio),
                          ("zerar", "ZERAR", False, relogio)]),
    ]


def rotulo_pixels(texto: str, x: int, y: int, cor: str):
    """Pixels do rótulo; 'Ô' ganha o acento em cima do O."""
    out = []
    for ch in texto:
        if ch == " ":
            x += 2
            continue
        if ch == "Ô":
            out += [(x + 1, y - 3, cor), (x, y - 2, cor), (x + 2, y - 2, cor)]
            ch = "O"
        for j, linha in enumerate(LETRAS[ch].split()):
            out += [(x + i, y + j, cor) for i, bit in enumerate(linha) if bit == "1"]
        x += 4
    return out


def botao_pixels(botao, sobre: bool = False):
    """Um botão com cantos cortados, sombra embaixo (afunda quando ativo) e rótulo centrado."""
    _nome, x, y, w, h, texto, ativo, ok = botao
    if ativo:
        fundo, borda, letra = "ponto_aceso", "sombra", "bg"
    elif not ok:
        fundo, borda, letra = "bg", "pill", "apagado"
    else:
        fundo, borda, letra = "realce" if sobre else "pill", "moldura", "texto"
    y += 1 if ativo else 0
    alt = h - 2
    out = []
    for j in range(alt):
        for i in range(w):
            canto_x, canto_y = min(i, w - 1 - i), min(j, alt - 1 - j)
            if canto_x + canto_y < 1:
                continue
            na_borda = canto_x == 0 or canto_y == 0 or canto_x + canto_y == 1
            out.append((x + i, y + j, borda if na_borda else fundo))
    if ok and not ativo:
        out += [(x + i, y + alt, "moldura") for i in range(1, w - 1)]
    largura = sum(2 if c == " " else 4 for c in texto) - 1
    return out + rotulo_pixels(texto, x + (w - largura) // 2, y + (alt - 5) // 2, letra)


# ── janela (Tk) ───────────────────────────────────────────────────────────────
def rodar(rapido: bool = False, sem_borda: bool = False, pos: str | None = None,
          ciclo: float | None = None, timer: float | None = None) -> int:
    import tkinter as tk
    esc = int(os.environ.get("JRELOGIO_ESCALA", "5") or 5)
    ciclo = ciclo or (10.0 if rapido else 60.0)
    atualizar_tema()
    root = tk.Tk()
    root.title("JRelogio")
    root.configure(bg=CORES["bg"])
    root.resizable(True, True)
    root.minsize(220, 330)
    root.geometry(f"{W * esc}x{H * esc + PAINEL_H * max(1, esc * 2 // 5)}")
    cv = tk.Canvas(root, width=W * esc, height=H * esc, bg=CORES["bg"], highlightthickness=0, bd=0)
    cv.pack(fill="both", expand=True)

    estado = {
        "modo": "timer" if timer else "hora",       # hora | cronometro | timer
        "duracao": float(timer or 25 * 60),
        "inicio": time.time(),
        "pausado_em": None,
        "acumulado": 0.0,
        "avisado": False,
    }
    dim = {"largura_px": W * esc, "altura_px": H * esc, "u": max(1, esc * 2 // 5)}
    painel = tk.Canvas(root, width=W * esc, height=PAINEL_H * dim["u"], bg=CORES["bg"],
                       highlightthickness=0, bd=0)
    painel.pack(fill="x")
    sobre = {"nome": None}

    def escala_cena():
        return max(1.0, min(dim["largura_px"] / W, dim["altura_px"] / H))

    def origem_cena():
        esc_cena = escala_cena()
        return ((dim["largura_px"] - W * esc_cena) / 2,
                (dim["altura_px"] - H * esc_cena) / 2, esc_cena)

    def decorrido(agora=None):
        agora = time.time() if agora is None else agora
        fim = estado["pausado_em"] or agora
        return estado["acumulado"] + max(0.0, fim - estado["inicio"])

    def layout():
        return botoes_layout(max(80, dim["largura_px"] // dim["u"]), estado["modo"], estado["duracao"], bool(estado["pausado_em"]))

    def pintar_botoes():
        painel.configure(bg=CORES["bg"])
        painel.delete("all")
        for botao in layout():
            pixels = {(x, y): c for x, y, c in botao_pixels(botao, sobre["nome"] == botao[0])}
            linhas = sorted(pixels, key=lambda xy: (xy[1], xy[0]))
            u = dim["u"]
            for x, y in linhas:
                painel.create_rectangle(x * u, y * u, (x + 1) * u, (y + 1) * u,
                                        fill=CORES[pixels[x, y]], outline="")

    def alvo(e):
        for nome, x, y, w, h, _texto, _ativo, ok in layout():
            if ok and x * dim["u"] <= e.x < (x + w) * dim["u"] and y * dim["u"] <= e.y < (y + h) * dim["u"]:
                return nome
        return None

    def mover(e):
        nome = alvo(e) if e else None
        if nome != sobre["nome"]:
            sobre["nome"] = nome
            painel.configure(cursor="hand2" if nome else "")
            pintar_botoes()

    def clicar(e):
        nome = alvo(e)
        if nome in ("hora", "cronometro"):
            escolher(nome)
        elif nome == "pausar":
            pausar()
        elif nome == "zerar":
            zerar()
        elif nome:
            escolher("timer", float(nome.removeprefix("timer")))

    painel.bind("<Motion>", mover)
    painel.bind("<Leave>", lambda _e: mover(None))
    painel.bind("<Button-1>", clicar)

    def escolher(modo, duracao=None):
        estado["modo"] = modo
        if duracao:
            estado["duracao"] = float(duracao)
        estado["inicio"] = time.time()
        estado["acumulado"] = 0.0
        estado["pausado_em"] = None
        estado["avisado"] = False
        pintar_botoes()

    def pausar():
        if estado["modo"] == "hora":
            return
        if estado["pausado_em"]:
            estado["inicio"] = time.time()
            estado["pausado_em"] = None
        else:
            estado["acumulado"] = decorrido()
            estado["pausado_em"] = time.time()
        pintar_botoes()

    def zerar():
        escolher(estado["modo"], estado["duracao"] if estado["modo"] == "timer" else None)

    pintar_botoes()

    def redimensionar(e):
        if e.widget is not root:
            return
        largura_px = max(220, e.width)
        altura_total = max(330, e.height)
        altura_painel = max(82, min(190, round(altura_total * 0.24)))
        novo_u = max(1, round(altura_painel / PAINEL_H))
        mudou = (largura_px != dim["largura_px"] or
                 altura_total - altura_painel != dim["altura_px"] or novo_u != dim["u"])
        dim["largura_px"] = largura_px
        dim["altura_px"] = altura_total - altura_painel
        dim["u"] = novo_u
        painel.configure(height=PAINEL_H * novo_u)
        if mudou:
            pintar_botoes()

    root.bind("<Configure>", redimensionar)

    if sem_borda:
        root.overrideredirect(True)
        if pos:
            try:
                x, y = (int(v) for v in pos.split(","))
                root.geometry(f"+{x}+{y}")
            except ValueError:
                pass
    root.bind("<Escape>", lambda _e: root.destroy())
    root.bind("q", lambda _e: root.destroy())
    root.bind("h", lambda _e: escolher("hora"))
    root.bind("c", lambda _e: escolher("cronometro"))
    root.bind("<space>", lambda _e: pausar())

    def avisar():
        try:
            raiz = _raiz_jdev()
            if raiz and raiz not in sys.path:
                sys.path.insert(0, raiz)
            import jcore.jhello as jhello
            jhello.notificar("Tempo! ⏳", "a areia acabou", 8000)
        except Exception:
            pass

    def quadro():
        try:
            agora = time.time()
            if atualizar_tema():
                root.configure(bg=CORES["bg"])
                cv.configure(bg=CORES["bg"])
                pintar_botoes()
            cv.delete("all")
            modo = estado["modo"]
            tempo = decorrido(agora)
            timer_arg = None
            crono_arg = None
            if modo == "timer":
                timer_arg = (agora - tempo, estado["duracao"])
                if tempo >= estado["duracao"] and not estado["avisado"]:
                    estado["avisado"] = True
                    avisar()
            elif modo == "cronometro":
                crono_arg = tempo
            ox, oy, esc_cena = origem_cena()
            for x, y, w, c in agrupar(cena_pixels(agora, ciclo, timer=timer_arg, cronometro=crono_arg)):
                cv.create_rectangle(ox + x * esc_cena, oy + y * esc_cena,
                                    ox + (x + w) * esc_cena, oy + (y + 1) * esc_cena,
                                    fill=CORES[c], outline="")
            virando = modo == "hora" and progresso(agora, ciclo)[1] < FLIP_S
            root.after(50 if virando else 150, quadro)
        except tk.TclError:
            return
    quadro()
    root.mainloop()
    return 0


# ── terminal tela cheia ───────────────────────────────────────────────────────
def _rgb(cor: str):
    return tuple(int(cor[i:i + 2], 16) for i in (1, 3, 5))


def _ansi(cor: str, fundo: bool = False) -> str:
    r, g, b = _rgb(cor)
    return f"\x1b[{48 if fundo else 38};2;{r};{g};{b}m"


def _quadro_terminal(pixels, cols: int, rows: int, botoes_texto: str) -> str:
    """Desenha a cena com meio-bloco truecolor, centrada e responsiva ao terminal."""
    mapa = {(x, y): c for x, y, c in pixels}
    linhas_cena = max(10, rows - 5)
    escala = min(cols / W, (linhas_cena * 2) / H)
    largura_saida = max(1, int(W * escala))
    altura_saida = max(2, int(H * escala))
    margem = max(0, (cols - largura_saida) // 2)
    topo = max(0, (linhas_cena - (altura_saida + 1) // 2) // 2)
    partes = ["\x1b[H"]
    partes.append("\n" * topo)
    for yy in range(0, altura_saida, 2):
        linha = [" " * margem]
        ultima = None
        for xx in range(largura_saida):
            x = min(W - 1, int(xx / escala))
            y1 = min(H - 1, int(yy / escala))
            y2 = min(H - 1, int((yy + 1) / escala))
            c1 = CORES[mapa.get((x, y1), "bg")]
            c2 = CORES[mapa.get((x, y2), "bg")]
            chave = (c1, c2)
            if chave != ultima:
                linha.append(_ansi(c1) + _ansi(c2, fundo=True))
                ultima = chave
            linha.append("▀")
        linha.append("\x1b[0m")
        partes.append("".join(linha))
    partes.append("")
    partes.append(botoes_texto[:cols].center(cols))
    partes.append("h hora · c cronômetro · espaço pausar · z zerar · 1-4 timer · q sair"[:cols].center(cols))
    return "\n".join(partes)


def rodar_terminal(rapido: bool = False, ciclo: float | None = None, timer: float | None = None) -> int:
    """JRelógio em tela cheia no terminal, com os mesmos modos e botões por teclado."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("jrelogio: --terminal precisa de um terminal de verdade", file=sys.stderr)
        return 2
    import termios
    import tty
    ciclo = ciclo or (10.0 if rapido else 60.0)
    atualizar_tema()
    estado = {"modo": "timer" if timer else "hora", "duracao": float(timer or 25 * 60),
              "inicio": time.time(), "pausado_em": None, "acumulado": 0.0, "avisado": False}

    def decorrido(agora=None):
        agora = time.time() if agora is None else agora
        fim = estado["pausado_em"] or agora
        return estado["acumulado"] + max(0.0, fim - estado["inicio"])

    def escolher(modo, duracao=None):
        estado.update(modo=modo, inicio=time.time(), acumulado=0.0, pausado_em=None, avisado=False)
        if duracao:
            estado["duracao"] = float(duracao)

    def pausar():
        if estado["modo"] == "hora":
            return
        if estado["pausado_em"]:
            estado["inicio"] = time.time(); estado["pausado_em"] = None
        else:
            estado["acumulado"] = decorrido(); estado["pausado_em"] = time.time()

    fd = sys.stdin.fileno()
    antigo = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J")
        while True:
            atualizar_tema()
            agora = time.time()
            tempo = decorrido(agora)
            timer_arg = (agora - tempo, estado["duracao"]) if estado["modo"] == "timer" else None
            crono_arg = tempo if estado["modo"] == "cronometro" else None
            if estado["modo"] == "timer" and tempo >= estado["duracao"] and not estado["avisado"]:
                estado["avisado"] = True
                sys.stdout.write("\a")
            cols, rows = shutil.get_terminal_size((80, 24))
            ativo = estado["modo"]
            botoes = (f"[{'●' if ativo == 'hora' else '○'} hora] "
                      f"[{'●' if ativo == 'cronometro' else '○'} cronômetro] "
                      f"[{'continuar' if estado['pausado_em'] else 'pausar'}] [zerar] "
                      f"[5] [10] [25] [60] min")
            quadro = _quadro_terminal(cena_pixels(agora, ciclo, timer=timer_arg, cronometro=crono_arg),
                                      cols, rows, botoes)
            sys.stdout.write(quadro + "\x1b[J")
            sys.stdout.flush()
            prontos, _, _ = select.select([sys.stdin], [], [], 0.15)
            if not prontos:
                continue
            tecla = os.read(fd, 1).decode(errors="ignore")
            if tecla in ("q", "\x1b", "\x03"):
                break
            elif tecla == "h":
                escolher("hora")
            elif tecla == "c":
                escolher("cronometro")
            elif tecla == " ":
                pausar()
            elif tecla == "z":
                escolher(estado["modo"], estado["duracao"] if estado["modo"] == "timer" else None)
            elif tecla in "1234":
                escolher("timer", (5, 10, 25, 60)[int(tecla) - 1] * 60)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, antigo)
        sys.stdout.write("\x1b[0m\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    pos = None
    if "--pos" in argv:
        i = argv.index("--pos")
        pos = argv[i + 1] if i + 1 < len(argv) else None
    def valor(flag):
        if flag in argv:
            i = argv.index(flag)
            return parse_duracao(argv[i + 1]) if i + 1 < len(argv) else None
        return None
    try:
        if "--terminal" in argv or "--tty" in argv:
            return rodar_terminal("--rapido" in argv, valor("--ciclo"), valor("--timer"))
        return rodar("--rapido" in argv, "--sem-borda" in argv, pos, valor("--ciclo"), valor("--timer"))
    except ValueError as exc:
        print(f"jrelogio: duração inválida ({exc}). Exemplos: 90, 45s, 5m, 1h30m, 1:30", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(f"jrelogio: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    random.seed()
    sys.exit(main())
