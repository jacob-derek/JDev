#!/usr/bin/env python3
"""JMemo - notinhas adesivas que moram na área de trabalho do JDev.

Uso:
    python3 tools/JMemo.py          abre as notinhas salvas (ou cria uma)
    python3 tools/JMemo.py nova     cria uma notinha nova

Cada notinha fica no fundo, voando sobre a área de trabalho, até tu
matares ela no x. Arrasta pela barrinha de cima, escreve clicando no
papel. Texto e posição salvam sozinhos em
~/.local/share/jdev/jmemo.json (ou $XDG_DATA_HOME/jdev/jmemo.json)
e voltam no mesmo lugar na próxima sessão.

A cara segue o JRun animado: pixel art de cores fortes de NES puxadas
da paleta do jtheme, cantos em degrau e entrada suave.
"""
from __future__ import annotations

import colorsys
import json
import os
import sys
import time
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    from jcore import jtheme
    TEMA = jtheme.THEMES[jtheme.escolhido()]
except Exception:
    TEMA = {}

PAPEL_TEMA = bool(TEMA.get("light"))
BG = TEMA.get("bg", "#1a1b26")
FUNDO = TEMA.get("bg_alt", "#fff3b0")
BORDA = TEMA.get("line2", "#e0c96a")
TINTA = TEMA.get("fg_bright", "#4a3b2a")
SUAVE = TEMA.get("dim", "#8a7a5a")
ACENTO = TEMA.get("focus", "#b04a67")
QUADRO = 16

_FLOR = ("..#..", ".###.", "##o##", ".###.", "..#..")
_X = ("#...#", ".#.#.", "..#..", ".#.#.", "#...#")


def _rgb(cor):
    return tuple(int(cor[i:i + 2], 16) for i in (1, 3, 5))


def _misturar(a, b, t):
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(_rgb(a), _rgb(b)))


def _viva(cor):
    """Puxa a cor do tema para o lado do NES. Cinza e papel não mudam."""
    r, g, b = (v / 255 for v in _rgb(cor))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if PAPEL_TEMA or s < 0.12:
        return cor
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, s * 1.3), min(1.0, v * 1.04))
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def _pix(cv, x1, y1, x2, y2, p=4, **kw):
    """Caixa com cantos em degrau de um 'pixel', igual ao JRun."""
    return cv.create_polygon(
        x1 + p, y1, x2 - p, y1, x2 - p, y1 + p, x2, y1 + p, x2, y2 - p,
        x2 - p, y2 - p, x2 - p, y2, x1 + p, y2, x1 + p, y2 - p, x1, y2 - p,
        x1, y1 + p, x1 + p, y1 + p, **kw)


def caminho_dados() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "jdev" / "jmemo.json"


def carregar() -> list[dict]:
    try:
        dados = json.loads(caminho_dados().read_text(encoding="utf-8"))
        return dados if isinstance(dados, list) else []
    except Exception:
        return []


def salvar(notas: list[dict]) -> None:
    destino = caminho_dados()
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(notas, ensure_ascii=False, indent=1), encoding="utf-8")


class Notinha:
    def __init__(self, raiz: tk.Tk, registro: dict, ao_mudar):
        self.registro = registro
        self.ao_mudar = ao_mudar
        self.largura = int(registro.get("largura", 250))
        self.altura = int(registro.get("altura", 210))
        self.x = int(registro.get("x", 120))
        self.y = int(registro.get("y", 120))

        self.janela = tk.Toplevel(raiz)
        self.janela.title("jmemo")
        try:
            self.janela.attributes("-type", "utility")
        except tk.TclError:
            pass
        self.janela.overrideredirect(True)
        self.x, self.y = self._limitar(self.x, self.y)
        self.janela.configure(bg=BG)
        self.janela.geometry(f"{self.largura}x{self.altura}+{self.x}+{self.y + 14}")
        self.janela.attributes("-topmost", False)

        self.cv = tk.Canvas(self.janela, width=self.largura, height=self.altura,
                            bg=BG, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        acento = _viva(ACENTO)
        claro = _misturar(acento, "#ffffff", 0.45)
        escuro = _misturar(acento, BG, 0.45)
        _pix(self.cv, 0, 0, self.largura, self.altura, fill=FUNDO, outline="")
        _pix(self.cv, 0, 0, self.largura, 30, fill=acento, outline="")
        if not PAPEL_TEMA:
            self.cv.create_rectangle(4, 0, self.largura - 4, 3, fill=claro, outline="")
            self.cv.create_rectangle(4, self.altura - 3, self.largura - 4,
                                     self.altura, fill=escuro, outline="")
        self._desenhar_pixel(_FLOR, 10, 8, "#ffffff", acento)
        self._desenhar_pixel(_X, self.largura - 26, 8, "#ffffff", acento)
        self.cv.create_text(34, 15, anchor="w", text="notinha",
                            fill="#ffffff", font=("DejaVu Sans", 10, "bold"))

        self.texto = tk.Text(
            self.janela, bg=FUNDO, fg=TINTA, insertbackground=_viva(ACENTO),
            relief="flat", wrap="word", padx=10, pady=8,
            font=("DejaVu Sans", 11), undo=True, highlightthickness=0,
        )
        self.texto.place(x=6, y=36, width=self.largura - 12, height=self.altura - 44)
        self.texto.insert("1.0", registro.get("texto", ""))
        self.texto.bind("<KeyRelease>", lambda _e: self.guardar())
        self.texto.bind("<FocusOut>", lambda _e: self.guardar())

        self._arrasto = None
        self.cv.bind("<Button-1>", self._clique)
        self.cv.bind("<B1-Motion>", self._arrastar)
        self.cv.bind("<ButtonRelease-1>", lambda _e: self.guardar())
        # No papel, clique normal é pra escrever: só o Super arrasta.
        self.texto.bind("<Button-1>", self._clique_papel)
        self.texto.bind("<B1-Motion>", self._arrastar_papel)
        self.texto.bind("<ButtonRelease-1>", lambda _e: self.guardar(), add="+")
        self.janela.lower()
        self._entrar()

    def _desenhar_pixel(self, linhas, ox, oy, cor, centro):
        for j, linha in enumerate(linhas):
            for i, c in enumerate(linha):
                if c == "#":
                    self.cv.create_rectangle(ox + i * 3, oy + j * 3,
                                             ox + i * 3 + 3, oy + j * 3 + 3,
                                             fill=cor, outline="")
                elif c == "o":
                    self.cv.create_rectangle(ox + i * 3, oy + j * 3,
                                             ox + i * 3 + 3, oy + j * 3 + 3,
                                             fill="#ffd66e", outline="")

    def _entrar(self):
        inicio = time.monotonic()

        def passo():
            t = min(1.0, (time.monotonic() - inicio) / 0.22)
            suave = 1 - (1 - t) ** 3
            self.janela.geometry(f"+{self.x}+{round(self.y + 14 * (1 - suave))}")
            if t < 1:
                self.janela.after(QUADRO, passo)
            else:
                self.guardar()

        passo()

    def _limitar(self, x, y):
        """A notinha nunca sai do monitor: fica inteira dentro da tela."""
        tela_w = self.janela.winfo_screenwidth()
        tela_h = self.janela.winfo_screenheight()
        return (min(max(0, x), max(0, tela_w - self.largura)),
                min(max(0, y), max(0, tela_h - self.altura)))

    def _clique(self, evento):
        na_barra = evento.widget is self.cv and evento.y <= 30
        if na_barra and evento.x >= self.largura - 34:
            self.matar()
            return
        # Super (mod) arrasta de qualquer lugar da notinha; sem mod, só pela barra.
        if na_barra or (evento.state & 0x40):
            self._arrasto = (evento.x_root - self.janela.winfo_x(),
                             evento.y_root - self.janela.winfo_y())
        else:
            self._arrasto = None

    def _clique_papel(self, evento):
        self.janela.focus_force()
        self.texto.focus_set()
        if evento.state & 0x40:
            self._arrasto = (evento.x_root - self.janela.winfo_x(),
                             evento.y_root - self.janela.winfo_y())
            return "break"
        self._arrasto = None

    def _arrastar_papel(self, evento):
        if self._arrasto:
            self._arrastar(evento)
            return "break"

    def _arrastar(self, evento):
        if not self._arrasto:
            return
        dx, dy = self._arrasto
        self.x, self.y = self._limitar(evento.x_root - dx, evento.y_root - dy)
        self.janela.geometry(f"+{self.x}+{self.y}")

    def guardar(self):
        self.registro.update(
            texto=self.texto.get("1.0", "end-1c"),
            x=self.janela.winfo_x(), y=self.janela.winfo_y(),
            largura=self.largura, altura=self.altura,
        )
        self.ao_mudar()

    def matar(self):
        self.registro["morta"] = True
        self.ao_mudar()
        self.janela.destroy()


def main() -> int:
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__)
        return 0
    registros = carregar()
    if "nova" in sys.argv[1:] or not registros:
        registros.append({"texto": "", "x": 140 + 28 * len(registros),
                          "y": 140 + 28 * len(registros),
                          "largura": 250, "altura": 210})
    raiz = tk.Tk()
    raiz.withdraw()

    def ao_mudar():
        salvar([r for r in registros if not r.get("morta")])

    for registro in registros:
        Notinha(raiz, registro, ao_mudar)
    ao_mudar()
    raiz.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
