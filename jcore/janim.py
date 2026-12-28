#!/usr/bin/env python3
"""janim - animações curtas e cores "NES" para a JBar e o painel central (só biblioteca padrão).

JBAR_ANIM=0 desliga o movimento (as cores continuam).
"""
import colorsys
import os
import time

QUADRO = 16      # ms; o relógio de animação só roda enquanto há algo se mexendo


def _rgb(cor):
    return tuple(int(cor[i:i + 2], 16) for i in (1, 3, 5))


def misturar(a, b, t):
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(_rgb(a), _rgb(b)))


def viva(cor, claro=False):
    """Puxa a cor do tema para o lado do NES (mais saturada). Cinza e tema de papel não mudam."""
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in _rgb(cor)))
    if claro or s < 0.12:
        return cor
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, s * 1.3), min(1.0, v * 1.04))
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


class Animador:
    """Transições com um único `after`; parado, não gasta nada."""

    def __init__(self, widget):
        self.widget, self.ativas, self.id = widget, {}, None
        self.visto = 0.0      # hora do último quadro
        self.ligado = os.environ.get("JBAR_ANIM", "1").strip() != "0"

    def ir(self, chave, ms, passo, atraso=0, fim=None):
        """passo(t), t de 0 a 1 suavizado. A mesma chave substitui a animação anterior."""
        if not self.ligado:
            self.ativas.pop(chave, None)
            passo(1.0)
            if fim:
                fim()
            return
        self.ativas[chave] = (time.monotonic() + atraso / 1000, ms / 1000, passo, fim)
        passo(0.0)
        if self.id is None:
            self.visto = time.monotonic()
            self.id = self.widget.after(QUADRO, self._quadro)

    def _quadro(self):
        self.id = None
        agora = time.monotonic()
        sobra = agora - self.visto - 0.034      # o laço engasgou: as animações esperam, não pulam
        self.visto = agora
        if sobra > 0:
            self.ativas = {k: (i + sobra, d, p, f) for k, (i, d, p, f) in self.ativas.items()}
        for chave, item in list(self.ativas.items()):
            if self.ativas.get(chave) is not item:
                continue
            ini, dur, passo, fim = item
            t = min(1.0, max(0.0, (agora - ini) / dur))
            try:
                passo(1 - (1 - t) ** 3)
            except Exception:          # item sumiu no meio do caminho: encerra essa animação
                t, fim = 1.0, None
            if t >= 1 and self.ativas.get(chave) is item:
                del self.ativas[chave]
                if fim:
                    fim()
        if self.ativas and self.id is None:
            self.id = self.widget.after(QUADRO, self._quadro)

    def parar(self):
        self.ativas.clear()
        if self.id is not None:
            try:
                self.widget.after_cancel(self.id)
            except Exception:
                pass
            self.id = None
