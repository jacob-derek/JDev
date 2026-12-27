#!/usr/bin/env python3
"""JRelógio — tucano, ampulheta e tempo, na janela ou no terminal.

    python3 tools/jrelogio.py                 janela com botões
    python3 tools/jrelogio.py --terminal      tela cheia no terminal
    python3 tools/jrelogio.py --timer 25m     abre no timer de 25 minutos
    python3 tools/jrelogio.py --rapido        ampulheta vira a cada 10 segundos

Terminal: h hora · c cronômetro · t timer · espaço pausar/continuar ·
          z zerar · 1/2/3/4 timer de 5/10/25/60 min · q sair

A cena é a mesma pixel art nos dois lugares: funções puras geram os pixels,
a janela amplia com vizinho mais próximo e o terminal usa meio-bloco truecolor.
As cores do cenário seguem o jtheme ativo; o tucano mantém as cores dele.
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
    "bg": "#f4f9e9", "pill": "#e2efc9", "texto": "#3b5d3a",
    "f1": "#6fbf5a", "f2": "#3f9a4a", "f3": "#a5d96b", "vine": "#4f9f55",
    "madeira": "#a8723b", "madeira2": "#7d5128",
    "vidro": "#b9e3f2", "borda": "#7fc4de", "areia": "#f2c14e", "areia2": "#e0a232",
    "K": "#2b2b33", "W": "#fbf7ee", "Y": "#ffd23f", "O": "#ff8c2a", "R": "#e0443a",
    "B": "#4aa8d8", "P": "#15151a", "F": "#f08a24", "zz": "#7fa9c9",
}

CORES = dict(CORES_BASE)
_TEMA_ATUAL = None


def _raiz_jdev():
    aqui = os.path.dirname(os.path.abspath(__file__))
    for cand in (aqui, os.path.dirname(aqui), os.path.expanduser("~/JDev")):
        if os.path.isfile(os.path.join(cand, "jcore", "jtheme.py")):
            return cand
    return None


def cores_do_tema(t: dict) -> dict:
    claro = bool(t.get("light"))
    return {
        **CORES_BASE,
        "bg": t["bg"] if claro else t["bg_deep"],
        "pill": t["bg_hover"] if claro else t["bg_alt"],
        "texto": t["fg_bright"],
        "borda": t["cyan"],
    }


def atualizar_tema() -> bool:
    """Relê o jtheme; True quando a paleta muda."""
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
        CORES = cores_do_tema(tema)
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


def cenario_pixels(t: float):
    """Fundo selva: folhas no topo (balançam de leve), cipó à esquerda, galho do tucano, pílula do horário."""
    out = []
    bal = int(t / 1.3) % 2
    for x in range(0, 14):                        # folhagem esquerda
        for y in range(0, 5):
            if x + y * 2 < 20 and (x * 3 + y) % 7 != 0:
                out.append((x, y, "f2" if (x + y) % 3 else "f1"))
    for x in range(36, 52):                       # folhagem direita
        for y in range(0, 4):
            if (51 - x) + y * 2 < 20 and (x + y * 5) % 6 != 0:
                out.append((x, y, "f2" if (x + y) % 3 else "f3"))
    for y in range(5, 32):                        # cipó
        out.append((2 + (1 if (y // 7) % 2 else 0), y, "vine"))
        if y % 6 == 2:
            out += [(4 + bal, y, "f1"), (5 + bal, y, "f3"), (4 + bal, y + 1, "f2")]
    for x in range(30, 52):                       # galho
        out += [(x, 41, "madeira"), (x, 42, "madeira2")]
    out += [(47 + bal, 38, "f1"), (48 + bal, 38, "f3"), (49, 39, "f2"), (48, 40, "f1"), (49, 40, "f3")]
    for x in range(8, 44):                        # pílula do horário
        for y in range(49, 62):
            if not ((x in (8, 43)) and (y in (49, 61))):
                out.append((x, y, "pill"))
    return out


def cena_pixels(agora: float, ciclo: float = 60.0, noite: bool | None = None,
                timer: tuple[float, float] | None = None, cronometro: float | None = None):
    """Lista final de (x, y, cor) em ordem de desenho, para o instante `agora` (timestamp).
    `timer` = (inicio, duracao): contagem regressiva. `cronometro`: segundos decorridos."""
    tm = time.localtime(agora)
    if noite is None:
        noite = eh_noite(tm.tm_hour)
    if timer:
        inicio, dur = timer
        p, t = min(1.0, max(0.0, (agora - inicio) / dur)), 99.0
        texto = texto_restante(dur - (agora - inicio))
        pontos = p >= 1.0 or int(agora) % 2 == 0
    elif cronometro is not None:
        p, t = (cronometro % 60.0) / 60.0, 99.0
        texto = texto_restante(cronometro)
        pontos = int(cronometro) % 2 == 0
    else:
        p, t = progresso(agora, ciclo)
        texto, pontos = time.strftime("%H:%M", tm), int(agora) % 2 == 0
    px = cenario_pixels(agora)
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


# ── estado compartilhado (janela e terminal usam o mesmo relógio) ───────────
class Estado:
    def __init__(self, timer: float | None = None):
        self.modo = "timer" if timer else "hora"      # hora | cronometro | timer
        self.duracao = float(timer or 25 * 60)
        self.inicio = time.time()
        self.acumulado = 0.0
        self.pausado_em: float | None = None
        self.avisado = False

    def decorrido(self, agora: float | None = None) -> float:
        agora = time.time() if agora is None else agora
        fim = self.pausado_em or agora
        return self.acumulado + max(0.0, fim - self.inicio)

    def escolher(self, modo: str, duracao: float | None = None):
        self.modo = modo
        if duracao:
            self.duracao = float(duracao)
        self.inicio = time.time()
        self.acumulado = 0.0
        self.pausado_em = None
        self.avisado = False

    def pausar(self):
        if self.modo == "hora":
            return
        if self.pausado_em:
            self.inicio = time.time()
            self.pausado_em = None
        else:
            self.acumulado = self.decorrido()
            self.pausado_em = time.time()

    def zerar(self):
        self.escolher(self.modo, self.duracao if self.modo == "timer" else None)

    def cena(self, agora: float, ciclo: float):
        tempo = self.decorrido(agora)
        if self.modo == "timer":
            return cena_pixels(agora, ciclo, timer=(agora - tempo, self.duracao))
        if self.modo == "cronometro":
            return cena_pixels(agora, ciclo, cronometro=tempo)
        return cena_pixels(agora, ciclo)

    def terminou(self, agora: float | None = None) -> bool:
        return self.modo == "timer" and self.decorrido(agora) >= self.duracao


def _avisar():
    try:
        raiz = _raiz_jdev()
        if raiz and raiz not in sys.path:
            sys.path.insert(0, raiz)
        import jcore.jhello as jhello
        jhello.notificar("Tempo! ⏳", "a areia acabou", 8000)
    except Exception:
        pass


# ── painel pixel art (mesma grade da cena) ───────────────────────────────────
PAINEL_H = 30
LARGURA_TOTAL = 76
ALTURA_TOTAL = H + PAINEL_H
LETRAS = {
    "A": "010 101 111 101 101", "C": "011 100 100 100 011", "E": "111 100 110 100 111",
    "G": "011 100 101 101 011", "H": "101 101 111 101 101", "I": "111 010 010 010 111",
    "M": "101 111 101 101 101", "N": "110 101 101 101 101", "O": "010 101 101 101 010",
    "P": "110 101 110 100 100", "R": "110 101 110 101 101", "S": "011 100 010 001 110",
    "T": "111 010 010 010 010", "U": "101 101 101 101 111", "Z": "111 001 010 100 111",
    "0": "111 101 101 101 111", "1": "010 110 010 010 111", "2": "111 001 111 100 111",
    "5": "111 100 111 001 111", "6": "111 100 111 101 111",
}


def botoes(estado: Estado):
    """[(nome, x, y, w, h, rótulo, ativo, habilitado)] em pixels lógicos."""
    relogio = estado.modo != "hora"
    return [
        ("hora", 2, H + 2, 23, 8, "HORA", estado.modo == "hora", True),
        ("cronometro", 27, H + 2, 23, 8, "CRONO", estado.modo == "cronometro", True),
        ("timer", 52, H + 2, 22, 8, "TIMER", estado.modo == "timer", True),
        ("timer5", 2, H + 11, 17, 8, "5M", estado.modo == "timer" and estado.duracao == 300, True),
        ("timer10", 20, H + 11, 17, 8, "10M", estado.modo == "timer" and estado.duracao == 600, True),
        ("timer25", 38, H + 11, 17, 8, "25M", estado.modo == "timer" and estado.duracao == 1500, True),
        ("timer60", 56, H + 11, 18, 8, "60M", estado.modo == "timer" and estado.duracao == 3600, True),
        ("pausar", 2, H + 20, 36, 8, "SEGUE" if estado.pausado_em else "PAUSAR",
         bool(estado.pausado_em), relogio),
        ("zerar", 39, H + 20, 35, 8, "ZERAR", False, relogio),
    ]


def _rotulo(texto, x, y, cor):
    out = []
    for ch in texto:
        for j, linha in enumerate(LETRAS[ch].split()):
            out += [(x + i, y + j, cor) for i, bit in enumerate(linha) if bit == "1"]
        x += 4
    return out


def painel_pixels(estado: Estado, foco: str | None = None):
    out = []
    for nome, x, y, w, h, texto, ativo, ok in botoes(estado):
        if ativo:
            fundo, borda, letra = "areia", "madeira2", "K"
        elif not ok:
            fundo, borda, letra = "bg", "pill", "zz"
        elif nome == foco:
            fundo, borda, letra = "f3", "f2", "texto"
        else:
            fundo, borda, letra = "pill", "f2", "texto"
        for j in range(h):
            for i in range(w):
                if (i, j) in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
                    continue
                cor = borda if i in (0, w - 1) or j in (0, h - 1) else fundo
                out.append((x + i, y + j, cor))
        largura = len(texto) * 4 - 1
        out += _rotulo(texto, x + (w - largura) // 2, y + 1, letra)
    return out


def ativar(estado: Estado, nome: str):
    if nome in ("hora", "cronometro", "timer"):
        estado.escolher(nome)
    elif nome.startswith("timer") and nome != "timer":
        estado.escolher("timer", int(nome[5:]) * 60)
    elif nome == "pausar":
        estado.pausar()
    elif nome == "zerar":
        estado.zerar()


# ── janela (Tk): uma imagem só, cena + painel ────────────────────────────────
def rodar(rapido: bool = False, sem_borda: bool = False, pos: str | None = None,
          ciclo: float | None = None, timer: float | None = None) -> int:
    import tkinter as tk

    ciclo = ciclo or (10.0 if rapido else 60.0)
    atualizar_tema()
    estado = Estado(timer)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if not str(exc).startswith(("no display name", "couldn't connect to display")):
            raise
        print("jrelogio: sem interface gráfica (DISPLAY ausente ou inacessível). Use --terminal.",
              file=sys.stderr)
        return 3
    root.title("JRelógio")
    root.minsize(304, 376)
    root.geometry("456x564")
    root.configure(bg=CORES["bg"])
    base = tk.PhotoImage(width=LARGURA_TOTAL, height=ALTURA_TOTAL)
    label = tk.Label(root, image=base, bg=CORES["bg"], bd=0, highlightthickness=0)
    label.pack(fill="both", expand=True)
    vista = {"zoom": 0, "foto": None, "ultimo": None, "job": None, "foco": None}

    def aplicar_zoom():
        vista["job"] = None
        zoom = max(1, min(max(LARGURA_TOTAL, label.winfo_width()) // LARGURA_TOTAL,
                          max(ALTURA_TOTAL, label.winfo_height()) // ALTURA_TOTAL))
        if zoom != vista["zoom"]:
            vista["zoom"] = zoom
            vista["foto"] = base.zoom(zoom, zoom)
            label.configure(image=vista["foto"])

    def agendar_zoom(_e=None):
        if vista["job"]:
            root.after_cancel(vista["job"])
        vista["job"] = root.after(90, aplicar_zoom)

    def desenhar(force=False):
        agora = time.time()
        if atualizar_tema():
            root.configure(bg=CORES["bg"])
            label.configure(bg=CORES["bg"])
            force = True
        if estado.terminou(agora) and not estado.avisado:
            estado.avisado = True
            root.bell()
            _avisar()
        pixels = [(x + 12, y, c) for x, y, c in estado.cena(agora, ciclo)] + painel_pixels(estado, vista["foco"])
        mapa = {(x, y): c for x, y, c in pixels}
        assinatura = tuple(mapa.get((x, y), "bg")
                           for y in range(ALTURA_TOTAL) for x in range(LARGURA_TOTAL))
        if force or assinatura != vista["ultimo"]:
            vista["ultimo"] = assinatura
            linhas = ["{" + " ".join(CORES[mapa.get((x, y), "bg")] for x in range(LARGURA_TOTAL)) + "}"
                      for y in range(ALTURA_TOTAL)]
            base.put(" ".join(linhas))
            if vista["zoom"]:
                vista["foto"] = base.zoom(vista["zoom"], vista["zoom"])
                label.configure(image=vista["foto"])

    def botao_em(e):
        if not vista["zoom"]:
            return None
        # A imagem fica centrada no label.
        ox = (label.winfo_width() - LARGURA_TOTAL * vista["zoom"]) // 2
        oy = (label.winfo_height() - ALTURA_TOTAL * vista["zoom"]) // 2
        x, y = (e.x - ox) // vista["zoom"], (e.y - oy) // vista["zoom"]
        for nome, bx, by, bw, bh, _t, _a, ok in botoes(estado):
            if ok and bx <= x < bx + bw and by <= y < by + bh:
                return nome
        return None

    def mover(e):
        nome = botao_em(e)
        if nome != vista["foco"]:
            vista["foco"] = nome
            label.configure(cursor="hand2" if nome else "")
            desenhar(force=True)

    def clicar(e):
        nome = botao_em(e)
        if nome:
            ativar(estado, nome)
            desenhar(force=True)

    label.bind("<Configure>", agendar_zoom)
    label.bind("<Motion>", mover)
    label.bind("<Leave>", lambda _e: mover(type("E", (), {"x": -999, "y": -999})()))
    label.bind("<Button-1>", clicar)

    def quadro():
        try:
            desenhar()
            virando = estado.modo == "hora" and progresso(time.time(), ciclo)[1] < FLIP_S
            root.after(60 if virando else 200, quadro)
        except tk.TclError:
            return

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
    for tecla, nome in (("h", "hora"), ("c", "cronometro"), ("t", "timer"),
                        ("z", "zerar")):
        root.bind(tecla, lambda _e, n=nome: (ativar(estado, n), desenhar(force=True)))
    root.bind("<space>", lambda _e: (ativar(estado, "pausar"), desenhar(force=True)))
    for i, minutos in enumerate((5, 10, 25, 60), 1):
        root.bind(str(i), lambda _e, m=minutos: (ativar(estado, f"timer{m}"),
                                                 desenhar(force=True)))
    root.update_idletasks()
    aplicar_zoom()
    desenhar(force=True)
    quadro()
    root.mainloop()
    return 0


# ── terminal: grade exata, 1 pixel = 1 coluna, 2 pixels = 1 linha ───────────
def _rgb(cor: str):
    return tuple(int(cor[i:i + 2], 16) for i in (1, 3, 5))


def _ansi(cor: str, fundo: bool = False) -> str:
    r, g, b = _rgb(cor)
    return f"\x1b[{48 if fundo else 38};2;{r};{g};{b}m"


def _linhas_terminal(pixels, cols: int, rows: int, estado: Estado, foco: str) -> list[str]:
    if cols < W + 2 or rows < H // 2 + 9:
        return [
            "JRelógio precisa de um terminal um pouco maior.".center(cols),
            f"Agora: {cols}x{rows} · ideal: pelo menos {W + 2}x{H // 2 + 9}".center(cols),
            "q sai".center(cols),
        ]
    mapa = {(x, y): c for x, y, c in pixels}
    margem = (cols - W) // 2
    linhas = []
    for y in range(0, H, 2):
        partes = [" " * margem]
        ultima = None
        for x in range(W):
            c1 = CORES[mapa.get((x, y), "bg")]
            c2 = CORES[mapa.get((x, y + 1), "bg")]
            if (c1, c2) != ultima:
                partes.append(_ansi(c1) + _ansi(c2, fundo=True))
                ultima = (c1, c2)
            partes.append("▀")
        partes.append("\x1b[0m")
        linhas.append("".join(partes))

    def caixa(nome, texto):
        ativo = any(b[0] == nome and b[6] for b in botoes(estado))
        if nome == foco:
            return f"\x1b[7m[{texto}]\x1b[0m"
        return f"[{'●' if ativo else '○'} {texto}]" if nome in ("hora", "cronometro", "timer") else f"[{texto}]"

    linhas.append("")
    linhas.append(" ".join([
        caixa("hora", "hora"), caixa("cronometro", "cronômetro"), caixa("timer", "timer"),
    ]).center(cols + 18))  # compensa os códigos ANSI na centralização
    linhas.append(" ".join([
        caixa("timer5", "5m"), caixa("timer10", "10m"),
        caixa("timer25", "25m"), caixa("timer60", "60m"),
        caixa("pausar", "segue" if estado.pausado_em else "pausar"),
        caixa("zerar", "zerar"),
    ]).center(cols + 12))
    linhas.append("←→↑↓ escolher · Enter apertar · h/c/t · espaço · z · 1-4 · q sair"[:cols].center(cols))
    return linhas


def rodar_terminal(rapido: bool = False, ciclo: float | None = None,
                   timer: float | None = None) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("jrelogio: --terminal precisa de um terminal de verdade", file=sys.stderr)
        return 2
    import termios
    import tty

    ciclo = ciclo or (10.0 if rapido else 60.0)
    atualizar_tema()
    estado = Estado(timer)
    nomes = [b[0] for b in botoes(estado)]
    foco_i = 0
    fd = sys.stdin.fileno()
    antigo = termios.tcgetattr(fd)
    anteriores: list[str] = []
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J")
        while True:
            atualizar_tema()
            agora = time.time()
            if estado.terminou(agora) and not estado.avisado:
                estado.avisado = True
                sys.stdout.write("\a")
                _avisar()
            cols, rows = shutil.get_terminal_size((80, 24))
            linhas = _linhas_terminal(estado.cena(agora, ciclo), cols, rows,
                                      estado, nomes[foco_i])
            saida = []
            for i, linha in enumerate(linhas):
                if i >= len(anteriores) or anteriores[i] != linha:
                    saida.append(f"\x1b[{i + 1};1H{linha}\x1b[K")
            if len(anteriores) > len(linhas):
                saida.append(f"\x1b[{len(linhas) + 1};1H\x1b[J")
            if saida:
                sys.stdout.write("".join(saida))
                sys.stdout.flush()
            anteriores = linhas
            prontos, _, _ = select.select([sys.stdin], [], [], 0.2)
            if not prontos:
                continue
            dados = os.read(fd, 32).decode(errors="ignore")
            if dados in ("q", "\x03"):
                break
            elif dados == "\x1b":
                break
            elif dados in ("\x1b[C", "\x1b[B", "\t"):
                foco_i = (foco_i + 1) % len(nomes)
            elif dados in ("\x1b[D", "\x1b[A"):
                foco_i = (foco_i - 1) % len(nomes)
            elif dados in ("\r", "\n"):
                ativar(estado, nomes[foco_i])
            elif dados == "h":
                estado.escolher("hora")
            elif dados == "c":
                estado.escolher("cronometro")
            elif dados == "t":
                estado.escolher("timer")
            elif dados == " ":
                estado.pausar()
            elif dados == "z":
                estado.zerar()
            elif dados in "1234":
                estado.escolher("timer", (5, 10, 25, 60)[int(dados) - 1] * 60)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, antigo)
        sys.stdout.write("\x1b[0m\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
    return 0


AJUDA = """uso: jrelogio [--terminal] [--timer 25m] [--ciclo 5m] [--rapido]
              [--sem-borda] [--pos X,Y]

Janela com botões ou terminal em tela cheia, com o mesmo tucano pixel art.
Terminal: h hora · c cronômetro · t timer · espaço pausar · z zerar ·
          1/2/3/4 timer de 5/10/25/60 min · q sair
"""


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "-h" in argv or "--help" in argv:
        print(AJUDA)
        return 0
    conhecidas = {"--terminal", "--tty", "--rapido", "--sem-borda",
                  "--timer", "--ciclo", "--pos"}
    valores = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg not in conhecidas:
            print(f"jrelogio: opção desconhecida: {arg} (veja jrelogio --help)", file=sys.stderr)
            return 2
        if arg in ("--timer", "--ciclo", "--pos"):
            if i + 1 >= len(argv):
                print(f"jrelogio: {arg} precisa de um valor", file=sys.stderr)
                return 2
            valores[arg] = argv[i + 1]
            i += 2
        else:
            valores[arg] = True
            i += 1
    try:
        ciclo = parse_duracao(valores["--ciclo"]) if "--ciclo" in valores else None
        timer = parse_duracao(valores["--timer"]) if "--timer" in valores else None
        if "--terminal" in valores or "--tty" in valores:
            return rodar_terminal(bool(valores.get("--rapido")), ciclo, timer)
        return rodar(bool(valores.get("--rapido")), bool(valores.get("--sem-borda")),
                     valores.get("--pos"), ciclo, timer)
    except ValueError as exc:
        print(f"jrelogio: duração inválida ({exc}). Exemplos: 90, 45s, 5m, 1h30m, 1:30",
              file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    random.seed()
    sys.exit(main())
