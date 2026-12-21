#!/usr/bin/env python3
"""
JDock — dock flutuante do JDev (protótipo).

  [ >_  📁  </>  🌐  ▦  ♪  ♞  ⊞ ]   ← pílula no centro inferior, some sozinha
        •   •        •                ← pontinho = já está aberto

- Favoritos em ~/.config/jdev/dock.json (sem o arquivo, vale a lista padrão de apps do JDev).
- Ícones desenhados nas cores do jtheme (não são os ícones dos .desktop): o dock tem cara de
  JDev em qualquer tema e recarrega ao vivo quando o tema muda, igual à JBar.
- Clique num app fechado abre; clique num aberto foca a janela dele (EWMH, se houver python-xlib);
  botão direito sempre abre uma instância nova. O último botão abre o JRun.
- Auto-hide: encostar o mouse na borda inferior chama; tirar de cima por um instante esconde.
  --sempre-visivel desliga isso. --demo mostra parado com hover e pontinhos (pra screenshot).
- A gatinha do jcatsprite passeia por cima da pílula, igual ao trilho da JBar. Clique nela = carinho.

Roda sozinho:  python3 JDock.py            (na raiz do JDev, ao lado do jtheme.py)
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont

AQUI = Path(__file__).resolve().parent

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
        sys.path.insert(0, str(AQUI)) if str(AQUI) not in sys.path else None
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

# ── favoritos ──
# comando: lista de argv; "{jdev}" vira a pasta do JDev, "{python}" o interpretador atual.
# classe: pedaço da WM_CLASS/título que marca o app como aberto (pontinho + clique foca).
PADRAO = [
    {"nome": "JTerm",    "icone": "term",   "cor": "green",  "classe": "jterm",
     "comando": ["{python}", "{jdev}/jcore/JTerm.py"]},
    {"nome": "JFiles",   "icone": "pasta",  "cor": "yellow", "classe": "jfiles",
     "comando": ["{python}", "{jdev}/jcore/JFiles.py"]},
    {"nome": "JCode",    "icone": "codigo", "cor": "blue",   "classe": "jcode",
     "comando": ["{python}", "{jdev}/jcore/JCode.py"]},
    {"nome": "JBrowser", "icone": "globo",  "cor": "cyan",   "classe": "jbrowser",
     "comando": ["{python}", "{jdev}/tools/jbrowser/jbrowser.py"]},
    {"nome": "JSprites", "icone": "sprite", "cor": "purple", "classe": "jsprites",
     "comando": ["{python}", "{jdev}/tools/JSprites.py"], "terminal": True},
    {"nome": "JPlayer",  "icone": "musica", "cor": "red",    "classe": "jplayer",
     "comando": ["{python}", "{jdev}/tools/JPlayer.py"]},
    {"nome": "JRun",     "icone": "grade",  "cor": "focus",  "classe": "",
     "comando": ["{python}", "{jdev}/jcore/JRun.py"]},
]
ICONES = ("term", "pasta", "codigo", "globo", "sprite", "musica", "xadrez", "grade", "generico")


def arquivo_config() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "jdev" / "dock.json"


def ler_favoritos(path=None) -> list:
    """Favoritos do dock.json; qualquer problema cai na lista padrão (dock nunca abre vazio)."""
    try:
        dados = json.loads(Path(path or arquivo_config()).read_text(encoding="utf-8"))
        apps = []
        for item in dados if isinstance(dados, list) else []:
            if not isinstance(item, dict) or not item.get("nome") or not item.get("comando"):
                continue
            comando = item["comando"]
            if isinstance(comando, str):
                comando = comando.split()
            if not isinstance(comando, list) or not all(isinstance(c, str) for c in comando):
                continue
            apps.append({"nome": str(item["nome"])[:24],
                         "icone": item.get("icone") if item.get("icone") in ICONES else "generico",
                         "cor": item.get("cor") if item.get("cor") in TEMA else "fg",
                         "classe": str(item.get("classe") or "").lower(),
                         "comando": comando,
                         "terminal": bool(item.get("terminal"))})
        return apps[:14] or [dict(a) for a in PADRAO]
    except (OSError, ValueError):
        return [dict(a) for a in PADRAO]


def montar_argv(app, jdev=AQUI, python=sys.executable) -> list:
    return [c.replace("{jdev}", str(jdev)).replace("{python}", python) for c in app["comando"]]


def lancar(app) -> None:
    argv = montar_argv(app)
    if app.get("terminal"):
        try:
            import jcore.jrcore as jrcore
            argv = jrcore.argv_terminal(argv) or argv
        except ImportError:
            pass
    subprocess.Popen(argv, cwd=str(Path.home()), start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── janelas abertas (EWMH, só leitura; sem python-xlib o dock só não mostra pontinho) ──
def ler_janelas() -> list:
    """[(wid, classe+titulo minúsculos, ativa)] de todos os workspaces."""
    try:
        from Xlib import display
        d = display.Display()
    except Exception:
        return []
    try:
        raiz = d.screen().root

        def prop(w, nome):
            p = w.get_full_property(d.intern_atom(nome), 0)
            return list(p.value) if p is not None else []

        ativa = (prop(raiz, "_NET_ACTIVE_WINDOW") or [0])[0]
        saida = []
        for wid in prop(raiz, "_NET_CLIENT_LIST"):
            try:
                w = d.create_resource_object("window", wid)
                partes = w.get_wm_class() or ()
                klass = " ".join(x.decode(errors="replace") if isinstance(x, bytes) else str(x)
                                 for x in partes)
                try:
                    titulo = w.get_wm_name() or ""
                    titulo = titulo.decode(errors="replace") if isinstance(titulo, bytes) else str(titulo)
                except Exception:
                    titulo = ""
                saida.append((int(wid), f"{klass} {titulo}".lower(), int(wid) == int(ativa)))
            except Exception:                   # janela sumiu no meio da leitura
                continue
        return saida
    except Exception:
        return []
    finally:
        d.close()


def janela_do_app(app, janelas):
    """wid da janela do app (a ativa, se houver mais de uma); None se fechado ou sem classe."""
    if not app.get("classe"):
        return None
    achadas = [wid for wid, texto, _ in janelas if app["classe"] in texto]
    if not achadas:
        return None
    return next((wid for wid, texto, ativa in janelas if ativa and wid in achadas), achadas[0])


def ativar_janela(wid) -> bool:
    try:
        from Xlib import X, display, protocol
        d = display.Display()
        try:
            raiz = d.screen().root
            ev = protocol.event.ClientMessage(
                window=d.create_resource_object("window", wid),
                client_type=d.intern_atom("_NET_ACTIVE_WINDOW"),
                data=(32, [2, X.CurrentTime, 0, 0, 0]))
            raiz.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            d.flush()
            return True
        finally:
            d.close()
    except Exception:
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


# ── desenho ──
SLOT, DOCK_H, TOPO = 84, 84, 52       # célula, altura da pílula, espaço do tooltip/gatinha
MARGEM_BAIXO = 18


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
    def __init__(self, root, apps, sempre_visivel=False, demo=False):
        self.root, self.apps = root, apps
        self.sempre_visivel, self.demo = sempre_visivel, demo
        self.hover = 4 if demo and len(apps) > 4 else None
        self.escalas = [1.0] * len(apps)
        self.janelas = []
        self.visivel = True
        self.fora_desde = None
        self.tema_mtime = _tema_mtime()
        self.gato = jcat.Gato(skin=os.environ.get("JGATO_SKIN", "gatinha").strip().lower()) if jcat else None
        self._gato_box = None
        self._ultimo = time.monotonic()

        self.w = len(apps) * SLOT + 28
        self.h = TOPO + DOCK_H + 8
        mon = monitor_sob_ponteiro(root) or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
        self.mx, self.my, self.mw, self.mh = mon
        self.x = self.mx + (self.mw - self.w) // 2
        self.y_mostra = self.my + self.mh - self.h - MARGEM_BAIXO
        self.y_esconde = self.my + self.mh - 6          # só uma tirinha chamando o mouse
        self.y = self.y_mostra

        root.title("JDock")
        root.overrideredirect(True)
        try:
            root.wm_attributes("-type", "dock")          # picom não arredonda nem põe sombra
        except tk.TclError:
            pass
        root.attributes("-topmost", True)
        root.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")
        self.cv = tk.Canvas(root, width=self.w, height=self.h, highlightthickness=0,
                            bg=TEMA["bg_deep"])
        self.cv.pack()
        try:
            import jcore.jtheme as jtheme
            self.fonte = jtheme.escolher_fonte(tkfont.families(root)) or "DejaVu Sans"
        except Exception:
            self.fonte = "DejaVu Sans"

        self.cv.bind("<Motion>", self._motion)
        self.cv.bind("<Leave>", lambda _e: setattr(self, "hover", None))
        self.cv.bind("<Button-1>", lambda e: self._clique(e, novo=False))
        self.cv.bind("<Button-3>", lambda e: self._clique(e, novo=True))
        root.bind("<Escape>", lambda _e: root.destroy())
        if demo:                                          # pontinhos falsos pra screenshot
            self.janelas = [(1, "jterm", False), (2, "jfiles", False),
                            (3, "jcode", True), (4, "jsprites", False)]
        self._desenhar()
        self.root.after(50, self._tick)
        self.root.after(900, self._poll_janelas)
        self.root.after(700, self._poll_tema)

    # ── geometria dos ícones ──
    def _centro(self, i):
        return 14 + SLOT * i + SLOT // 2, TOPO + DOCK_H // 2 - 4

    def _indice_em(self, x, y):
        if not (TOPO <= y <= TOPO + DOCK_H):
            return None
        i = (x - 14) // SLOT
        return int(i) if 0 <= i < len(self.apps) else None

    # ── desenho ──
    def _desenhar(self):
        cv, t = self.cv, TEMA
        cv.configure(bg=t["bg_deep"])
        cv.delete("all")
        _rr(cv, 2, TOPO + 2, self.w - 2, TOPO + DOCK_H, 34,
            fill=t["bg"], outline=t["border_idle"], width=2)
        for i, app in enumerate(self.apps):
            cx, cy = self._centro(i)
            s = 56 * self.escalas[i]
            if i == self.hover:
                _rr(cv, cx - 36, cy - 36, cx + 36, cy + 36, 22, fill=t["bg_hover"], outline="")
                nome = app["nome"]
                tw = cv.bbox(cv.create_text(0, -100, text=nome, font=(self.fonte, 12, "bold")))
                larg = (tw[2] - tw[0]) + 30
                _rr(cv, cx - larg / 2, TOPO - 44, cx + larg / 2, TOPO - 10, 15,
                    fill=t["bg_alt"], outline=t["border_idle"], width=1)
                cv.create_text(cx, TOPO - 27, text=nome, font=(self.fonte, 12, "bold"),
                               fill=t["fg_bright"])
            desenhar_icone(cv, app["icone"], cx, cy, s, t[app["cor"]])
            if janela_do_app(app, self.janelas) is not None:
                cv.create_oval(cx - 4, TOPO + DOCK_H - 13, cx + 4, TOPO + DOCK_H - 5,
                               fill=t["focus"], outline="")
        self._desenhar_gato()

    def _desenhar_gato(self):
        self._gato_box = None
        g = self.gato
        if g is None or not g.visivel:
            return
        e = 2
        base = TOPO + 2
        topo = base - jcat.ALT * e
        cores = jcat.CORES_GATINHA if g.skin == "gatinha" else {
            "B": TEMA["fg"], "D": TEMA["dim"], "E": TEMA["bg_deep"],
            "N": TEMA["red"], "Z": TEMA["cyan"], "H": TEMA["red"]}
        quadro = jcat.SKINS[g.skin][g.estado][g.quadro_i]
        for ly, linha in enumerate(quadro):
            if g.dir < 0:
                linha = linha[::-1]
            for lx, ch in enumerate(linha):
                if ch in cores:
                    x0, y0 = g.x + lx * e, topo + ly * e
                    self.cv.create_rectangle(x0, y0, x0 + e, y0 + e, fill=cores[ch], outline="")
        if g.t_coracao > 0:
            for ly, linha in enumerate(jcat.CORACAO):
                for lx, ch in enumerate(linha):
                    if ch == "H":
                        x0 = g.x + (jcat.LARG // 2 - 1 + lx) * e
                        y0 = topo - (3 - ly) * e
                        self.cv.create_rectangle(x0, y0, x0 + e, y0 + e,
                                                 fill=cores.get("H", TEMA["red"]), outline="")
        self._gato_box = (g.x, topo, g.x + jcat.LARG * e, base)

    # ── interação ──
    def _motion(self, e):
        if not self.demo:
            self.hover = self._indice_em(e.x, e.y)

    def _clique(self, e, novo):
        if self._gato_box and self._gato_box[0] <= e.x <= self._gato_box[2] \
                and self._gato_box[1] <= e.y <= self._gato_box[3]:
            if self.gato:
                self.gato.carinho()
            return
        i = self._indice_em(e.x, e.y)
        if i is None:
            return
        app = self.apps[i]
        wid = None if novo else janela_do_app(app, self.janelas)
        try:
            if wid is None or not ativar_janela(wid):
                lancar(app)
        except OSError as exc:
            print(f"JDock: não abri {app['nome']}: {exc}", file=sys.stderr)
        self.root.after(600, self._poll_janelas)

    # ── laços ──
    def _tick(self):
        agora = time.monotonic()
        dt, self._ultimo = agora - self._ultimo, agora
        sujo = False
        for i in range(len(self.apps)):                  # hover cresce suave, sem salto
            alvo = 1.22 if i == self.hover else 1.0
            if abs(self.escalas[i] - alvo) > 0.01:
                self.escalas[i] += (alvo - self.escalas[i]) * min(1.0, dt * 14)
                sujo = True
        if self.gato:
            self.gato.passo(dt, 16, self.w - 16, escala=2)
            sujo = True
        if sujo:
            self._desenhar()
        self._auto_hide(agora)
        self.root.after(50, self._tick)

    def _auto_hide(self, agora):
        if self.sempre_visivel or self.demo:
            return
        try:
            px, py = self.root.winfo_pointerxy()
        except tk.TclError:
            return
        dentro = self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h
        na_borda = py >= self.my + self.mh - 4 and self.mx <= px <= self.mx + self.mw
        if not self.visivel and na_borda:
            self._mover(self.y_mostra)
            self.visivel, self.fora_desde = True, None
        elif self.visivel and not dentro:
            self.fora_desde = self.fora_desde or agora
            if agora - self.fora_desde > 0.7:
                self._mover(self.y_esconde)
                self.visivel, self.hover = False, None
        elif dentro:
            self.fora_desde = None

    def _mover(self, destino):
        passo = 26 if destino > self.y else -26
        self.y = destino if abs(destino - self.y) <= abs(passo) else self.y + passo
        self.root.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")
        if self.y != destino:
            self.root.after(16, lambda: self._mover(destino))

    def _poll_janelas(self):
        if not self.demo:
            novas = ler_janelas()
            if novas != self.janelas:
                self.janelas = novas
                self._desenhar()
        self.root.after(1500, self._poll_janelas)

    def _poll_tema(self):
        mtime = _tema_mtime()
        if mtime != self.tema_mtime:
            self.tema_mtime = mtime
            if carregar_tema():
                self._desenhar()
        self.root.after(700, self._poll_tema)


def main(argv=None):
    ap = argparse.ArgumentParser(description="JDock — dock flutuante do JDev")
    ap.add_argument("--sempre-visivel", action="store_true", help="desliga o auto-hide")
    ap.add_argument("--demo", action="store_true", help="parado, com hover e pontinhos (screenshot)")
    args = ap.parse_args(argv)
    carregar_tema()
    root = tk.Tk()
    JDock(root, ler_favoritos(), sempre_visivel=args.sempre_visivel, demo=args.demo)
    root.mainloop()


if __name__ == "__main__":
    main()
