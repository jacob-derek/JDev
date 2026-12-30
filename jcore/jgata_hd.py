"""Gatinha detalhada (48x40, 1 px de tela por pixel), desenhada por formas. Sem Tk.
Modelo: a escaminha da foto (olho âmbar, sobrancelhas claras, peito creme, uma patinha creme)."""
from __future__ import annotations

import math
from functools import lru_cache

from jcore import jcatsprite as jcat

LARG, ALT = 48, 40
# estado -> (quadros no ciclo, quadros por segundo)
ANIM = {"anda": (8, 14), "senta": (16, 7), "dorme": (8, 3), "pega": (8, 12)}
CORES = {"o": "#0d0b0c", "p": "#241e1f", "g": "#463b39", "m": "#7a5236", "k": "#b9813f",
         "c": "#d9c29c", "w": "#f1e8d8", "y": "#e8a921", "Y": "#ffd866", "W": "#ffffff", "n": "#8a5a5c",
         "r": "#b57b74", "Z": "#7dcfff", "S": "#8fd8ff", "H": "#e0566a"}


def _ruido(x: int, y: int) -> int:
    """Manchas fixas de 2x2 px, para o pelo não "ferver" entre os quadros."""
    return ((x // 2) * 73856093 ^ ((y + x // 3) // 2) * 19349663) % 100


class Tela:
    def __init__(self, larg):
        self.larg, self.p = larg, {}

    def ponto(self, x, y, cor):
        x, y = round(x), round(y)
        if 0 <= x < self.larg and 0 <= y < ALT:
            self.p[x, y] = cor

    def elipse(self, cx, cy, rx, ry, cor=None):
        """cor=None pinta pelo malhado de escaminha."""
        for y in range(int(cy - ry), int(cy + ry) + 2):
            for x in range(int(cx - rx), int(cx + rx) + 2):
                if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1:
                    n = _ruido(x, y)
                    self.ponto(x, y, cor or ("k" if n < 8 else "m" if n < 22 else "g" if n < 45 else "p"))

    def contorno(self):
        borda = {(x + dx, y + dy) for x, y in self.p for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))}
        for x, y in borda - set(self.p):
            self.ponto(x, y, "o")


# redondinha no dia a dia, feliz no carinho, bolinha no colo
OLHOS = {"redondo": (".....", ".yyy.", "yooWy", "yooyy", ".yyy."),
         "feliz": (".....", ".....", ".yyy.", "y...y", "....."),
         "bolinha": (".....", ".mmm.", ".oWo.", ".ooo.", ".....")}


def _cabeca(t, cx, cy, fechado=False, olhos="redondo"):
    for lado in (-1, 1):                                   # orelhas grandes
        for i in range(10):
            meio = cx + lado * (9 - i * .12)
            for x in range(round(meio - i * .45), round(meio + i * .45) + 1):
                t.ponto(x, cy - 16 + i, "p")
            if i > 3:
                for x in range(round(meio - i * .22), round(meio + i * .22) + 1):
                    t.ponto(x, cy - 16 + i, "r" if i < 7 else "m")
    t.elipse(cx, cy, 11.5, 9.5)
    t.elipse(cx, cy + 3, 5, 4.5, "p")                      # focinho escuro
    for lado in (-1, 1):
        ox = cx + lado * 5
        t.elipse(ox - lado, cy - 5, 2.4, 1.1, "c")         # sobrancelha clara
        if fechado:
            for d in range(-2, 3):
                t.ponto(ox + d, cy + (abs(d) < 2), "c")
        else:
            for dy, linha in enumerate(OLHOS[olhos]):
                for dx, c in enumerate(linha):
                    if c != ".":
                        t.ponto(ox - 2 + dx, cy - 2 + dy, c)
        for i in range(5):                                 # bigodes
            t.ponto(cx + lado * (7 + i), cy + 4 + i // 3, "c")
    for x, y, c in ((-1, 3, "n"), (0, 3, "n"), (1, 3, "n"), (0, 4, "n"), (-1, 5, "o"), (1, 5, "o")):
        t.ponto(cx + x, cy + y, c)


def _rabo(t, x, y, passos):
    for i, (dx, dy) in enumerate(passos):
        x, y = x + dx, y + dy
        t.elipse(x, y, 3 - i * .08, 2.6, "m" if i % 4 == 3 else "g")


def _pata(t, x, y, cor="p"):
    t.elipse(x, y, 3.2, 2.2, cor)
    t.ponto(x - 1, y + 1, "o")
    t.ponto(x + 1, y + 1, "o")


@lru_cache(maxsize=None)
def quadro(estado: str, i: int, gorda: bool = False, feliz: bool = False) -> dict:
    """{(x, y): letra} do quadro i do ciclo, olhando para a direita."""
    g = 6 if gorda else 0
    t, m = Tela(LARG + g), g // 2
    a = 2 * math.pi * i / ANIM[estado][0]
    onda, onda2 = math.sin(a), math.cos(a)
    if estado == "senta":
        _rabo(t, 32 + g, 34, [(2, 1), (2, 0), (2, -1), (1, -2), (0, -2), (onda, -2), (onda * 1.3, -2)])
        t.elipse(24 + m, 28, 11 + m, 10 + .3 * onda2)
        t.elipse(24 + m, 25, 5 + m * .7, 6, "c")
        t.elipse(24 + m, 24, 3 + m * .5, 4, "w")
        _pata(t, 19, 36)
        _pata(t, 29 + g, 36, "c")
        _cabeca(t, 24 + m, 16, i == 12 and not feliz, "feliz" if feliz else "redondo")
    elif estado == "anda":
        sobe = round(abs(onda))                            # o corpo balança no passo
        _rabo(t, 9, 27 - sobe, [(-2, -1), (-1, -2), (-1, -2), (0, -2), (.5 + onda, -2), (1 + onda * .5, -2)])
        patas = ((13, 0, "p"), (33 + g, math.pi, "p"), (18, math.pi, "g"), (37 + g, 0, "c"))
        for base, fase, cor in patas:
            x = base + 3.5 * math.cos(a + fase)
            ergue = max(0.0, -math.sin(a + fase)) * 2.5    # só levanta na volta
            t.elipse(x, 33 - ergue, 2.4, 4.5, "p")
            _pata(t, x + 1, 37 - ergue, cor)
        t.elipse(21 + m, 27 + m // 2 - sobe, 13 + m, 7.5 + m)
        t.elipse(31 + g, 29 - sobe, 4, 4.5, "c")
        _cabeca(t, 33 + g, 18 - sobe, olhos="feliz" if feliz else "redondo")
    elif estado == "dorme":
        folego = (1 - onda2) / 2                           # respiração lenta
        t.elipse(21 + m, 31 - folego, 17 + m, 7.5 + m * .6 + folego)
        _rabo(t, 5, 33, [(1, 2), (3, 1), (3, 0), (3, 0), (3, 0), (3, -1)])
        _cabeca(t, 33 + g, 27 - round(folego * .6), fechado=True)
        sobe = i * 6 // ANIM[estado][0]
        for x, y, lado in ((40 + g + sobe // 3, 11 - sobe, 4), (45 + g, 6 - sobe, 3)):
            for d in range(lado):
                t.ponto(x - lado + d, y, "Z")
                t.ponto(x - d - 1, y + d, "Z")
                t.ponto(x - lado + d, y + lado - 1, "Z")
    else:                                                  # pega (no colo)
        _rabo(t, 30 + g, 27, [(2, 1), (2, 2), (onda, 2), (onda * 1.5, 2), (0, 1)])
        t.elipse(24 + m, 26, 8 + m, 10)
        t.elipse(24 + m, 24, 4 + m * .6, 6, "c")
        for x, cor in ((19 + onda * 1.5, "p"), (29 + g - onda * 1.5, "c")):
            t.elipse(x, 33, 2.4, 4.5, "p")
            _pata(t, x, 37, cor)
        _cabeca(t, 24 + m, 16, olhos="bolinha")
    t.contorno()
    return t.p


class GataHD(jcat.Gato):
    escala = 1
    fase, _ciclo = 0.0, "senta"

    def passo(self, dt, x_min, x_max, escala=1, tocando=False):
        super().passo(dt, x_min, x_max, escala, tocando)
        self.animar_ciclo(dt)

    def animar(self, dt):                                  # no colo ou caindo
        super().animar(dt)
        self.animar_ciclo(dt)

    def animar_ciclo(self, dt):
        if self.estado != self._ciclo:
            self.fase, self._ciclo = 0.0, self.estado
        n, fps = ANIM[self.estado]
        ritmo = 2 if self.agitada else 1
        self.fase = (self.fase + max(0.0, min(dt, 0.5)) * fps * ritmo) % n

    @property
    def indice(self) -> int:
        return int(self.fase) % ANIM[self.estado][0]

    @property
    def largura(self) -> int:
        return LARG + (6 if self.gorda else 0)

    def pixels(self) -> list[tuple[int, int, str]]:
        larg = self.largura
        p = dict(quadro(self.estado, self.indice, bool(self.gorda), self.t_coracao > 0))
        if self.quente:
            for x, fase in ((larg - 6, 0.0), (larg - 42, 0.6)):
                y = 2 + int((self.t_suor + fase) % 1.2 * 12)
                for dx, dy in ((0, 0), (0, 1), (-1, 2), (0, 2), (1, 2), (-1, 3), (0, 3), (1, 3), (0, 4)):
                    p[x + dx, y + dy] = "S"
        if self.t_coracao > 0 and self.estado != "dorme":
            for y, linha in enumerate((".H.H.", "HHHHH", "HHHHH", ".HHH.", "..H..")):
                for x, ch in enumerate(linha):
                    if ch == "H":
                        p[larg - 7 + x, y] = "H"
        return [(x if self.dir > 0 else larg - 1 - x, y, c) for (x, y), c in p.items()]


def faixas(pixels) -> list[tuple[int, int, int, str]]:
    """Junta pixels vizinhos de mesma cor: (x, y, comprimento, letra)."""
    out: list = []
    for x, y, c in sorted(pixels, key=lambda p: (p[1], p[0])):
        if out and out[-1][1] == y and out[-1][3] == c and out[-1][0] + out[-1][2] == x:
            out[-1] = (out[-1][0], y, out[-1][2] + 1, c)
        else:
            out.append((x, y, 1, c))
    return out
