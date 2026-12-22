#!/usr/bin/env python3
"""
JDock — dock em L no canto inferior esquerdo.

  [1]
  [2]                 ← para cima: workspaces (pontinho = tem janela)
  [3]      gatinha
  [▦][>_][📁][</>]    ← para o lado: programas registrados no jbus

Parado, é só o botão do canto (JRun) com o número do workspace atual. Encostar o mouse abre o L
na diagonal; tirar o mouse encolhe. Clique no canto: JRun. Clique num programa: foca o terminal
dele. Clique na gatinha: carinho. Some enquanto a janela ativa estiver em tela cheia.

Roda sozinho:  python3 jcore/JDock.py [--sempre-visivel] [--sem-gato]
"""
import argparse
import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

# ── tema (jtheme ao lado; sem ele, Tokyo Night embutido, igual ao JRun) ──
_EMBUTIDO = dict(bg_deep="#13141c", bg="#1a1b26", bg_alt="#1f2335", bg_hover="#2a2f45",
                 fg_bright="#c0caf5", fg="#a9b1d6", dim="#565f89", focus="#b04a67",
                 on_accent="#fbe9ef", red="#f7768e", green="#9ece6a", yellow="#e0af68",
                 blue="#7aa2f7", cyan="#7dcfff", purple="#bb9af7", border_idle="#292e42")
TEMA = dict(_EMBUTIDO)


def carregar_tema() -> bool:
    """Relê o jtheme; True se alguma cor mudou. Tema quebrado mantém as cores atuais."""
    global TEMA
    try:
        raiz = AQUI.parent
        sys.path.insert(0, str(raiz)) if str(raiz) not in sys.path else None
        import importlib
        import jcore.jtheme as jtheme
        os.environ.pop("JTHEME", None)          # na recarga vale o arquivo do tema, como na JBar
        importlib.reload(jtheme)
        novo = {k: jtheme.T.get(k, v) for k, v in _EMBUTIDO.items()}
    except Exception as exc:
        print(f"JDock: tema não recarregado ({exc!r})", file=sys.stderr)
        return False
    mudou = novo != TEMA
    TEMA = novo
    return mudou


def _tema_mtime():
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    try:
        return os.stat(Path(base) / "jdev" / "theme").st_mtime_ns
    except OSError:
        return None


try:
    import jcore.jcatsprite as jcat
except ImportError:
    jcat = None

try:
    import jcore.jipc as jipc
except ImportError:
    jipc = None

try:
    import jcore.jrandr as jrandr
except ImportError:
    jrandr = None

C = 56                      # célula (largura dos braços do L)
MAX_PROGRAMAS = 8
ATRASO_FECHAR = 0.7
VISUAL = {"jcode": ("codigo", "blue"), "jfiles": ("pasta", "yellow"), "jshell": ("term", "green"),
          "jplayer": ("musica", "red"), "jbrowser": ("globo", "cyan"), "jsprites": ("sprite", "purple")}


# ── contas sem X (testáveis) ──
def pai_de(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status") as f:
            return next((int(l.split()[1]) for l in f if l.startswith("PPid:")), 0)
    except (OSError, ValueError, IndexError):
        return 0


def janela_do_programa(prog, janelas, pai=pai_de):
    """wid do terminal que hospeda o programa: WINDOWID, senão sobe a árvore de processos até achar
    um dono de janela (_NET_WM_PID). janelas = {wid: (pid, workspace)}."""
    try:
        wid = int(prog.get("windowid") or 0)
    except ValueError:
        wid = 0
    por_pid = {p: w for w, (p, _) in janelas.items() if p}
    pid = int(prog.get("pid") or 0)
    for _ in range(12):
        if pid <= 1:
            break
        if pid in por_pid:
            return por_pid[pid]
        pid = pai(pid)
    return wid if wid in janelas else None     # WINDOWID herdado pode ser velho: fica por último


def retangulos(progresso: float, n_ws: int, n_prog: int, altura: int):
    """Os dois braços do L (x0, y0, x1, y1); o canto é comum aos dois."""
    alto = C + round(progresso * n_ws * C)
    largo = C + round(progresso * n_prog * C)
    return (0, altura - alto, C, altura), (0, altura - C, largo, altura)


def celula_em(x, y, rets, altura):
    """("canto", 0) | ("ws", i) | ("prog", i) | None."""
    cima, lado = rets
    if 0 <= x < C and altura - C <= y < altura:
        return "canto", 0
    if cima[0] <= x < cima[2] and cima[1] <= y < altura - C:
        andar = int((altura - C - y - 1) // C)             # 0 = logo acima do canto
        n = (altura - C - cima[1]) // C
        return ("ws", int(n - 1 - andar)) if andar < n else None   # 1 fica no alto, como numa lista
    if C <= x < lado[2] and lado[1] <= y < altura:
        i = int((x - C) // C)
        return ("prog", i) if i < (lado[2] - C) // C else None
    return None


def faixas(x0, y0, x1, y1, r=18):
    """Retângulo arredondado como lista de retângulos, para a extensão SHAPE."""
    saida = [(x0, y0 + r, x1 - x0, y1 - y0 - 2 * r)]
    for i in range(r):
        rec = r - int((r * r - (r - i - .5) ** 2) ** .5)
        saida += [(x0 + rec, y0 + i, x1 - x0 - 2 * rec, 1), (x0 + rec, y1 - i - 1, x1 - x0 - 2 * rec, 1)]
    return [f for f in saida if f[2] > 0 and f[3] > 0]


def suavizar(t: float) -> float:
    """Easing de saída cúbico, preso entre 0 e 1."""
    t = max(0.0, min(1.0, float(t)))
    return 1 - (1 - t) ** 3


def monitor_primario(saida: str):
    """(x, y, w, h) do primário na saída de `xrandr --listmonitors`; sem primário, o primeiro."""
    monitores = []
    for linha in (saida or "").splitlines():
        m = re.search(r"(\+\*?|\*)\S*\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", linha)
        if m:
            marca, w, h, x, y = m.groups()
            monitores.append(("*" in marca, (int(x), int(y), int(w), int(h))))
    if not monitores:
        return None
    return next((rect for primario, rect in monitores if primario), monitores[0][1])


def unir(programas, janelas, pai=pai_de):
    """Une programas do jbus e janelas conhecidas sem duplicar a mesma janela.

    Devolve [(ícone, nome, workspace, wid)]. JRun fica fora: ele já é o canto do dock.
    """
    itens, usados = [], set()
    simples = {wid: (dados[0], dados[1]) for wid, dados in janelas.items()}
    for prog in programas or []:
        nome = str(prog.get("name") or "").lower()
        if nome == "jrun":
            continue
        wid = janela_do_programa(prog, simples, pai)
        if wid is not None and wid not in usados:
            usados.add(wid)
            itens.append((VISUAL.get(nome, ("generico", "fg"))[0], nome, simples[wid][1], wid))
    for wid, dados in janelas.items():
        if wid in usados or len(dados) < 3:
            continue
        texto = f"{dados[2]} {dados[3] if len(dados) > 3 else ''}".lower()
        nome = next((n for n in (*VISUAL, "jterm") if n in texto), None)
        if nome == "jterm":
            nome = "jshell"
        if nome:
            usados.add(wid)
            itens.append((VISUAL[nome][0], nome, dados[1], wid))
    return itens


# ── X11 (uma conexão só; sem python-xlib o dock mostra o canto e os programas, sem foco) ──
class X11:
    def __init__(self):
        self._atoms, self._randr_base, self._barra, self._barra_t = set(), None, None, 0.0
        try:
            from Xlib import X, display, protocol
            self.X, self.protocol = X, protocol
            self.d = display.Display()
            self.raiz = self.d.screen().root
            self.d.set_error_handler(lambda *a: None)    # janela que sumiu no meio não é erro
        except Exception:
            self.d = None

    def prop(self, janela, nome):
        try:
            p = janela.get_full_property(self.d.intern_atom(nome), 0)
            return list(p.value) if p is not None else []
        except Exception:
            return []

    def estado(self):
        """(ws atual, total, {wid: (pid, ws)}, tela_cheia, fim da área útil ou None)."""
        if not self.d:
            return 0, 4, {}, False, None
        atual = (self.prop(self.raiz, "_NET_CURRENT_DESKTOP") or [0])[0]
        total = (self.prop(self.raiz, "_NET_NUMBER_OF_DESKTOPS") or [4])[0]
        janelas, cheia = {}, False
        ativa = (self.prop(self.raiz, "_NET_ACTIVE_WINDOW") or [0])[0]
        for wid in self.prop(self.raiz, "_NET_CLIENT_LIST"):
            w = self.d.create_resource_object("window", wid)
            janelas[int(wid)] = ((self.prop(w, "_NET_WM_PID") or [0])[0],
                                 (self.prop(w, "_NET_WM_DESKTOP") or [atual])[0])
            if wid == ativa:
                cheia = self.d.intern_atom("_NET_WM_STATE_FULLSCREEN") in self.prop(w, "_NET_WM_STATE")
        area = self.prop(self.raiz, "_NET_WORKAREA")
        return int(atual), max(1, min(int(total), 9)), janelas, cheia, (area[1] + area[3]) if len(area) >= 4 else None

    def _mensagem(self, janela, nome, dados):
        ev = self.protocol.event.ClientMessage(window=janela, client_type=self.d.intern_atom(nome),
                                               data=(32, dados))
        self.raiz.send_event(ev, event_mask=self.X.SubstructureRedirectMask | self.X.SubstructureNotifyMask)
        self.d.flush()

    def ir_para(self, ws):
        if self.d:
            self._mensagem(self.raiz, "_NET_CURRENT_DESKTOP", [int(ws), 0, 0, 0, 0])

    def focar(self, wid, ws):
        if self.d:
            self.ir_para(ws)
            self._mensagem(self.d.create_resource_object("window", wid), "_NET_ACTIVE_WINDOW",
                           [2, 0, 0, 0, 0])

    def topo_de(self, wid) -> int:
        """O invólucro que o Tk cria em volta da janela (filho direto da raiz): é ele que se recorta."""
        try:
            w = self.d.create_resource_object("window", wid)
            while True:
                pai = w.query_tree().parent
                if not pai or pai.id == self.raiz.id:
                    return w.id
                w = pai
        except Exception:
            return wid

    def escutar(self):
        """Assina os avisos da raiz (propriedades EWMH + RandR): o estado só é relido quando algo muda."""
        if not self.d:
            return
        try:
            self.raiz.change_attributes(event_mask=self.X.PropertyChangeMask)
            self._atoms = {self.d.intern_atom(n) for n in (
                "_NET_CURRENT_DESKTOP", "_NET_NUMBER_OF_DESKTOPS", "_NET_CLIENT_LIST",
                "_NET_ACTIVE_WINDOW", "_NET_WORKAREA")}
            if jrandr and self.d.has_extension("RANDR"):
                self._randr_base = self.d.query_extension("RANDR").first_event
                self.raiz.xrandr_select_input(jrandr.EVENTOS)
            self.d.flush()
        except Exception as exc:
            print(f"JDock: sem eventos da raiz ({exc!r}); só a releitura periódica", file=sys.stderr)

    def mudou(self):
        """(estado_mudou, monitor_mudou). Só esvazia a fila de eventos (sem ir ao servidor)."""
        if not self.d:
            return False, False
        estado = monitor = False
        try:
            while self.d.pending_events():
                ev = self.d.next_event()
                if ev.type == self.X.PropertyNotify and ev.atom in self._atoms:
                    estado = True
                elif self._randr_base is not None and ev.type in (self._randr_base, self._randr_base + 1):
                    monitor = True
        except Exception:
            estado = True
        return estado, monitor

    def monitor_primario(self):
        """(x, y, w, h) do monitor primário do RandR (sem primário, o mais à esquerda), ou None."""
        if not (self.d and jrandr and self._randr_base is not None):
            return None
        dados = jrandr.monitores(self.d, self.raiz)
        return (dados[1] or min(dados[0])) if dados and dados[0] else None

    def topo_da_barra(self):
        """y do alto da JBar, se ela estiver na tela (ela não reserva espaço no _NET_WORKAREA).
        O id da janela fica em cache: varrer a árvore inteira da raiz a cada consulta era caro."""
        try:
            if self._barra is None and time.monotonic() - self._barra_t > 5.0:
                self._barra_t = time.monotonic()
                for w in self.raiz.query_tree().children:
                    if any((f.get_wm_name() or "") == "JBar" for f in [w, *w.query_tree().children]):
                        self._barra = w
                        break
            if self._barra is not None and self._barra.get_attributes().map_state == self.X.IsViewable:
                return self._barra.get_geometry().y
        except Exception:
            self._barra = None
        return None

    def recortar(self, wid, rets) -> bool:
        """Dá à janela o formato de L: fora dele não desenha nem rouba clique."""
        if not self.d:
            return False
        try:
            from Xlib.ext import shape
            self.d.create_resource_object("window", wid).shape_rectangles(
                shape.SO.Set, shape.SK.Bounding, self.X.Unsorted, 0, 0, rets)
            self.d.flush()
            return True
        except Exception as exc:
            print(f"JDock: sem SHAPE ({exc!r}); a janela fica retangular", file=sys.stderr)
            return False


def monitor_sob_ponteiro(root):
    """(x, y, largura, altura) do monitor do mouse; None se não der (mesmo truque do JRun)."""
    try:
        px, py = root.winfo_pointerxy()
        saida = subprocess.run(["xrandr", "--listmonitors"], capture_output=True,
                               text=True, timeout=0.6).stdout
    except (OSError, subprocess.SubprocessError, tk.TclError):
        return None
    for linha in saida.splitlines():
        m = re.search(r"(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", linha)
        if m:
            w, h, x, y = (int(v) for v in m.groups())
            if x <= px < x + w and y <= py < y + h:
                return (x, y, w, h)
    return None


def _rr(cv, x0, y0, x1, y1, r, **kw):
    """Retângulo arredondado no canvas (o Tk não tem um pronto)."""
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


def desenhar_icone(cv, kind, cx, cy, s, cor):
    w = max(3, round(s / 13))
    if kind == "term":
        _rr(cv, cx - s * .38, cy - s * .31, cx + s * .38, cy + s * .31, s * .13,
            outline=cor, width=w, fill="")
        cv.create_line(cx - s * .20, cy - s * .13, cx - s * .05, cy, cx - s * .20, cy + s * .13,
                       fill=cor, width=w, capstyle="round", joinstyle="round")
        cv.create_line(cx + s * .03, cy + s * .15, cx + s * .21, cy + s * .15,
                       fill=cor, width=w, capstyle="round")
    elif kind == "pasta":
        _rr(cv, cx - s * .38, cy - s * .34, cx - s * .02, cy - s * .14, s * .07, fill=cor, outline="")
        _rr(cv, cx - s * .40, cy - s * .24, cx + s * .40, cy + s * .32, s * .09, fill=cor, outline="")
    elif kind == "codigo":
        cv.create_line(cx - s * .10, cy - s * .25, cx - s * .31, cy, cx - s * .10, cy + s * .25,
                       fill=cor, width=w, capstyle="round", joinstyle="round")
        cv.create_line(cx + s * .10, cy - s * .25, cx + s * .31, cy, cx + s * .10, cy + s * .25,
                       fill=cor, width=w, capstyle="round", joinstyle="round")
        cv.create_line(cx + s * .07, cy - s * .29, cx - s * .07, cy + s * .29,
                       fill=cor, width=w, capstyle="round")
    elif kind == "globo":
        cv.create_oval(cx - s * .33, cy - s * .33, cx + s * .33, cy + s * .33, outline=cor, width=w)
        cv.create_oval(cx - s * .15, cy - s * .33, cx + s * .15, cy + s * .33, outline=cor, width=w - 1)
        cv.create_line(cx - s * .33, cy, cx + s * .33, cy, fill=cor, width=w - 1)
    elif kind == "sprite":
        px = s * .18
        for gx, gy in [(0, -1), (-1, 0), (0, 0), (1, 0), (0, 1), (-1, 1), (1, 1)]:
            _rr(cv, cx + gx * px - px * .42, cy + gy * px - px * .42,
                cx + gx * px + px * .42, cy + gy * px + px * .42, 3, fill=cor, outline="")
    elif kind == "musica":
        cv.create_oval(cx - s * .31, cy + s * .07, cx - s * .02, cy + s * .35, fill=cor, outline="")
        cv.create_oval(cx + s * .07, cy + s * .01, cx + s * .36, cy + s * .29, fill=cor, outline="")
        cv.create_line(cx - s * .04, cy + s * .19, cx - s * .04, cy - s * .28, fill=cor, width=w)
        cv.create_line(cx + s * .34, cy + s * .13, cx + s * .34, cy - s * .34, fill=cor, width=w)
        cv.create_polygon(cx - s * .04, cy - s * .28, cx + s * .34, cy - s * .34,
                          cx + s * .34, cy - s * .17, cx - s * .04, cy - s * .11,
                          fill=cor, outline="")
    elif kind == "xadrez":
        cv.create_text(cx, cy, text="♞", font=("DejaVu Sans", round(s * .8)), fill=cor)
    elif kind == "grade":
        for gx in (-1, 1):
            for gy in (-1, 1):
                _rr(cv, cx + gx * s * .20 - s * .16, cy + gy * s * .20 - s * .16,
                    cx + gx * s * .20 + s * .16, cy + gy * s * .20 + s * .16,
                    s * .08, fill=cor, outline="")
    else:
        cv.create_oval(cx - s * .26, cy - s * .26, cx + s * .26, cy + s * .26, fill=cor, outline="")


class JDock:
    def __init__(self, root, sempre_visivel=False, gato=True):
        self.root, self.sempre_visivel = root, sempre_visivel
        self.x11 = X11()
        self.x11.escutar()
        self.ws, self.n_ws, self.janelas, self.cheia, self.fim_area = self.x11.estado()
        self.programas, self._lidos, self._lendo = [], [], False
        self.p = 1.0 if sempre_visivel else 0.0          # 0 = só o canto, 1 = L aberto
        self.fora_desde = None
        self.hover = None
        self.escondido = False
        self._lido_em, self._monitor_em = 0.0, None
        self.tema_mtime = _tema_mtime()
        self.gato = None
        if gato and jcat:
            self.gato = jcat.Gato(skin=os.environ.get("JGATO_SKIN", "gatinha").strip().lower())
        self._gato_box = None
        self._ultimo = time.monotonic()
        self._forma = self._cena = None

        self.mx, self.my, self.mw, self.mh = self._monitor()
        self.w = C * (1 + MAX_PROGRAMAS)
        self.h = C * 10
        root.title("JDock")
        root.overrideredirect(True)
        try:
            root.wm_attributes("-type", "dock")
        except tk.TclError:
            pass
        root.attributes("-topmost", True)
        self.cv = tk.Canvas(root, width=self.w, height=self.h, highlightthickness=0, bg=TEMA["bg"])
        self.cv.pack()
        self.x = self.y = None
        self._posicionar()
        root.update_idletasks()
        root.update()
        self.wid = self.x11.topo_de(root.winfo_id())
        self.cv.bind("<Button-1>", self._clique)
        self._tick()
        self._poll_estado()
        self._poll_programas()
        self._poll_tema()

    def _monitor(self):
        """O dock mora no monitor PRIMÁRIO do RandR (mesmo critério do JWM para o JDesk), não no do mouse."""
        return (self.x11.monitor_primario() or monitor_sob_ponteiro(self.root)
                or (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()))

    def _posicionar(self):
        fundo = self.my + self.mh
        for limite in (self.fim_area, self.x11.topo_da_barra() if self.x11.d else None):
            if limite and self.my + self.mh // 2 < limite < fundo:
                fundo = limite                           # acima da barra, enquanto ela existir
        x, y = self.mx + 4, fundo - self.h - 4
        if (x, y) != (self.x, self.y):
            self.x, self.y = x, y
            self.root.geometry(f"{self.w}x{self.h}+{x}+{y}")

    def _rets(self):
        return retangulos(self.p, self.n_ws, len(self.programas), self.h)

    # ── desenho ──
    def _desenhar(self):
        cv, t = self.cv, TEMA
        rets = self._rets()
        forma = [f for r in rets for f in faixas(*r)]
        sprite = []
        g = self.gato
        if g is not None and g.visivel and self.p >= 1.0 and self.programas:
            sprite = self._pixels_gato()
        forma += [(x, y, l, a) for x, y, l, a, _ in sprite]
        cv.configure(bg=t["bg"])
        cv.delete("all")
        for x0, y0, x1, y1 in rets:                      # bordas primeiro...
            _rr(cv, x0 + 1, y0 + 1, x1 - 1, y1 - 1, 34, fill=t["border_idle"], outline="")
        for x0, y0, x1, y1 in rets:                      # ...miolo depois: contorno único no L
            _rr(cv, x0 + 3, y0 + 3, x1 - 3, y1 - 3, 30, fill=t["bg"], outline="")
        base = self.h - C // 2
        if self.hover:
            tipo, i = self.hover
            cx, cy = self._centro(tipo, i)
            _rr(cv, cx - 24, cy - 24, cx + 24, cy + 24, 18, fill=t["bg_hover"], outline="")
        desenhar_icone(cv, "grade", C // 2, base - 3, 34, t["focus"])
        cv.create_text(C - 11, self.h - 11, text=str(self.ws + 1), fill=t["fg_bright"],
                       font=("DejaVu Sans", 9, "bold"))
        cima, lado = rets
        ocupados = {ws for _, ws in self.janelas.values()}
        for i in range(self.n_ws):
            cx, cy = self._centro("ws", i)
            if cy - 10 < cima[1]:
                continue
            if i == self.ws:
                _rr(cv, cx - 18, cy - 18, cx + 18, cy + 18, 14, fill=t["focus"], outline="")
            cor = t["on_accent"] if i == self.ws else t["fg"] if i in ocupados else t["dim"]
            cv.create_text(cx, cy, text=str(i + 1), fill=cor, font=("DejaVu Sans", 13, "bold"))
            if i in ocupados and i != self.ws:
                cv.create_oval(cx - 2, cy + 14, cx + 2, cy + 18, fill=t["focus"], outline="")
        for i, prog in enumerate(self.programas):
            cx, cy = self._centro("prog", i)
            if cx + 18 > lado[2]:
                break
            icone, cor = VISUAL.get(prog["name"], ("generico", "fg"))
            desenhar_icone(cv, icone, cx, cy - 4, 34, t[cor])
            cv.create_text(cx, self.h - 9, text=prog["name"][:8], fill=t["dim"], font=("DejaVu Sans", 7))
        for x, y, larg, alt, cor in sprite:
            cv.create_rectangle(x, y, x + larg, y + alt, fill=cor, outline="")
        if forma != self._forma:
            self._forma = forma
            self.x11.recortar(self.wid, forma)

    def _centro(self, tipo, i):
        if tipo == "ws":
            return C // 2, self.h - C - (self.n_ws - 1 - i) * C - C // 2
        if tipo == "prog":
            return C + i * C + C // 2, self.h - C // 2
        return C // 2, self.h - C // 2

    def _pixels_gato(self):
        """[(x, y, largura, altura, cor)] da gatinha em cima do braço horizontal."""
        g, e = self.gato, 2
        topo = self.h - C - jcat.ALT * e + 2
        cores = jcat.CORES_GATINHA if g.skin == "gatinha" else {
            "B": TEMA["fg"], "D": TEMA["dim"], "E": TEMA["bg_deep"],
            "N": TEMA["red"], "Z": TEMA["cyan"], "H": TEMA["red"]}
        saida = []
        for ly, linha in enumerate(jcat.SKINS[g.skin][g.estado][g.quadro_i]):
            linha = linha[::-1] if g.dir < 0 else linha
            saida += [(int(g.x) + lx * e, topo + ly * e, e, e, cores[ch])
                      for lx, ch in enumerate(linha) if ch in cores]
        if g.t_coracao > 0:
            for ly, linha in enumerate(jcat.CORACAO):
                saida += [(int(g.x) + (jcat.LARG // 2 - 1 + lx) * e, topo - (3 - ly) * e, e, e,
                           cores.get("H", TEMA["red"])) for lx, ch in enumerate(linha) if ch == "H"]
        self._gato_box = (g.x, topo, g.x + jcat.LARG * e, self.h - C)
        return saida

    # ── interação ──
    def _ponteiro(self):
        try:
            px, py = self.root.winfo_pointerxy()
        except tk.TclError:
            return -1, -1
        return px - self.x, py - self.y

    def _clique(self, e):
        b = self._gato_box
        if self.gato and b and self.p >= 1.0 and b[0] <= e.x <= b[2] and b[1] <= e.y <= b[3]:
            self.gato.carinho()
            return
        alvo = celula_em(e.x, e.y, self._rets(), self.h)
        if not alvo:
            return
        tipo, i = alvo
        if tipo == "ws":
            self.x11.ir_para(i)
        elif tipo == "prog" and i < len(self.programas):
            wid = janela_do_programa(self.programas[i], self.janelas)
            if wid is not None:
                self.x11.focar(wid, self.janelas[wid][1])
        elif tipo == "canto":
            try:
                subprocess.Popen([sys.executable, str(AQUI / "JRun.py")], cwd=str(Path.home()),
                                 start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as exc:
                print(f"JDock: não abri o JRun: {exc}", file=sys.stderr)

    # ── laços ──
    def _tick(self):
        agora = time.monotonic()
        dt, self._ultimo = min(agora - self._ultimo, 0.2), agora
        x, y = self._ponteiro()
        rets = self._rets()
        sobre = celula_em(x, y, rets, self.h)
        b = self._gato_box
        no_gato = self.p >= 1.0 and b and b[0] <= x <= b[2] and b[1] <= y <= b[3]
        if sobre or no_gato:
            self.fora_desde, aberto = None, True
        else:
            self.fora_desde = self.fora_desde or agora
            aberto = self.p > 0 and agora - self.fora_desde < ATRASO_FECHAR
        alvo = 1.0 if aberto or self.sempre_visivel else 0.0
        if self.p != alvo:
            self.p = min(alvo, self.p + dt * 7) if alvo > self.p else max(alvo, self.p - dt * 7)
        self.hover = sobre if self.p >= 1.0 else None
        if self.gato and self.p >= 1.0 and self.programas:
            fim = C + len(self.programas) * C
            self.gato.x = max(self.gato.x, C)
            self.gato.passo(dt, C, fim - 4, escala=2)
        else:
            self._gato_box = None
        cena = (self.p, self.hover, self.ws, self.n_ws, str(self.janelas), str(self.programas),
                tuple(TEMA.values()))
        if self.gato and self.p >= 1.0:
            cena += (int(self.gato.x), self.gato.estado, self.gato.quadro_i, self.gato.t_coracao > 0)
        if cena != self._cena and not self.escondido:
            self._cena = cena
            self._desenhar()
        self.root.after(33 if self.p > 0 else 250, self._tick)

    def _poll_estado(self):
        """Barato por padrão: só esvazia a fila de eventos do X (nenhuma ida ao servidor). O estado inteiro
        (várias consultas por janela) é relido quando a raiz avisa de mudança, ou a cada 2 s por segurança."""
        agora = time.monotonic()
        sujo, monitor = self.x11.mudou()
        if monitor:
            self._monitor_em = agora + 0.5               # debounce: o monitor oscila ao ligar
        if self._monitor_em and agora >= self._monitor_em:
            self._monitor_em = None
            mon = self._monitor()
            if mon != (self.mx, self.my, self.mw, self.mh):
                self.mx, self.my, self.mw, self.mh = mon
                sujo = True
        if sujo or agora - self._lido_em > 2.0:
            self._lido_em = agora
            self._ler_estado()
        self.root.after(150, self._poll_estado)

    def _ler_estado(self):
        self.ws, self.n_ws, self.janelas, self.cheia, self.fim_area = self.x11.estado()
        if self.cheia != self.escondido:
            self.escondido = self.cheia
            self._cena = self._forma = None
            self.root.withdraw() if self.cheia else self.root.deiconify()
        if not self.cheia:
            self._posicionar()
        # Sem lift() aqui: quem mantém o dock no topo é o JWM (_subir_docks), só quando a pilha muda.

    def _poll_programas(self):
        """quem() roda fora da thread do Tk: barramento lento nunca congela o dock."""
        self.programas = self._lidos
        if jipc is not None and not self._lendo:
            self._lendo = True

            def ler():
                try:
                    self._lidos = sorted(jipc.quem(), key=lambda p: p.get("desde", 0))[:MAX_PROGRAMAS]
                finally:
                    self._lendo = False
            threading.Thread(target=ler, daemon=True).start()
        self.root.after(700, self._poll_programas)

    def _poll_tema(self):
        mtime = _tema_mtime()
        if mtime != self.tema_mtime:
            self.tema_mtime = mtime
            carregar_tema()
        self.root.after(700, self._poll_tema)


def main(argv=None):
    ap = argparse.ArgumentParser(description="JDock — dock em L do JDev")
    ap.add_argument("--sempre-visivel", action="store_true", help="fica aberto")
    ap.add_argument("--sem-gato", action="store_true", help="sem a gatinha")
    args = ap.parse_args(argv)
    carregar_tema()
    root = tk.Tk()
    JDock(root, sempre_visivel=args.sempre_visivel, gato=not args.sem_gato)
    root.mainloop()


if __name__ == "__main__":
    main()
