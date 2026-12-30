#!/usr/bin/env python3
"""
JBar - barra superior do JDesk (Fase 2).

  [ 1 2 3 4 ]            [ qui 15 out  14:32 ]     [ ♪ artista - faixa  VOL 65%  RAM 42%  CPU 12% ]

- As métricas são coletadas numa thread (nada de subprocess ou I/O na thread da UI).
- psutil é opcional: sem ele, CPU/RAM/rede aparecem como "--" (o volume e o relógio seguem).
- Tocando agora: playerctl (opcional). Clique pausa/retoma; roda do mouse troca de faixa.
- Volume: pactl/amixer (Linux), pycaw (Windows), osascript (macOS). Se nada estiver
  disponível, mostra "--" sem reclamar.

Roda sozinho para teste:  python jcore/JBar.py

Modo clean do JWM (jwm --no-ui):  python jcore/JBar.py --solo --wm-pid N
  A barra vira uma janela própria (sem moldura, que o JWM nem gerencia) na faixa reservada do
  rodapé do monitor primário. Posição, visibilidade (Super+Shift+B) e workspaces vêm do
  ~/.cache/jwm-state.json; clicar num número pede o workspace ao JWM (EWMH _NET_CURRENT_DESKTOP).
"""
import argparse
import json
import locale
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import font

IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

# Paleta e medidas vêm do jtheme (uma única fonte para JWM, JBar, JTerm e JDesk)
try:  # opcional: sem o jtheme.py ao lado vale o Tokyo Night embutido
    from jcore.jtheme import (BAR_CLOCK, BAR_GAP, BAR_H, BAR_PAD, BAR_RIGHT, CORNER_R, DARK, DESK_BG, DIM,
                        ESTILO, FG, FOCUS, GAP, GREEN, BLUE, CYAN, RED, YELLOW, LINE,
                        MODE, ON_ACCENT, PAPEL, PILL_BG, PILL_H, PILL_HOVER)
except ImportError:
    BAR_H, PILL_H, GAP = 44, 34, 8
    BAR_PAD, BAR_GAP, CORNER_R = 12, 8, 14
    BAR_CLOCK, BAR_RIGHT = "centro", "completa"
    ESTILO, PAPEL = "pilula", False
    DESK_BG, PILL_BG, PILL_HOVER, LINE = "#13141c", "#1f2335", "#2a2f45", "#292e42"
    FG, DIM, DARK, ON_ACCENT = "#a9b1d6", "#565f89", "#16161e", "#fbe9ef"
    FOCUS, MODE = "#b04a67", "#9ece6a"
    GREEN, BLUE, CYAN, RED, YELLOW = "#9ece6a", "#7aa2f7", "#7dcfff", "#f7768e", "#e0af68"
try:
    import jcore.jipc as jipc
except ImportError:
    jipc = None

try:
    from jcore.jtheme import BAR_FONT
except ImportError:
    BAR_FONT = 12
try:  # a gatinha é opcional; sem os sprites a JBar continua funcionando normalmente
    import jcore.jcatsprite as jcat
    import jcore.jsaude as jsaude
    import jcore.jgata_hd as jhd
except ImportError:
    jcat = jsaude = jhd = None
try:  # painel central e estado do JToast; sem o jpopup.py a barra segue só sem o sino
    import jcore.jpopup as jpopup
except Exception as _exc:  # inclui ImportError de dependências do jpopup
    jpopup = None
    print(f"JBar: painel indisponível ({_exc!r})", file=sys.stderr)
import jcore.janim as janim

_ACENTOS = ("FOCUS", "MODE", "GREEN", "BLUE", "CYAN", "RED", "YELLOW")
for _n in _ACENTOS:      # cores fortes "NES", sempre derivadas do tema ativo
    globals()[_n] = janim.viva(globals()[_n], PAPEL)
BAR_BG = DESK_BG   # o "vazio" entre as pílulas tem a cor do fundo do JDesk: parece transparente
HOVER = PILL_HOVER

_CORES_TEMA = ("DESK_BG", "PILL_BG", "PILL_HOVER", "LINE", "FG", "DIM", "DARK", "ON_ACCENT", "FOCUS", "MODE",
               "GREEN", "BLUE", "CYAN", "RED", "YELLOW", "ESTILO", "PAPEL",
               "BAR_PAD", "BAR_GAP", "CORNER_R", "BAR_CLOCK", "BAR_RIGHT")


def recarregar_paleta() -> bool:
    """Relê o jtheme e atualiza as cores deste módulo e do jpopup (painel central). Devolve True se
    alguma cor mudou. Forma, respiro e posição dos módulos acompanham; faixa reservada, altura da
    pílula, fonte e gap das janelas valem no próximo início da sessão."""
    global BAR_BG, HOVER
    try:
        import importlib
        import jcore.jtheme as tema
    except ImportError:
        return False                      # sem o jtheme.py ao lado vale o Tokyo Night embutido
    os.environ.pop("JTHEME", None)        # na recarga vale o arquivo do tema (o mesmo que o JWM usa)
    try:
        importlib.reload(tema)
        novas = {n: getattr(tema, n) for n in _CORES_TEMA}
        for n in _ACENTOS:
            novas[n] = janim.viva(novas[n], novas["PAPEL"])
    except Exception as exc:              # tema quebrado: a barra continua com as cores que já tem
        print(f"JBar: não recarreguei o tema: {exc!r}", file=sys.stderr)
        return False
    g = globals()
    mudou = any(g[n] != v for n, v in novas.items())
    g.update(novas)
    BAR_BG, HOVER = DESK_BG, PILL_HOVER
    StatusBar.COR_GATO = {"B": FG, "D": DIM, "E": DARK, "N": RED, "Z": CYAN, "H": RED, "S": CYAN}
    if jpopup is not None:
        try:
            jpopup.recarregar_paleta(tema)
        except Exception as exc:
            print(f"JBar: o painel não recarregou o tema: {exc!r}", file=sys.stderr)
    return mudou


def _tema_mtime():
    """Quando o arquivo do tema foi gravado (`tema nome` no JShell, `jtheme.py set`); None se não existe."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    try:
        return os.stat(Path(base) / "jdev" / "theme").st_mtime_ns
    except OSError:
        return None

INTERVAL = 1.5  # segundos entre coletas
VOLUME_STEP = 5  # percentual por movimento do scroll


# ── Volume ───────────────────────────────────────────────────────────────────
def _run(cmd, timeout=1.0):
    env = {**os.environ, "LC_ALL": "C"}  # saída do pactl/amixer sem tradução
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env).stdout


def _pactl():
    vol = re.search(r"(\d+)%", _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"]))
    if not vol:
        return None
    mute = _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"]).lower()
    return int(vol.group(1)), "yes" in mute


def _amixer():
    out = _run(["amixer", "get", "Master"])
    vol = re.search(r"\[(\d+)%\]", out)
    if not vol:
        return None
    return int(vol.group(1)), "[off]" in out


def adjust_volume(delta):
    """Ajusta o volume do sistema; delta deve ser +1 ou -1."""
    step = VOLUME_STEP if delta > 0 else -VOLUME_STEP
    try:
        if shutil.which("pactl"):
            subprocess.run(
                ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{step:+d}%"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=1.0, check=False,
            )
            return
        if shutil.which("amixer"):
            # amixer aceita incrementos/decrementos como "5%+" e "5%-".
            amount = f"{abs(step)}%{'+' if step > 0 else '-'}"
            subprocess.run(
                ["amixer", "set", "Master", amount],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=1.0, check=False,
            )
            return
        if IS_MAC and shutil.which("osascript"):
            subprocess.run(
                ["osascript", "-e", f"set volume output volume (output volume of (get volume settings) {'+' if step > 0 else '-'} {abs(step)})"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=1.0, check=False,
            )
    except (OSError, subprocess.SubprocessError):
        pass


def toggle_mute():
    """Liga/desliga o mudo do sistema."""
    try:
        if shutil.which("pactl"):
            cmd = ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"]
        elif shutil.which("amixer"):
            cmd = ["amixer", "set", "Master", "toggle"]
        elif IS_MAC and shutil.which("osascript"):
            cmd = ["osascript", "-e", "set volume output muted (not (output muted of (get volume settings)))"]
        else:
            return
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def ler_tocando():
    """(texto, tocando) da faixa atual via playerctl; None se não há playerctl, player ou faixa."""
    if not shutil.which("playerctl"):
        return None
    try:
        out = _run(["playerctl", "metadata", "--format", "{{status}}\t{{artist}}\t{{title}}"])
    except (OSError, subprocess.SubprocessError):
        return None
    status, _, resto = out.strip().partition("\t")
    artista, _, titulo = resto.partition("\t")
    if status not in ("Playing", "Paused") or not (artista or titulo):
        return None
    return (f"{artista} - {titulo}" if artista and titulo else (titulo or artista)), status == "Playing"


def controlar_player(acao):
    """acao: play-pause | next | previous."""
    if shutil.which("playerctl"):
        try:
            subprocess.run(["playerctl", acao], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=1.0, check=False)
        except (OSError, subprocess.SubprocessError):
            pass


def brilho(delta):
    """Brilho da tela +5% / -5% (brightnessctl, como no sway antigo). Sem ele, não faz nada."""
    if shutil.which("brightnessctl"):
        try:
            subprocess.run(["brightnessctl", "set", "5%+" if delta > 0 else "5%-"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0, check=False)
        except (OSError, subprocess.SubprocessError):
            pass


def layout_atual() -> str:
    """Le o layout xkb atual. Devolve "br", "us" ou "" se nao conseguir."""
    try:
        out = subprocess.run(["setxkbmap", "-query"], capture_output=True, text=True, timeout=1).stdout
        m = re.search(r"^layout:\s*(\S+)", out, re.M)
        return m.group(1) if m else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def mudar_layout(proximo: str | None = None) -> str:
    """Alterna br <-> us (ou usa `proximo` explicitamente). Devolve o layout aplicado."""
    atual = layout_atual()
    if proximo is None:
        proximo = "us" if atual == "br" else "br"
    try:
        subprocess.run(["setxkbmap", proximo], capture_output=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass
    return proximo



def em_thread(fn, *args):
    """Roda fn fora da thread da interface (pactl pode demorar e congelaria o Tk)."""
    threading.Thread(target=fn, args=args, daemon=True).start()


def pedir_workspace(i):
    """Pede ao JWM (mensagem EWMH _NET_CURRENT_DESKTOP) para ir ao workspace i (0-based)."""
    def _enviar():
        try:
            from Xlib import X, display, protocol
            d = display.Display()
            try:
                raiz = d.screen().root
                ev = protocol.event.ClientMessage(
                    window=raiz, client_type=d.intern_atom("_NET_CURRENT_DESKTOP"),
                    data=(32, [int(i), X.CurrentTime, 0, 0, 0]))
                raiz.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
                d.flush()
            finally:
                d.close()
        except Exception:   # sem python-xlib ou sem X: o clique simplesmente não faz nada
            pass
    em_thread(_enviar)


def _osascript():
    out = _run(["osascript", "-e", "get volume settings"])
    vol = re.search(r"output volume:(\d+)", out)
    if not vol:
        return None
    return int(vol.group(1)), "output muted:true" in out


def _windows_reader():
    try:
        import comtypes
        comtypes.CoInitialize()  # COM precisa ser iniciado em cada thread que o usa
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except Exception:
        return None

    def read():
        dev = AudioUtilities.GetSpeakers()
        ev = getattr(dev, "EndpointVolume", None)  # pycaw novo
        if ev is None:  # pycaw antigo
            iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            ev = cast(iface, POINTER(IAudioEndpointVolume))
        return round(ev.GetMasterVolumeLevelScalar() * 100), bool(ev.GetMute())

    return read


def make_volume_readers():
    """Lista de leitores candidatos; o primeiro que funcionar passa a ser o usado."""
    if IS_WINDOWS:
        r = _windows_reader()
        return [r] if r else []
    if IS_MAC:
        return [_osascript] if shutil.which("osascript") else []
    readers = []
    if shutil.which("pactl"):
        readers.append(_pactl)
    if shutil.which("amixer"):
        readers.append(_amixer)
    return readers


# ── Ícones dos programas abertos (pixel art desenhado no Canvas: não depende de fonte) ──
LARANJA, AMARELO_FF = "#ff7a2f", "#ffc23d"
_GLOBO = ["...cccc...", "..c.mm.c..", ".c..mm..c.", "cmmmmmmmmc", "c...mm...c",
          "cmmmmmmmmc", ".c..mm..c.", "..c.mm.c..", "...cccc..."]
_TERMINAL = ["tttttttttt", "tkkkkkkkkt", "tkgkkkkkkt", "tkkgkkkkkt", "tkgkkkkkkt",
             "tkkkgggkkt", "tkkkkkkkkt", "tttttttttt"]
_PAINEIS = ["aaaa.bbbb.", "aaaa.bbbb.", "aaaa.bbbb.", "..........", "cccc.dddd.", "cccc.dddd.", "cccc.dddd."]
_PASTA = ["yyyy......", "yyyyyyyyy.", "yyyyyyyyyy", "yyyyyyyyyy", "yyyyyyyyyy", "yyyyyyyyyy", "yyyyyyyyyy"]
_CODIGO = ["...b..b...", "..b....b..", ".b......b.", "b..cccc..b", ".b......b.", "..b....b..", "...b..b..."]
_PLAY = ["gg........", "gggg......", "gggggg....", "gggggggg..", "gggggg....", "gggg......", "gg........"]
ICONES = {
    "firefox": (_GLOBO, {"c": LARANJA, "m": AMARELO_FF}),
    "globo": (_GLOBO, {"c": BLUE, "m": CYAN}),
    "terminal": (_TERMINAL, {"t": FG, "k": DARK, "g": GREEN}),
    "jshell": (_PAINEIS, {"a": CYAN, "b": GREEN, "c": YELLOW, "d": BLUE}),
    "pasta": (_PASTA, {"y": YELLOW}),
    "codigo": (_CODIGO, {"b": BLUE, "c": CYAN}),
    "play": (_PLAY, {"g": GREEN}),
}
ICONES_POR_CLASSE = [
    ("firefox", ("firefox", "librewolf", "navigator")),
    ("globo", ("chrom", "brave", "vivaldi", "epiphany", "qutebrowser")),
    ("jshell", ("jshell",)),
    ("codigo", ("jcode",)),
    ("terminal", ("jterm", "jdesk", "xterm", "kitty", "alacritty", "foot", "urxvt", "terminal")),
    ("pasta", ("thunar", "pcmanfm", "nautilus", "dolphin", "jfiles", "nemo")),
    ("codigo", ("jcode", "code", "codium", "geany", "gedit", "kate")),
    ("play", ("mpv", "vlc", "spotify", "audacious", "cmus")),
]


ESCONDER = ("jrun", "jtoast", "jbar", "jbirds")   # lançador e enfeites: não viram ícone


def escondida(klass: str, titulo: str = "") -> bool:
    k = f"{klass} {titulo}".lower()
    return any(n in k for n in ESCONDER)


def icone_de(klass: str, titulo: str = "") -> str:
    """Nome do ícone pela WM_CLASS e pelo título (minúsculos); "generico" se não reconhece."""
    k = f"{klass or ''} {titulo or ''}".lower()
    for nome, chaves in ICONES_POR_CLASSE:
        if any(c in k for c in chaves):
            return nome
    return "generico"


def inicial_de(klass: str) -> str:
    palavra = (klass or "").split()[-1] if (klass or "").split() else ""
    return next((c.upper() for c in palavra if c.isalnum()), "?")


def _ler_janelas(d, atoms):
    """[(wid, wm_class, ativa, titulo)] das janelas do workspace atual (EWMH, só leitura)."""
    raiz = d.screen().root

    def prop(w, nome):
        p = w.get_full_property(atoms[nome], 0)
        return list(p.value) if p is not None else []

    atual = (prop(raiz, "_NET_CURRENT_DESKTOP") or [0])[0]
    ativa = (prop(raiz, "_NET_ACTIVE_WINDOW") or [0])[0]
    saida = []
    for wid in prop(raiz, "_NET_CLIENT_LIST"):
        try:
            w = d.create_resource_object("window", wid)
            desk = (prop(w, "_NET_WM_DESKTOP") or [atual])[0]
            if desk not in (atual, 0xFFFFFFFF):
                continue
            partes = w.get_wm_class() or ()
            klass = " ".join(x.decode(errors="replace") if isinstance(x, bytes) else str(x) for x in partes)
            try:
                titulo = (w.get_wm_name() or "")
                titulo = titulo.decode(errors="replace") if isinstance(titulo, bytes) else str(titulo)
            except Exception:
                titulo = ""
            if escondida(klass, titulo):
                continue
            saida.append((int(wid), klass.lower(), int(wid) == int(ativa), titulo.lower()))
        except Exception:      # a janela sumiu no meio da leitura
            continue
    return saida


def ativar_janela(wid):
    """Pede ao JWM (EWMH _NET_ACTIVE_WINDOW) para focar a janela."""
    def _enviar():
        try:
            from Xlib import X, display, protocol
            d = display.Display()
            try:
                raiz = d.screen().root
                ev = protocol.event.ClientMessage(
                    window=d.create_resource_object("window", wid),
                    client_type=d.intern_atom("_NET_ACTIVE_WINDOW"), data=(32, [2, X.CurrentTime, 0, 0, 0]))
                raiz.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
                d.flush()
            finally:
                d.close()
        except Exception:
            pass
    em_thread(_enviar)


# ── Coleta ───────────────────────────────────────────────────────────────────
class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.stop_ev = threading.Event()
        self.data = {"cpu": None, "ram": None, "down": None, "up": None,
                     "vol": None, "muted": False, "kbd": "", "play": None, "janelas": None}

    def start(self):
        threading.Thread(target=self._run_loop, daemon=True).start()
        threading.Thread(target=self._loop_kbd, daemon=True).start()
        threading.Thread(target=self._loop_janelas, daemon=True).start()

    def stop(self):
        self.stop_ev.set()

    def set_kbd(self, valor):
        """Atualiza o layout na hora (usado logo depois de trocar pelo clique)."""
        with self.lock:
            self.data["kbd"] = valor

    def _loop_kbd(self):
        """Layout do teclado em tempo real: consulta leve a cada 0,3 s, fora da thread da interface."""
        if not shutil.which("setxkbmap"):
            return
        while not self.stop_ev.wait(0.3):
            atual = layout_atual()
            if atual:
                self.set_kbd(atual)

    def _loop_janelas(self):
        """Janelas abertas (para os ícones): leitura leve a cada 0,5 s, numa conexão X própria."""
        try:
            from Xlib import display
        except ImportError:
            return
        d = None
        while not self.stop_ev.wait(0.5):
            try:
                if d is None:
                    d = display.Display()
                    atoms = {n: d.intern_atom(n) for n in ("_NET_CLIENT_LIST", "_NET_CURRENT_DESKTOP",
                                                           "_NET_WM_DESKTOP", "_NET_ACTIVE_WINDOW")}
                lista = _ler_janelas(d, atoms)
                with self.lock:
                    self.data["janelas"] = lista
            except Exception:       # X caiu ou ainda não subiu: tenta de novo daqui a pouco
                try:
                    if d:
                        d.close()
                except Exception:
                    pass
                d = None

    def snapshot(self):
        with self.lock:
            return dict(self.data)

    def _run_loop(self):
        try:
            import psutil
        except ImportError:
            psutil = None
        readers = make_volume_readers()  # na própria thread (COM no Windows)
        tem_player = bool(shutil.which("playerctl"))
        net_prev = None
        if psutil:
            psutil.cpu_percent(None)  # a primeira chamada só marca o ponto de partida
            try:
                c = psutil.net_io_counters()
                net_prev = (time.monotonic(), c.bytes_recv, c.bytes_sent) if c else None
            except Exception:
                net_prev = None

        if self.stop_ev.wait(0.8):  # 1ª amostra logo depois do ponto de partida
            return
        while True:
            d = {}
            if psutil:
                try:
                    d["cpu"] = psutil.cpu_percent(None)
                    d["ram"] = psutil.virtual_memory().percent
                    c = psutil.net_io_counters()
                    if c:
                        now = time.monotonic()
                        if net_prev:
                            dt = max(0.001, now - net_prev[0])
                            d["down"] = max(0, (c.bytes_recv - net_prev[1]) / dt)
                            d["up"] = max(0, (c.bytes_sent - net_prev[2]) / dt)
                        net_prev = (now, c.bytes_recv, c.bytes_sent)
                except Exception:
                    pass
            for i, read in enumerate(readers):
                try:
                    r = read()
                except Exception:
                    r = None
                if r:
                    d["vol"], d["muted"] = r
                    if i:  # promove o leitor que funcionou
                        readers.insert(0, readers.pop(i))
                    break
            d["play"] = ler_tocando() if tem_player else None
            with self.lock:
                self.data.update(d)
            if self.stop_ev.wait(INTERVAL):
                return


# ── Formatação ───────────────────────────────────────────────────────────────
def fmt_rate(bps):
    if bps is None:
        return "--"
    for unit in ("B", "K", "M", "G"):
        if bps < 1024 or unit == "G":
            return f"{bps:.0f}{unit}" if unit == "B" or bps >= 100 else f"{bps:.1f}{unit}"
        bps /= 1024
    return "--"


def level_color(pct, warn=65, crit=85):
    if pct is None:
        return DIM
    if pct >= crit:
        return RED
    if pct >= warn:
        return YELLOW
    return GREEN


BLOCOS = "▁▂▃▄▅▆▇█"


def barra(pct):
    """Mini gráfico de uma célula (8 níveis)."""
    if pct is None:
        return "·"
    return BLOCOS[max(0, min(7, int(pct / 12.5)))]


def equalizador(t, barras=3):
    """Mini equalizador animado (só enfeite: não lê o áudio). `t` em segundos; cada barra balança em ritmo próprio."""
    out = []
    for i in range(barras):
        v = 0.5 + 0.28 * math.sin(t * (5.1 + i * 1.7) + i * 2.1) + 0.22 * math.sin(t * (9.3 - i * 1.1) + i)
        out.append(BLOCOS[max(0, min(7, int(v * 8)))])
    return "".join(out) + " "


def curto(texto, n):
    """Texto numa linha só, com no máximo n caracteres (termina em … se cortou)."""
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= n else texto[: max(1, n - 1)].rstrip() + "…"


# Em tela pequena nem tudo cabe: o que está à direita some do menos para o mais importante.
# Workspaces e relógio NUNCA somem. Ordem de importância (a 1ª é a última a sumir):
PRIORIDADE_DIREITA = ("notif", "vol", "ram", "cpu", "kbd", "play")


def escolher_direita(larguras, livre, prioridade=PRIORIDADE_DIREITA):
    """Quais itens da direita cabem em `livre` px. `larguras`: {nome: largura já com margem}.
    Para no primeiro que não cabe (um item de menos prioridade nunca aparece sozinho)."""
    mantidos = set()
    for nome in prioridade:
        if nome not in larguras:
            continue
        if larguras[nome] > livre:
            break
        livre -= larguras[nome]
        mantidos.add(nome)
    return mantidos


def largura_esquerda(ws_w, n_icones, icone_w):
    """Largura da pílula da esquerda (workspaces + ícones); 0 se não há nada para mostrar."""
    if not n_icones:
        return ws_w
    return ws_w + n_icones * icone_w + (0 if ws_w else 8)


def orcamento_barra(W, gap, cw, direita_ini, ws_w, modos_w, icone_w, n_icones, relogio="centro"):
    """Divide o espaço da barra. O relógio manda: no centro, ou encostado nos módulos da direita
    nos temas secos (carbon/acme). A esquerda cede: primeiro somem ícones, depois as pílulas de
    modo; os workspaces ficam sempre. Devolve (x do relógio, ícones que cabem, modos que cabem)."""
    cx = max(gap, direita_ini - gap - cw) if relogio == "direita" else max(gap, min((W - cw) // 2, direita_ini - gap - cw))
    livre = cx - 2 * gap
    usado, n_mod = ws_w, 0
    for w in modos_w:
        extra = w + (gap if usado else 0)
        if usado + extra > livre:
            break
        usado += extra
        n_mod += 1
    reserva = (gap + 8 if (not ws_w and n_mod) else 8 if not ws_w else 0)
    n = max(0, min(n_icones, int((livre - usado - reserva) // icone_w)))
    return cx, n, n_mod


def faixas_capsula(x1, y1, x2, y2, raio=None):
    """Retângulo arredondado como linhas de 1 px, para a extensão SHAPE."""
    x1, y1, x2, y2 = (int(round(v)) for v in (x1, y1, x2, y2))
    w, h = x2 - x1, y2 - y1
    r = min(CORNER_R if raio is None else raio, w / 2, h / 2)
    if r <= 0:
        return [(x1, y1, w, h)] if w > 0 and h > 0 else []
    saida = []
    for j in range(h):
        dy = min(j + 0.5, h - j - 0.5)
        inset = 0 if dy >= r else int(r - math.sqrt(max(0.0, r * r - (r - dy) ** 2)))
        if w - 2 * inset > 0:
            saida.append((x1 + inset, y1 + j, w - 2 * inset, 1))
    return saida


class RecorteX:
    """Deixa transparente tudo o que está fora das pílulas (SHAPE na janela da barra solta)."""

    def __init__(self, root):
        self.root, self.d, self.ultimo, self.morto, self.avisou = root, None, None, False, False

    def aplicar(self, rects):
        self.ultimo = rects
        self.enviar()

    def enviar(self):
        if self.morto or not self.ultimo:
            return
        try:
            from Xlib import X, display
            from Xlib.ext import shape
            if self.d is None:
                self.d = display.Display()
                self.d.set_error_handler(lambda *a: None)
                if not self.d.has_extension("SHAPE"):
                    raise RuntimeError("servidor X sem SHAPE")
            w = self.d.create_resource_object("window", self.root.winfo_id())
            while True:                                  # o invólucro que o Tk cria, filho da raiz
                pai = w.query_tree().parent
                if not pai or pai.id == self.d.screen().root.id:
                    break
                w = pai
            w.shape_rectangles(shape.SO.Set, shape.SK.Bounding, X.Unsorted, 0, 0, self.ultimo)
            self.d.flush()
        except Exception as exc:
            if not self.avisou:
                self.avisou = True
                print(f"JBar: sem recorte transparente ({exc!r})", file=sys.stderr)
            if isinstance(exc, (ImportError, RuntimeError)):
                self.morto = True


def pct_txt(v):
    return "--" if v is None else f"{v:.0f}%"


# ── Barra ────────────────────────────────────────────────────────────────────
def _estado_path():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "jwm-state.json")


def _pid_vivo(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


class StatusBar(tk.Canvas):
    """Barra em pílulas: onde há conteúdo, uma cápsula arredondada; entre elas, o fundo do JDesk.

    Fica numa faixa RESERVADA no rodapé (o JWM tira essa altura da área das janelas), então nunca
    cobre o que você está escrevendo. O JWM escreve ~/.cache/jwm-state.json (modo, divisão pendente,
    título da janela ativa, barra visível ou não) e a barra só LÊ esse arquivo.
    """
    HEIGHT = BAR_H
    COMPACT_W = 1100  # abaixo disso (ex.: monitor em pé) somem NET, data e título
    TAB_W = round(BAR_FONT * 2.6)
    PAD = BAR_PAD

    def __init__(self, parent, n_ws, on_select, on_visibilidade=None, on_estado=None, solo=False,
                 pid_esperado=None):
        super().__init__(parent, bg=BAR_BG, height=self.HEIGHT, bd=0, highlightthickness=0)
        try:
            locale.setlocale(locale.LC_TIME, "")  # dia/mês no idioma do sistema
        except locale.Error:
            pass
        self.font = font.Font(family=self._family(), size=BAR_FONT)
        self.font_bold = self.font.copy()
        self.font_bold.configure(weight="bold")
        self.clock_font = self.font.copy()
        self.clock_font.configure(size=-round(PILL_H * 0.70))
        self.clock_font_bold = self.clock_font.copy()
        self.clock_font_bold.configure(weight="bold")
        self.n_ws = n_ws
        self.on_select = on_select
        self.on_visibilidade = on_visibilidade
        self.on_estado = on_estado          # chamado com o estado do JWM a cada mudança (modo solo)
        self.solo = solo                    # janela própria: workspaces e posição vêm do jwm-state.json
        self.pid_esperado = pid_esperado    # só aceita o estado escrito por ESTE JWM (ignora arquivo velho)
        self.metrics = None
        self.job = None
        self.job_estado = None
        self.job_gato = None
        self.current = 0
        self.created = set()
        self.modo = ""            # modo do próprio JDesk (resize de painéis)
        self.com_dock = self.gato_no_dock = False   # só a barra solta cede lugar ao JDock
        self.dados = {}           # último snapshot das métricas
        self.estado = {}          # conteúdo do jwm-state.json
        self._estado_mtime = None
        self._visivel = True
        self._hover = None
        self._hits = []           # (x1, x2, nome, dado) da última renderização
        self._sig = None
        self.toast = {}           # último estado do JToast (jtoast-state.json)
        self._badge = (0, False, False)   # (não lidas, crítica, não perturbe): o que a pílula do sino mostra
        self.painel = None        # PainelCentral aberto, se houver
        self._tema_mtime = _tema_mtime()   # arquivo do tema: se mudar, a barra repinta
        self._tema_rev = None              # contador de recargas que o JWM publica no jwm-state.json
        self.job_toast = None
        self.job_relogio = None
        self.anim = janim.Animador(self)
        self._hora_itens, self._hora_txt = [], ""   # um item por caractere de HH:MM:SS
        self._ws_itens, self._ws_x, self._ws_alvo, self._ws_cy = (), None, None, 0
        skin = os.environ.get("JGATO_SKIN", "gatinha").strip().lower()
        hd = skin == "gatinha" and os.environ.get("JGATO_HD", "1").strip() != "0"
        self.gato = ((jhd.GataHD() if hd and jhd else jcat.Gato(skin=skin))
                     if (jcat and os.environ.get("JGATO", "1").strip() != "0") else None)
        self.escala_gato = getattr(self.gato, "escala", max(2, round(BAR_FONT / 6)))
        self._livre = None        # (x1, x2): o maior espaço vazio da barra, onde a gata passeia
        self._gato_box = None
        self._gato_t = time.monotonic()
        self._formas, self._formas_gato = [], []   # o que não é cápsula/gatinha fica transparente
        self._forma_pub = None
        self.on_forma = None
        self.bind("<Configure>", lambda e: self._render(force=True))
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self._set_hover(None))
        self.bind("<Button-1>", self._on_click)
        self.bind("<Button-4>", lambda e: self._on_scroll(e, +1))
        self.bind("<Button-5>", lambda e: self._on_scroll(e, -1))
        self.bind("<MouseWheel>", lambda e: self._on_scroll(e, 1 if e.delta > 0 else -1))

    @staticmethod
    def _family():
        # mesma preferência de fonte do terminal
        candidatos = ["Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono",
                      "Menlo", "Liberation Mono", "Courier New"]
        familias = set(font.families())
        return next((f for f in candidatos if f in familias), "TkFixedFont")

    # ── API ──
    def set_workspaces(self, current, created):
        self.current, self.created = current, set(created)
        self._render()

    def set_modo(self, texto):
        self.modo = texto or ""
        self._render()

    def start(self, metrics):
        self.metrics = metrics
        if jpopup:
            jpopup.aquecer()           # lê Wi-Fi/Bluetooth antes do primeiro clique no sino
        self.refresh()
        self.poll_estado()
        self.poll_toast()
        self._tick_relogio()
        if self.gato:
            self._tick_gato()

    def stop(self):
        self.anim.parar()
        for attr in ("job", "job_estado", "job_gato", "job_toast", "job_relogio"):
            job = getattr(self, attr)
            if job:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    # ── estado escrito pelo JWM ──
    def poll_estado(self):
        try:
            path = _estado_path()
            try:
                mtime = os.stat(path).st_mtime_ns
            except OSError:
                mtime = None
            if mtime != self._estado_mtime:
                self._estado_mtime = mtime
                novo = {}
                if mtime is not None:
                    try:
                        with open(path, encoding="utf-8") as f:
                            lido = json.load(f)
                        if _pid_vivo(lido.get("pid")) and self.pid_esperado in (None, lido.get("pid")):
                            novo = lido   # arquivo velho de outra sessão é ignorado
                    except (OSError, ValueError):
                        novo = {}
                self.estado = novo
                if self.solo and novo:
                    try:
                        self.n_ws = int(novo.get("n_ws", self.n_ws))
                        self.current = int(novo.get("ws", self.current + 1)) - 1   # "ws" é 1-based
                        self.created = {int(i) for i in novo.get("ws_used", ())}   # 0-based
                    except (TypeError, ValueError):
                        pass
                visivel = bool(novo.get("bar", True))
                if visivel != self._visivel:
                    self._visivel = visivel
                    if self.on_visibilidade:
                        self.on_visibilidade(visivel)
                if self.on_estado:
                    self.on_estado(novo)
                self._render()
            self._checar_tema()
        except tk.TclError:
            return
        self.job_estado = self.after(250, self.poll_estado)

    # ── tema ao vivo ──
    def _checar_tema(self):
        """Repinta quando o tema muda: arquivo do tema regravado ou recarga de cores do JWM (Super+Shift+C)."""
        mtime, rev = _tema_mtime(), self.estado.get("tema_rev")
        mudou = mtime != self._tema_mtime
        self._tema_mtime = mtime
        if rev is not None:
            mudou = mudou or (self._tema_rev is not None and rev != self._tema_rev)
            self._tema_rev = rev
        if mudou:
            self.recarregar_tema()

    def recarregar_tema(self):
        """Relê o tema e repinta a barra sem reiniciar nada. O painel central aberto é fechado: o próximo
        clique no sino já o abre nas cores novas."""
        if not recarregar_paleta():
            return
        if self.painel is not None:
            try:
                self.painel.fechar()
            except Exception:
                pass
            self.painel = None
        self.configure(bg=BAR_BG)
        if self.solo:
            self.winfo_toplevel().configure(bg=BAR_BG)
        self._sig = None
        self._render(force=True)

    # ── JToast: sino e painel central ──
    def poll_toast(self):
        """Lê o estado do JToast ~1x/s (o jpopup só relê o JSON quando o arquivo muda) e só redesenha se o
        que a pílula mostra mudou. Sem JToast rodando o estado é vazio: sino apagado, sem erro."""
        try:
            if jpopup:
                self.toast = jpopup.ler_estado_toast()
            t = self.toast
            badge = (int(t.get("unread") or 0), bool(t.get("critical")), bool(t.get("dnd")))
            if badge != self._badge:
                self._badge = badge
                self._render()
        except tk.TclError:
            return
        except (TypeError, ValueError):
            self._badge = (0, False, False)
        self.job_toast = self.after(1000, self.poll_toast)

    def trocar_kbd(self):
        """Alterna o layout do teclado (br <-> us); usado pelo botão do painel central."""
        def _trocar():
            novo = mudar_layout()
            if self.metrics:
                self.metrics.set_kbd(novo)
        em_thread(_trocar)

    def _alternar_painel(self):
        if not jpopup:
            return
        if self.painel is not None:
            try:
                self.painel.fechar()
            finally:
                self.painel = None
            return
        try:
            self.painel = jpopup.PainelCentral(self)
        except Exception as exc:          # o painel nunca derruba a barra
            self.painel = None
            print(f"JBar: não abriu o painel: {exc!r}", file=sys.stderr)

    def _sino(self, x, y1, y2, cor, cortado):
        """Sininho de 9x9 'pixels' (mesma linguagem dos ícones da barra)."""
        e = 2
        forma = ("...XXX...", "..XXXXX..", "..XXXXX..", ".XXXXXXX.", ".XXXXXXX.", ".XXXXXXX.",
                 "XXXXXXXXX", "........." , "...XXX...")
        x0, y0 = x, (y1 + y2) / 2 - len(forma) * e / 2
        for j, linha in enumerate(forma):
            for i, ch in enumerate(linha):
                if ch == "X":
                    self.create_rectangle(x0 + i * e, y0 + j * e, x0 + (i + 1) * e, y0 + (j + 1) * e,
                                          fill=cor, outline="")
        if cortado:     # não perturbe: risco na diagonal
            self.create_line(x0 - 2, y0 + len(forma) * e + 1, x0 + 9 * e + 2, y0 - 1, fill=cor, width=2)

    def _seg_sino(self):
        """(segmentos, fundo, cor do sino, cortado) da pílula do sino conforme o estado do JToast."""
        n, critica, dnd = self._badge
        folga = " " * max(3, math.ceil(22 / max(1, self.font.measure(" "))))
        if critica and n:
            return [(folga, DARK, False)] + [(str(min(n, 99)), DARK, True)], RED, DARK, dnd
        if n:
            return [(folga, ON_ACCENT, False)] + [(str(min(n, 99)), ON_ACCENT, True)], FOCUS, ON_ACCENT, dnd
        return [(folga, DIM, False)], PILL_BG, DIM, dnd

    # ── desenho ──
    def _medir(self, segs, clock=False):
        regular, bold = ((self.clock_font, self.clock_font_bold) if clock else (self.font, self.font_bold))
        return sum(bold.measure(t) if b else regular.measure(t) for t, _c, b in segs)

    def _capsula(self, x1, x2, y1, y2, cor):
        r = min(CORNER_R, (x2 - x1) / 2, (y2 - y1) / 2)
        if PAPEL or r <= 0:
            # Acme/carbon: retângulo seco, sem fingir pílula.
            self.create_rectangle(x1, y1, x2, y2, fill=cor, outline=LINE if PAPEL else "", width=1)
            self._formas.append((x1, y1, x2, y2))
            return
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        self.create_polygon(pts, smooth=True, fill=cor, outline="")
        self._formas.append((x1, y1, x2, y2))

    def _texto(self, x, cy, segs, clock=False):
        regular, bold_font = ((self.clock_font, self.clock_font_bold) if clock else (self.font, self.font_bold))
        for t, cor, is_bold in segs:
            selected = bold_font if is_bold else regular
            self.create_text(x, cy, text=t, fill=cor, font=selected, anchor="w")
            x += selected.measure(t)
        return x

    def _pilula(self, x, y1, y2, segs, bg=None, nome=None, dado=None, hover_bg=None):
        bg = PILL_BG if bg is None else bg      # lido na hora: a cor muda quando o tema muda
        w = self._medir(segs) + 2 * BAR_PAD
        if nome:
            self._hits.append((x, x + w, nome, dado))
        self._capsula(x, x + w, y1, y2, hover_bg if (hover_bg and self._hover == (nome, dado)) else bg)
        self._texto(x + BAR_PAD, (y1 + y2) / 2, segs)
        return w

    def _elidir(self, texto, largura):
        if largura <= 0:
            return ""
        if self.font.measure(texto) <= largura:
            return texto
        while texto and self.font.measure(texto + "…") > largura:
            texto = texto[:-1]
        return texto.rstrip() + "…" if texto else ""

    def _render(self, force=False):
        try:
            W = self.winfo_width()
        except tk.TclError:
            return
        if W <= 1:
            return
        d, est = self.dados, self.estado
        compact = W < self.COMPACT_W
        data, hora = time.strftime("%a %d %b|%H:%M:%S").lower().split("|")
        vol, muted = d.get("vol"), d.get("muted")
        if vol is None:
            vseg = [("VOL ", DIM, False), ("--", DIM, False)]
        elif muted:
            vseg = [("VOL ", DIM, False), ("mudo", RED, False)]
        else:
            vseg = [("VOL ", DIM, False), (f"{vol}%", CYAN, False)]
        right = [("vol", vseg)]
        # RAM, CPU e teclado moraram aqui; agora vivem no painel central (a barra fica limpa)
        play = d.get("play")
        if BAR_RIGHT == "minima":
            play = None
        if play and W >= 1400:   # só com espaço de sobra: o relógio nunca é espremido
            texto_faixa, tocando = play
            right.insert(0, ("play", [(equalizador(time.monotonic()) if tocando else "‖ ", GREEN if tocando else DIM, False),
                                      (curto(texto_faixa, 26), FG, False)]))
        sino_segs, sino_bg, sino_cor, sino_dnd = self._seg_sino()
        if jpopup:
            right.append(("notif", sino_segs))
        clock = ([] if compact else [(data + "  ", DIM, False)]) + [(hora, FG, True)]
        if self.solo and jipc is not None:          # dock caiu ou JDOCK=0: tudo volta sozinho
            self.com_dock = jipc.travado("jdock")
            self.gato_no_dock = self.com_dock and jipc.travado("jdock-gato")
        # Cabe tudo? Senão somem as métricas menos importantes (workspaces e relógio ficam sempre).
        wsw = 0 if self.com_dock else self.n_ws * self.TAB_W + 8
        cw = self._medir(clock, clock=True) + 2 * BAR_PAD
        livre = W - 2 * BAR_GAP - (wsw + BAR_GAP if wsw else 0) - (cw + BAR_GAP)
        manter = escolher_direita({k: self._medir(sg) + 2 * BAR_PAD + BAR_GAP for k, sg in right}, livre)
        right = [(k, sg) for k, sg in right if k in manter]
        modo_wm = est.get("mode")
        split = est.get("split")
        janelas = d.get("janelas")                 # None = sem python-xlib: volta ao título da janela ativa
        titulo = "" if (compact or janelas is not None) else (est.get("title") or "")
        sig = (self.com_dock, self.gato_no_dock, W, self.n_ws, self.current, tuple(sorted(self.created)), self.modo, modo_wm, split, titulo, self._hover, d.get("kbd"), tuple(janelas) if janelas else (),
               tuple(tuple(s) for _k, s in right), tuple(clock[:-1]), sino_bg, sino_dnd, self.painel is not None)
        if not force and sig == self._sig:
            return
        self._sig = sig

        self.delete("all")
        self._gato_itens = {}
        self._hits = []
        self._formas = []
        y1 = (self.HEIGHT - PILL_H) // 2
        y2 = y1 + PILL_H
        cy = (y1 + y2) / 2

        # ── esquerda: UMA pílula com workspaces + ícones; depois os modos ──
        modos = []
        if modo_wm:
            modos.append(([(f" {modo_wm.upper()} ", DARK, True)], MODE))
        if self.modo:
            modos.append(([(f" {self.modo} ", DARK, True)], YELLOW))
        if split:
            modos.append(([("split ", DIM, False), (split, YELLOW, True)], None))
        self._ws_itens = ()
        lista = janelas or []
        soma = sum(self._medir(sg) + 2 * BAR_PAD for _k, sg in right)
        direita_ini = W - BAR_GAP - soma - (len(right) - 1) * BAR_GAP if right else W
        cx, n_ic, n_mod = orcamento_barra(W, BAR_GAP, cw, direita_ini, wsw,
                                          [self._medir(s) + 2 * BAR_PAD for s, _b in modos],
                                          self.ICON_W, len(lista), relogio=BAR_CLOCK)
        x = BAR_GAP
        pw = largura_esquerda(wsw, n_ic, self.ICON_W)
        if pw:
            self._capsula(x, x + pw, y1, y2, PILL_BG)
            for i in range(self.n_ws if wsw else 0):
                tx1 = x + 4 + i * self.TAB_W
                tx2 = tx1 + self.TAB_W
                if self._hover == ("tab", i) and i != self.current:
                    self._capsula(tx1 + 1, tx2 - 1, y1 + 3, y2 - 3, PILL_HOVER)
                if i != self.current:      # pontinho: colorido se tem janela, miúdo se está vazio
                    cores = (BLUE, GREEN, YELLOW, RED)
                    cheio = i in self.created
                    self._ponto((tx1 + tx2) / 2, cy, 4 if cheio else 2, cores[i % 4] if cheio else DIM)
                self._hits.append((tx1, tx2, "tab", i))
            if wsw and 0 <= self.current < self.n_ws:
                self._marcador_ws(x + 4 + (self.current + 0.5) * self.TAB_W, cy)
            ix0 = x + (wsw - 4 if wsw else 4)
            for i, (wid, klass, ativa, tit) in enumerate(lista[:n_ic]):
                ix = ix0 + i * self.ICON_W
                if ativa or self._hover == ("app", wid):
                    self._capsula(ix + 1, ix + self.ICON_W - 1, y1 + 3, y2 - 3, PILL_HOVER)
                self._icone(ix + self.ICON_W / 2, cy - 1, klass, tit)
                if ativa:
                    self.create_rectangle(ix + 7, y2 - 6, ix + self.ICON_W - 7, y2 - 4, fill=FOCUS, outline="")
                self._hits.append((ix, ix + self.ICON_W, "app", wid))
            x += pw + BAR_GAP
        for segs, bg in modos[:n_mod]:
            x += self._pilula(x, y1, y2, segs, bg=bg) + BAR_GAP
        esquerda_fim = x

        # ── direita: métricas, da ponta para dentro ──
        x = W - BAR_GAP
        for key, segs in reversed(right):
            w = self._medir(segs) + 2 * BAR_PAD
            x -= w
            self._hits.append((x, x + w, key, None))
            if key == "notif":
                quente = self._hover == ("notif", None) and sino_bg == PILL_BG
                aberto = self.painel is not None and sino_bg == PILL_BG
                self._capsula(x, x + w, y1, y2, PILL_HOVER if (quente or aberto) else sino_bg)
                self._texto(x + BAR_PAD, cy, segs)
                self._sino(x + BAR_PAD, y1, y2, sino_cor if not aberto else FG, sino_dnd)
                x -= BAR_GAP
                continue
            self._capsula(x, x + w, y1, y2, PILL_HOVER if (key in ("vol", "play") and self._hover == (key, None)) else PILL_BG)
            self._texto(x + BAR_PAD, cy, segs)
            x -= BAR_GAP
        direita_ini = x + BAR_GAP

        # ── relógio: centro ou direita, conforme o tema ──
        self._hits.append((cx, cx + cw, "clock", None))
        self._capsula(cx, cx + cw, y1, y2, PILL_HOVER if self._hover == ("clock", None) else PILL_BG)
        hx = self._texto(cx + BAR_PAD, cy, clock[:-1], clock=True)
        self._desenhar_hora(hx, cy, hora)
        relogio_ini = cx

        # ── sem python-xlib (janelas None): título da janela ativa entre os modos e o relógio ──
        if titulo:
            disp = relogio_ini - BAR_GAP - esquerda_fim - 2 * BAR_PAD
            txt = self._elidir(titulo, disp)
            if txt and disp > 40:
                esquerda_fim += self._pilula(esquerda_fim, y1, y2, [(txt, FG, False)]) + BAR_GAP

        # ── espaço vazio (para a gata): antes e depois do relógio; fica com o maior ──
        vazios = [(esquerda_fim + BAR_GAP, relogio_ini - BAR_GAP)]
        if relogio_ini != direita_ini:
            vazios.append((relogio_ini + cw + BAR_GAP, direita_ini - BAR_GAP))
        melhor = max(vazios, key=lambda v: v[1] - v[0])
        self._livre = melhor if melhor[1] - melhor[0] > 0 else None
        self._desenhar_gato()

    # ── pontinhos dos workspaces ──
    def _ponto(self, cx, cy, r, cor):
        """'Círculo' de pixels: duas barras cruzadas."""
        p = max(1, r // 2)
        return (self.create_rectangle(cx - r, cy - r + p, cx + r, cy + r - p, fill=cor, outline=""),
                self.create_rectangle(cx - r + p, cy - r, cx + r - p, cy + r, fill=cor, outline=""))

    def _forma_ws(self, x, estica=0.0):
        meia, a, p, cy = 9 + estica, 5, 2, self._ws_cy
        a_, b_ = self._ws_itens
        self.coords(a_, x - meia, cy - a + p, x + meia, cy + a - p)
        self.coords(b_, x - meia + p, cy - a, x + meia - p, cy + a)
        self._ws_x = x

    def _marcador_ws(self, alvo, cy):
        """Marcador do workspace ativo: um item só, que desliza (e estica) até o novo lugar."""
        self._ws_cy = cy
        self._ws_itens = self._ponto(0, cy, 4, FOCUS)
        if self._ws_x is None:
            self._ws_x = self._ws_alvo = alvo
        self._forma_ws(self._ws_x)
        if alvo != self._ws_alvo:
            self._ws_alvo, de = alvo, self._ws_x

            def passo(t):
                if self._ws_itens:
                    self._forma_ws(de + (alvo - de) * t, estica=min(10, abs(alvo - de) / 4) * 4 * t * (1 - t))

            self.anim.ir("ws", 220, passo)

    # ── relógio com segundos: só o dígito que mudou se mexe ──
    def _desenhar_hora(self, x, cy, hora):
        self._hora_itens, self._hora_txt = [], hora
        for i, c in enumerate(hora):
            cor = DIM if i > 4 else FG
            xi = x + self.clock_font_bold.measure(hora[:i])
            novo = self.create_text(xi, cy, text=c, fill=cor, font=self.clock_font_bold, anchor="w")
            velho = self.create_text(xi, cy, text="", fill=cor, font=self.clock_font_bold, anchor="w")
            self._hora_itens.append((novo, velho, xi, cy, cor))

    def _acertar_hora(self):
        if not (self._visivel and getattr(self, "_hora_itens", None)):
            return
        hora = time.strftime("%H:%M:%S")
        antes, self._hora_txt = self._hora_txt, hora
        for i, (a, b) in enumerate(zip(antes, hora)):
            if a != b:
                self._trocar_digito(i, a, b)

    def _tick_relogio(self):
        try:
            self._acertar_hora()
        except tk.TclError:
            return
        except Exception as exc:          # o relógio nunca para
            print(f"JBar: relógio: {exc!r}", file=sys.stderr)
        self.job_relogio = self.after(int((1 - time.time() % 1) * 1000) + 5, self._tick_relogio)

    def _trocar_digito(self, i, antigo, novo_c):
        # Sem mistura de cor e sem dígito velho por cima: misturar com o
        # fundo azulado da pílula fazia o dígito nascer azul e os dois
        # sobrepostos viravam glitch; a cor cheia só no fim fazia a
        # virada do minuto parecer atrasada. O dígito novo nasce na cor
        # final e só desliza poucos pixels, sozinho e legível na hora.
        novo, velho, x, cy, cor = self._hora_itens[i]
        self.itemconfigure(velho, text="")
        self.itemconfigure(novo, text=novo_c, fill=cor)
        self.coords(novo, x, cy + 4)

        def passo(t):
            self.coords(novo, x, cy + 4 * (1 - t))

        self.anim.ir(("digito", i), 120, passo)

    ICON_W = 30
    ICON_ESC = 2

    def _icone(self, cx, cy, klass, titulo=""):
        nome = icone_de(klass, titulo)
        e = self.ICON_ESC
        if nome == "generico":
            r = 9
            self._capsula(cx - r, cx + r, cy - r, cy + r, LINE)
            self.create_text(cx, cy, text=inicial_de(klass), fill=FG, font=self.font_bold)
            return
        linhas, cores = ICONES[nome]
        x0, y0 = cx - len(linhas[0]) * e / 2, cy - len(linhas) * e / 2
        for j, linha in enumerate(linhas):
            for i, ch in enumerate(linha):
                cor = cores.get(ch)
                if cor:
                    self.create_rectangle(x0 + i * e, y0 + j * e, x0 + (i + 1) * e, y0 + (j + 1) * e,
                                          fill=cor, outline="")

    # ── mouse ──
    def _hit_em(self, x):
        for x1, x2, nome, dado in self._hits:
            if x1 <= x <= x2:
                return nome, dado
        return None

    def _set_hover(self, h):
        if h != self._hover:
            self._hover = h
            self.configure(cursor="hand2" if h else "")
            self._render()

    def _on_motion(self, e):
        h = self._hit_em(e.x)
        self._set_hover(h if h and h[0] in ("tab", "vol", "kbd", "play", "app", "notif", "clock") else None)

    def _on_click(self, e):
        box = self._gato_box
        if self.gato and box and box[0] <= e.x <= box[2] and box[1] - 8 <= e.y <= box[3]:
            self.gato.carinho()                          # clicou na gata: coração
            self._desenhar_gato()
            return
        h = self._hit_em(e.x)
        if not h:
            return
        if h[0] == "tab":
            self.on_select(h[1])
        elif h[0] == "vol":
            em_thread(toggle_mute)
        elif h[0] == "play":
            em_thread(controlar_player, "play-pause")
        elif h[0] == "app":
            ativar_janela(h[1])
        elif h[0] in ("notif", "clock"):
            self._alternar_painel()

    COR_GATO = {"B": FG, "D": DIM, "E": DARK, "N": RED, "Z": CYAN, "H": RED}

    _saude_t = 0.0

    def _desenhar_gato(self):
        self._pintar_gato()
        self._publicar_forma()

    def _publicar_forma(self):
        rects = [f for c in self._formas for f in faixas_capsula(*c)] + self._formas_gato
        if rects != self._forma_pub and self.on_forma and rects:
            self._forma_pub = rects
            self.on_forma(rects)

    def _pintar_gato(self):
        # Reusa os retangulos do sprite: apagar e recriar cada pixel a cada
        # passo gerava centenas de eventos de dano por segundo no servidor X
        # (medido com TPC_DEBUG: JBar 90-360 eventos/s), afogando o compositor.
        if hasattr(self.gato, "escala"):
            return self._pintar_gata_hd()
        itens = getattr(self, "_gato_itens", None)
        if itens is None:
            itens = self._gato_itens = {}
        self._formas_gato = []
        self._gato_box = None
        g = self.gato
        if self.gato_no_dock or not g or not g.visivel or not self._livre:
            for item in itens.values():
                self.itemconfigure(item, state="hidden")
            return
        e = self.escala_gato
        base = (self.HEIGHT + PILL_H) // 2 - 3          # "chão": perto do fundo das pílulas
        topo = base - jcat.ALT * e
        x0 = int(g.x)
        cores = jcat.CORES_GATINHA if g.skin == "gatinha" else self.COR_GATO
        vistos = set()
        for col, lin, ch in g.pixels():
            cor = cores.get(ch)
            if not cor:
                continue
            chave = (col, lin)
            vistos.add(chave)
            px, py = x0 + col * e, topo + lin * e
            self._formas_gato.append((int(px), int(py), e, e))
            item = itens.get(chave)
            if item is None:
                itens[chave] = self.create_rectangle(
                    px, py, px + e, py + e, fill=cor, outline="", tags="gato")
            else:
                if tuple(self.coords(item)) != (px, py, px + e, py + e):
                    self.coords(item, px, py, px + e, py + e)
                if self.itemcget(item, "fill") != cor:
                    self.itemconfigure(item, fill=cor)
                if self.itemcget(item, "state") == "hidden":
                    self.itemconfigure(item, state="normal")
        for chave, item in itens.items():
            if chave not in vistos and self.itemcget(item, "state") != "hidden":
                self.itemconfigure(item, state="hidden")

        self._gato_box = (x0, topo, x0 + g.largura * e, base)

    def _pintar_gata_hd(self):
        """Uma imagem por quadro em vez de mil retângulos (menos dano no X)."""
        itens = getattr(self, "_gato_itens", None)
        if itens is None:
            itens = self._gato_itens = {}
        self._formas_gato, self._gato_box = [], None
        g = self.gato
        if self.gato_no_dock or not g.visivel or not self._livre:
            for item in itens.values():
                self.itemconfigure(item, state="hidden")
            return
        pixels = g.pixels()
        chave = frozenset(pixels)
        cache = self.__dict__.setdefault("_gata_imgs", {})
        if chave not in cache:
            if len(cache) > 300:
                cache.clear()
            img, rects = tk.PhotoImage(master=self, width=g.largura, height=jhd.ALT), []
            for x, y, n, c in jhd.faixas(pixels):
                img.put(jhd.CORES[c], to=(x, y, x + n, y + 1))
                rects.append((x, y, n, 1))
            cache[chave] = (img, rects)
        img, rects = cache[chave]
        x0, topo = int(g.x), max(0, (self.HEIGHT - jhd.ALT) // 2)
        self._formas_gato = [(x0 + x, topo + y, n, h) for x, y, n, h in rects]
        self._gato_box = (x0, topo, x0 + g.largura, topo + jhd.ALT)
        if "hd" not in itens:
            itens["hd"] = self.create_image(x0, topo, anchor="nw", image=img, tags="gato")
        else:
            self.coords(itens["hd"], x0, topo)
            self.itemconfigure(itens["hd"], image=img, state="normal")

    def _tick_gato(self):
        try:
            agora = time.monotonic()
            dt, self._gato_t = agora - self._gato_t, agora
            if self._livre and self._visivel:
                tocando = bool((self.dados.get("play") or (None, False))[1])
                if jsaude and agora - self._saude_t >= 5:
                    self._saude_t = agora
                    jsaude.atualizar(self.gato)
                self.gato.passo(dt, self._livre[0], self._livre[1], self.escala_gato, tocando)
                self._desenhar_gato()
            else:
                for item in getattr(self, "_gato_itens", {}).values():
                    self.itemconfigure(item, state="hidden")
        except tk.TclError:
            return
        except Exception:          # enfeite: nunca derruba a barra
            pass
        # a detalhada anima a ~16 quadros/s; dormindo pode ir devagar
        rapido = hasattr(self.gato, "escala") and self.gato.estado != "dorme"
        self.job_gato = self.after(60 if rapido else 120, self._tick_gato)

    def _on_scroll(self, e, direcao):
        h = self._hit_em(e.x)
        if h and h[0] == "vol":
            em_thread(adjust_volume, direcao)
        elif h and h[0] == "play":
            em_thread(controlar_player, "next" if direcao > 0 else "previous")

    # ── atualização (só lê o snapshot; nada bloqueante aqui) ──
    def refresh(self):
        try:
            self.dados = self.metrics.snapshot() if self.metrics else {}
            self._render()
            self._acertar_hora()      # reserva: mesmo sem o timer do relógio, atraso máximo de 250 ms
        except tk.TclError:
            return
        self.job = self.after(250, self.refresh)


SOLO_CHECK_MS = 2000   # de quanto em quanto tempo confere se o JWM ainda existe


def main_solo(wm_pid=None):
    """JBar como janela própria (modo clean do JWM): sem moldura, na faixa do rodapé do monitor primário.

    override_redirect: o JWM não gerencia a janela (sem foco, sem mosaico, sem borda). Quem decide
    onde ela fica e se aparece é o JWM, pelo jwm-state.json (bar_rect e bar, este último com Super+Shift+B).
    """
    root = tk.Tk()
    root.title("JBar")
    root.configure(bg=BAR_BG)
    root.overrideredirect(True)
    try:
        root.wm_attributes("-type", "dock")   # o picom não arredonda os cantos nem põe sombra em "dock"
    except tk.TclError:
        pass
    root.withdraw()
    metrics = Metrics()
    metrics.start()
    ctl = {"rect": None, "visivel": False}
    recorte = RecorteX(root)

    def aplicar(est):
        rect = est.get("bar_rect")
        try:
            x, y, w, h = (int(v) for v in rect)
        except (TypeError, ValueError):
            rect = None
        if not est.get("bar", True) or rect is None:
            if ctl["visivel"]:
                root.withdraw()
                ctl["visivel"] = False
            return
        if [x, y, w, h] != ctl["rect"]:
            root.geometry(f"{w}x{h}+{x}+{y}")
            ctl["rect"] = [x, y, w, h]
        if not ctl["visivel"]:
            root.deiconify()
            root.lift()
            ctl["visivel"] = True
            root.update_idletasks()
            recorte.enviar()

    barra = StatusBar(root, 4, pedir_workspace, on_estado=aplicar, solo=True, pid_esperado=wm_pid)
    barra.pack(fill=tk.BOTH, expand=True)
    barra.on_forma = recorte.aplicar
    barra.start(metrics)

    def sair():
        barra.stop()
        metrics.stop()
        root.destroy()

    def vigiar():
        if wm_pid is not None and not _pid_vivo(wm_pid):   # o JWM acabou: a barra não fica órfã
            sair()
            return
        root.after(SOLO_CHECK_MS, vigiar)

    root.after(SOLO_CHECK_MS, vigiar)
    root.mainloop()


def _teste():
    """Teste isolado da barra."""
    root = tk.Tk()
    root.title("JBar")
    root.geometry("900x60")
    root.configure(bg=DARK)
    m = Metrics()
    m.start()
    bar = StatusBar(root, 4, lambda i: bar.set_workspaces(i, {0, i}))
    bar.pack(fill=tk.X)
    bar.set_workspaces(0, {0})
    bar.start(m)
    root.mainloop()


class _Argumentos(argparse.ArgumentParser):
    def error(self, message):
        print("JBar: argumentos inválidos (veja --help)", file=sys.stderr)
        raise SystemExit(2)


def _cli(args) -> int:
    if "-h" in args or "--help" in args:
        print("uso: jcore/JBar.py [-h] [--solo [--wm-pid N]]\n"
              "  sem opções   teste isolado da barra\n"
              "  --solo       janela própria (modo clean do JWM)\n"
              "  --wm-pid N   encerra junto com o JWM de PID N (com --solo)")
        return 0
    ap = _Argumentos(add_help=False, allow_abbrev=False)
    ap.add_argument("--solo", action="store_true")
    ap.add_argument("--wm-pid", type=int, default=None)
    opts, resto = ap.parse_known_args(args)
    flags = [a for a in resto if a.startswith("-") and a != "-"]
    if flags:
        print(f"JBar: opção desconhecida: {flags[0]} (veja --help)", file=sys.stderr)
        return 2
    if opts.solo and resto:
        ap.error("argumento sobrando")
    try:
        if opts.solo:
            main_solo(opts.wm_pid)
        else:
            _teste()
    except tk.TclError as exc:
        if not str(exc).startswith(("no display name", "couldn't connect to display")):
            raise
        print("JBar: sem interface gráfica (DISPLAY ausente ou inacessível).", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
