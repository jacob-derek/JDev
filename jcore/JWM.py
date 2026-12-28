#!/usr/bin/env python3
"""JWM — um window manager X11 minimalista para o ecossistema J.

- JDesk é tratado como desktop de fundo, sem decoração e sempre atrás.
- Janelas normais usam mosaico em árvore (divisões h/v, estilo Sway), com modo flutuante opcional.
- Alt fica reservado ao JDesk/JTerm; os atalhos globais usam Super (tecla Windows).

Este é um WM X11 real: não roda dentro de Sway/Wayland nem junto de outro WM.
"""
from __future__ import annotations

import argparse
import importlib
import json
import logging
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from jcore.jmonitores import deslocamentos as _deslocamentos_monitores
from jcore.jmonitores import prender_na_uniao as _prender_na_uniao
from jcore.jtile import Arvore, vizinho  # mosaico em árvore
try:  # sons da interface (opcional): sem o jsom.py/assets, silêncio
    from jcore import jsom
    _tocar = jsom.tocar
    _tocar_mosaico = jsom.tocar_mosaico
except ImportError:
    def _tocar(_nome):
        return False

    def _tocar_mosaico(_direcao):
        return False

try:
    from Xlib import X, XK, Xutil, display, error, protocol
except ImportError as exc:
    print("JWM precisa do pacote Python python-xlib.", file=sys.stderr)
    print("No Void, procure com: xbps-query -Rs python3-xlib", file=sys.stderr)
    print("Alternativa: python3 -m pip install --user python-xlib", file=sys.stderr)
    raise SystemExit(2) from exc

APP_DIR = Path(__file__).resolve().parent.parent
try:  # RandR sem subprocess (jrandr.py ao lado); sem ele o JWM cai no `xrandr` de antes
    import jcore.jrandr as jrandr  # noqa: E402
    import jcore.jcrtc as jcrtc  # noqa: E402  (estado por saída: nome, conectada, ativa)
except ImportError:
    jrandr = jcrtc = None
try:  # paleta compartilhada (opcional): sem o jtheme.py ao lado vale o Tokyo Night embutido
    import jcore.jtheme as _T  # noqa: E402
except ImportError:
    from types import SimpleNamespace as _NS
    _T = _NS(PANE_BG="#1a1b26", BORDER="#56566e", FOCUS="#b04a67", FLOAT="#e0af68", MODE="#9ece6a",
             GAP=8, OUTER_GAP=8, BAR_H=44, BORDER_W=2)
LOG_PATH = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "jwm.log"
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
LOG_LIMITE = 1_000_000   # bytes; jwm.log + jwm.log.1 ficam em ~2 MB


def _girar_log() -> None:
    """Passou do teto: a cauda vai para jwm.log.1 e o jwm.log é zerado NO LUGAR. Não renomeia porque o
    JDesk, a JBar e os apps abertos seguem com o arquivo aberto em append e continuariam no .1."""
    try:
        if LOG_PATH.stat().st_size <= LOG_LIMITE:
            return
        with open(LOG_PATH, "rb") as f:
            f.seek(-LOG_LIMITE, os.SEEK_END)
            cauda = f.read(LOG_LIMITE)
        LOG_PATH.with_name(LOG_PATH.name + ".1").write_bytes(cauda)
        os.truncate(LOG_PATH, 0)
    except OSError:
        pass


_girar_log()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOG_PATH), logging.StreamHandler()],
)
log = logging.getLogger("JWM")

# Paleta e medidas vêm do jtheme (a mesma da JBar, do JTerm e do JDesk).
# Tokyo Night-inspired, simples: sem sombras nem animações aqui; isso é com o picom.
COLOR_BG = _T.PANE_BG
COLOR_BORDER = _T.BORDER
COLOR_FOCUS = _T.FOCUS
COLOR_FLOAT = _T.FLOAT
COLOR_MODE = _T.MODE     # borda da janela ativa enquanto o modo resize está ligado
BORDER = _T.BORDER_W
# Fade da cor da borda ao ganhar/perder foco (JWM_ANIM=0 desliga; JWM_ANIM_MS muda a duração).
ANIM = os.environ.get("JWM_ANIM", "1").strip().lower() not in {"0", "no", "false", "off"}

try:
    ANIM_S = max(0.04, min(0.6, int(os.environ.get("JWM_ANIM_MS", "140")) / 1000))
except ValueError:
    ANIM_S = 0.14


def _misturar(a: str, b: str, t: float) -> str:
    """Cor entre a e b (#rrggbb), t de 0 a 1 (o mesmo cálculo do jtheme.misturar)."""
    t = max(0.0, min(1.0, t))
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ca, cb, strict=True))

GAP = _T.GAP         # espaço entre janelas em mosaico
OUTER = _T.OUTER_GAP  # espaço entre o mosaico e a borda do monitor
PORTRAIT_ROWS = True  # monitor em pé (altura > largura): janelas empilhadas em linhas, não lado a lado
DESK_TENTATIVAS, DESK_JANELA = 3, 60   # JDesk: reinicia até 3 vezes por minuto, depois desiste
JDESK_BAR = _T.BAR_H  # faixa da barra do JDesk, no RODAPÉ do monitor primário (Super+Shift+B esconde)
STATE_PATH = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "jwm-state.json"
JDEV_CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "jdev"  # cortina/pronto dos passarinhos
try:  # teto de janelas por workspace (JWM_MAX_JANELAS=0 desliga). Diálogos não contam.
    MAX_JANELAS = max(0, int(os.environ.get("JWM_MAX_JANELAS", "8")))
except ValueError:
    MAX_JANELAS = 8
# Janelas novas nascem flutuantes (centralizadas, em cascata); Super+Espaço decide se viram mosaico.
# JWM_ABRIR=mosaico volta ao comportamento antigo (nascer já no mosaico).
ABRIR_FLUTUANTE = os.environ.get("JWM_ABRIR", "flutuante").strip().lower() not in {"mosaico", "tile", "tiling"}
MIN_W = 180
MIN_H = 100
DEFAULT_MASTER_RATIO = 0.80
RATIO_STEP = 0.04
WEIGHT_STEP = 0.12
MOVE_STEP = 10
BARRA_EM_FULLSCREEN = os.environ.get("JWM_BARRA_EM_TELA_CHEIA", "0").strip().lower() in {"1", "yes", "true", "on"}
DRAG_MIN = 5            # px que o mouse precisa andar com Super apertado para valer como arraste
RESIZE_STEP = 20
CHECK_FILHOS = 2.0      # JDesk/JBar morreram? (Popen.poll é só um waitpid: custo desprezível)
RANDR_DEBOUNCE = 0.4    # espera os eventos RandR assentarem (o monitor oscila ao ligar) antes de reagir
LAYOUT_SCRIPT = APP_DIR / "jwm-layout"
# Padrão: foco por teclado/clique, nunca só por passar o ponteiro.
# Para reativar o comportamento antigo: JWM_FOCUS_FOLLOWS_MOUSE=1.
FOCUS_FOLLOWS_MOUSE = os.environ.get("JWM_FOCUS_FOLLOWS_MOUSE", "0").strip().lower() in {"1", "yes", "true", "on"}


def _enviar_toast(titulo: str, corpo: str) -> None:
    """Notificação via D-Bus (quem mostra é o JToast). Roda numa thread: nunca trava o WM."""
    try:
        from jeepney import DBusAddress, new_method_call
        from jeepney.io.blocking import open_dbus_connection
        addr = DBusAddress("/org/freedesktop/Notifications", bus_name="org.freedesktop.Notifications",
                           interface="org.freedesktop.Notifications")
        msg = new_method_call(addr, "Notify", "susssasa{sv}i", ("JWM", 0, "", titulo, corpo, [], {}, 5000))
        conn = open_dbus_connection(bus="SESSION")
        try:
            conn.send_and_get_reply(msg, timeout=2)
        finally:
            conn.close()
    except Exception:
        log.debug("não consegui enviar o aviso ao JToast", exc_info=True)


def _jscreens_aberto() -> bool:
    """O JScreens está aberto? Então quem desligou uma saída foi o usuário: não religar por cima."""
    lock = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "jscreens.lock")
    try:
        os.kill(int(Path(lock).read_text().strip()), 0)
    except (OSError, ValueError):
        return False
    return True


@dataclass
class Client:
    window: object
    wid: int
    title: str = ""
    wm_class: str = ""
    workspace: int = 0
    floating: bool = False
    fullscreen: bool = False
    was_floating: bool = False
    mapped_by_wm: bool = False
    dialog: bool = False      # diálogo/transitória: não conta no teto de janelas
    auto: bool = False        # flutuante posicionada pelo JWM: ignora os pedidos de posição/tamanho do app
    ign: int = 0              # quantos pedidos do app foram ignorados (só para logar o primeiro)
    weight: float = 1.0
    monitor: int = 0
    geom: tuple[int, int, int, int] = (80, 80, 800, 600)
    border_hex: str = ""      # cor da borda neste instante (o fade parte dela)
    casa: Optional[tuple] = None  # (saída, x, y, w, h relativos): monitor que sumiu, para voltar quando religar
    fixo: bool = False        # WM_NORMAL_HINTS com min == max: não estica nem entra no mosaico
    antes_fs: Optional[tuple] = None  # (x, y, w, h) relativos ao monitor, antes da tela cheia


@dataclass
class Workspace:
    clients: list[int] = field(default_factory=list)
    master_ratio: float = DEFAULT_MASTER_RATIO   # (legado; o mosaico em árvore guarda a proporção em cada divisão)
    trees: dict = field(default_factory=dict)    # monitor -> Arvore
    next_orient: Optional[str] = None            # "h"/"v": como a PRÓXIMA janela divide (Super+B / Super+V)


class JWM:
    """Small reparenting-free ICCCM/EWMH window manager for X11."""

    def __init__(self, jdesk: bool = False, solo_bar: bool = True, bare: bool = False):
        self.dpy = display.Display()
        self.dpy.set_error_handler(self._xerror)
        self.screen = self.dpy.screen()
        self.root = self.screen.root
        self.width = self.screen.width_in_pixels
        self.height = self.screen.height_in_pixels
        self.monitors: list[tuple[int, int, int, int]] = [(0, 0, self.width, self.height)]
        self.active_monitor = 0
        self._nomes_rect: dict[tuple, str] = {}        # retângulo -> nome da saída (última leitura RandR)
        self.mon_names: list[Optional[str]] = []       # nome de cada item de self.monitors
        self._falhas_randr = 0                         # leituras seguidas que falharam (limita as novas tentativas)
        self.desk_monitor = 0   # índice do monitor primário: onde mora o JDesk
        self._outputs_sig: Optional[tuple] = None
        self._layout_proc: Optional[subprocess.Popen] = None
        self.clients: dict[int, Client] = {}
        self.workspaces = [Workspace() for _ in range(4)]
        self.current_ws = 0
        self.active: Optional[int] = None
        self.mru: list[int] = []  # ids por recência de foco (a mais recente por último)
        self.desktop_id: Optional[int] = None
        self.ignored_unmaps: dict[int, int] = {}
        self.running = True
        self.drag: Optional[dict] = None
        self.desktop_proc: Optional[subprocess.Popen] = None
        self._desk_quedas: list[float] = []     # instantes (monotonic) das últimas quedas do JDesk
        self.solo_bar = solo_bar                       # modo padrão: sem JDesk, a JBar como janela própria
        self.bare = bare                               # --bare: nenhum extra (passarinhos, avisos)
        self.bar_proc: Optional[subprocess.Popen] = None
        self.bar_solo = False                          # a JBar solo está rodando (a faixa do rodapé é reservada)
        self.key_names: dict[int, str] = {}
        self.mode: Optional[str] = None   # None | "resize"
        self.bar_visible = True           # faixa da JBar reservada no rodapé?
        self._state_json = ""
        self.start_jdesk = jdesk
        self.lock_masks = (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask)
        self.a = {name: self.dpy.intern_atom(name) for name in (
            "WM_PROTOCOLS", "WM_DELETE_WINDOW", "WM_STATE", "WM_NAME", "WM_CLASS",
            "UTF8_STRING", "_NET_SUPPORTED", "_NET_SUPPORTING_WM_CHECK", "_NET_WM_NAME",
            "_NET_WM_WINDOW_TYPE", "_NET_WM_WINDOW_TYPE_DESKTOP", "_NET_WM_WINDOW_TYPE_DIALOG",
            "_NET_WM_WINDOW_TYPE_UTILITY", "_NET_WM_WINDOW_TYPE_SPLASH", "_NET_WM_WINDOW_TYPE_DOCK",
            "_NET_WM_WINDOW_TYPE_NOTIFICATION",
            "_NET_WM_STATE", "_NET_WM_STATE_FULLSCREEN", "_NET_ACTIVE_WINDOW", "_NET_CLIENT_LIST",
            "_NET_CLIENT_LIST_STACKING", "_NET_NUMBER_OF_DESKTOPS", "_NET_CURRENT_DESKTOP",
            "_NET_WM_DESKTOP", "_NET_DESKTOP_NAMES", "_NET_WORKAREA", "_NET_CLOSE_WINDOW",
            "_NET_WM_PID", "_NET_WM_STRUT", "_NET_WM_STRUT_PARTIAL", "UTF8_STRING", "WM_NORMAL_HINTS",
        )}
        self.pix_focus = self._color(COLOR_FOCUS)
        self.pix_border = self._color(COLOR_BORDER)
        self.pix_float = self._color(COLOR_FLOAT)
        self.pix_mode = self._color(COLOR_MODE)
        self.pix_bg = self._color(COLOR_BG)
        self._pix_cache: dict[str, int] = {}
        self._anim: dict[int, list] = {}      # wid -> [inicio, cor_de, cor_para, cliente]
        self._recarga: Optional[dict] = None   # recarga de cores em curso (esperando a cortina dos passarinhos)
        self._pedir_recarga = False            # SIGUSR1 chegou
        self.tema_rev = 0                      # sobe a cada recarga de cores; a JBar repinta quando muda
        self._ultimo_aviso = 0.0
        self._sig_r: Optional[int] = None
        self.docks: set[int] = set()                 # janelas DOCK override-redirect (JDock): ficam no topo
        self._randr_base: Optional[int] = None       # 1º evento da extensão RandR (None = sem RandR)
        self._monitores_em: Optional[float] = None   # quando reler os monitores (debounce dos eventos)
        self._claim_root()
        self._setup_randr()
        self._setup_ewmh()
        self._grab_keys()
        self._refresh_size()
        self._refresh_monitors()
        self._outputs_sig = self._connected_signature()
        self._scan_existing_windows()
        if self.start_jdesk:
            self._start_desktop()
        elif self.solo_bar:
            self._start_solo_bar()
        log.info("JWM iniciado em %dx%d; log: %s", self.width, self.height, LOG_PATH)
        # A intro não toca aqui: quem toca é o jbirds, junto do bando voando.

    def _xerror(self, exc, request) -> None:
        # Clientes GUI podem destruir suas janelas entre um evento e o próximo.
        # BadWindow/BadDrawable nessa corrida é normal; não deve encerrar o WM.
        if isinstance(exc, (error.BadWindow, error.BadDrawable)):
            return
        log.warning("Erro de protocolo X11 (%s), request=%s", exc, getattr(request, "_request", request))

    def _color(self, color: str) -> int:
        try:
            return self.screen.default_colormap.alloc_named_color(color).pixel
        except Exception:
            return self.screen.black_pixel

    def _claim_root(self) -> None:
        try:
            self.root.change_attributes(
                event_mask=(X.SubstructureRedirectMask | X.SubstructureNotifyMask |
                            X.PropertyChangeMask | X.KeyPressMask | X.StructureNotifyMask)
            )
            self.dpy.sync()
        except error.BadAccess as exc:
            print("JWM: outro window manager já controla este display X11.", file=sys.stderr)
            print("Saia do Sway/Cinnamon/outro WM ou teste numa sessão Xorg/Xephyr separada.", file=sys.stderr)
            raise SystemExit(1) from exc

    def _setup_randr(self) -> None:
        """Monitor ligado/desligado/reconfigurado chega como evento no socket do X: zero polling."""
        if jrandr is None:
            log.warning("jrandr.py não encontrado: sem detecção automática de monitores")
            return
        try:
            if not self.dpy.has_extension("RANDR"):
                return
            self._randr_base = self.dpy.query_extension("RANDR").first_event
            self.root.xrandr_select_input(jrandr.EVENTOS)
        except Exception:
            self._randr_base = None
            log.warning("RandR indisponível: sem detecção automática de monitores", exc_info=True)

    def _setup_ewmh(self) -> None:
        self.wm_check = self.root.create_window(0, 0, 1, 1, 0, X.CopyFromParent, X.InputOutput)
        utf8 = self.a["UTF8_STRING"]
        self.wm_check.change_property(self.a["_NET_WM_NAME"], utf8, 8, b"JWM")
        self.root.change_property(self.a["_NET_SUPPORTING_WM_CHECK"], Xatom_window(), 32, [self.wm_check.id])
        self.wm_check.change_property(self.a["_NET_SUPPORTING_WM_CHECK"], Xatom_window(), 32, [self.wm_check.id])
        supported = [
            "_NET_SUPPORTING_WM_CHECK", "_NET_WM_NAME", "_NET_WM_STATE",
            "_NET_WM_STATE_FULLSCREEN", "_NET_ACTIVE_WINDOW", "_NET_CLIENT_LIST",
            "_NET_CLIENT_LIST_STACKING", "_NET_NUMBER_OF_DESKTOPS", "_NET_CURRENT_DESKTOP",
            "_NET_WM_DESKTOP", "_NET_DESKTOP_NAMES", "_NET_WORKAREA", "_NET_CLOSE_WINDOW",
        ]
        self.root.change_property(self.a["_NET_SUPPORTED"], Xatom_atom(), 32,
                                  [self.a[name] for name in supported])
        self.root.change_property(self.a["_NET_NUMBER_OF_DESKTOPS"], Xatom_cardinal(), 32, [4])
        self.root.change_property(self.a["_NET_CURRENT_DESKTOP"], Xatom_cardinal(), 32, [0])
        self.root.change_property(self.a["_NET_DESKTOP_NAMES"], utf8, 8, b"J|WEB|CODE|MISC\0")
        self.root.change_property(self.a["_NET_WORKAREA"], Xatom_cardinal(), 32,
                                  [0, 0, self.width, self.height] * 4)
        self._update_client_list()

    def _start_desktop(self) -> None:
        script = APP_DIR / "jcore" / "JDesk.py"
        if not script.is_file():
            log.warning("JDesk.py não encontrado em %s; JWM será iniciado sem desktop J.", APP_DIR)
            return
        try:
            self.desktop_proc = subprocess.Popen(
                [sys.executable, str(script)], cwd=str(APP_DIR),
                stdin=subprocess.DEVNULL, stdout=open(LOG_PATH, "a"), stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            log.info("JDesk iniciado (PID %s)", self.desktop_proc.pid)
        except OSError:
            log.exception("Não foi possível iniciar o JDesk")

    def _check_desktop(self) -> None:
        """Se o JDesk morreu, loga e reinicia. No máximo DESK_TENTATIVAS quedas em DESK_JANELA s:
        passou disso, desiste (sem loop infinito) e deixa o JWM seguir sem desktop."""
        proc = self.desktop_proc
        if proc is None or proc.poll() is None or not self.running:
            return
        agora = time.monotonic()
        self._desk_quedas = [t for t in self._desk_quedas if agora - t < DESK_JANELA] + [agora]
        quedas = len(self._desk_quedas)
        self.desktop_proc = None
        if quedas > DESK_TENTATIVAS:
            log.error("JDesk caiu %d vezes em %d s (código %s); desisti depois de %d reinícios. "
                      "Rode JDesk.py à mão para ver o erro.", quedas, DESK_JANELA, proc.returncode, DESK_TENTATIVAS)
            return
        log.warning("JDesk encerrou (código %s); reinício %d/%d na janela de %d s.",
                    proc.returncode, quedas, DESK_TENTATIVAS, DESK_JANELA)
        self.desktop_id = None
        self._start_desktop()
        self.arrange()

    def _start_solo_bar(self) -> None:
        """Modo padrão (sem --desk): só a JBar, como janela própria na faixa do rodapé do monitor primário."""
        script = APP_DIR / "jcore" / "JBar.py"
        if not script.is_file():
            log.warning("JBar.py não encontrado em %s; seguindo sem barra.", APP_DIR)
            return
        try:
            self.bar_proc = subprocess.Popen(
                [sys.executable, str(script), "--solo", "--wm-pid", str(os.getpid())], cwd=str(APP_DIR),
                stdin=subprocess.DEVNULL, stdout=open(LOG_PATH, "a"), stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            self.bar_solo = True
            log.info("JBar (modo clean) iniciada (PID %s)", self.bar_proc.pid)
        except OSError:
            log.exception("Não foi possível iniciar a JBar")

    def _check_solo_bar(self) -> None:
        """Se a JBar solo morreu, devolve a faixa do rodapé às janelas (em vez de deixar um buraco)."""
        if self.bar_proc is not None and self.bar_proc.poll() is not None:
            log.warning("JBar encerrou (código %s); liberando a faixa do rodapé.", self.bar_proc.returncode)
            self.bar_proc = None
            self.bar_solo = False
            self.arrange()

    def _refresh_size(self) -> None:
        try:
            info = self.root.get_geometry()
            self.width, self.height = max(1, info.width), max(1, info.height)
        except Exception:
            pass

    def _estado_randr(self):
        """Estado do RandR com nome e situação de cada saída; None sem RandR ou se a leitura falhar."""
        if jcrtc is None or self._randr_base is None:
            return None
        try:
            est = jcrtc.ler(self.dpy, self.root)
        except jcrtc.JCrtcErro:
            log.debug("Falha ao ler o RandR", exc_info=True)
            return None
        self._falhas_randr = 0
        return est

    def _reler_depois(self) -> None:
        """A leitura falhou: tenta de novo em 1 s, no máximo 5 vezes (o próximo evento recomeça)."""
        self._falhas_randr += 1
        if self._falhas_randr <= 5:
            self._monitores_em = time.monotonic() + 1.0

    def _ler_monitores(self) -> tuple[Optional[list[tuple[int, int, int, int]]], Optional[tuple[int, int, int, int]]]:
        """(retângulos, primário). RandR direto (sem subprocess, sem re-sondar saídas); `xrandr` só sem RandR.
        Retângulos None: a leitura falhou e já havia uma boa, então não mexer em nada."""
        est = self._estado_randr()
        if est is not None:
            rects, prim, _ = est.monitores()
            if rects:
                self._nomes_rect = {(s.x, s.y, s.w, s.h): s.nome
                                    for s in est.saidas if s.conectada and s.ativa}
                return list(rects), prim
        if any(self.mon_names):
            self._reler_depois()
            return None, None
        self._nomes_rect = {}
        found: list[tuple[int, int, int, int]] = []
        primary: Optional[tuple[int, int, int, int]] = None
        try:
            result = subprocess.run(
                ["xrandr", "--query"], capture_output=True, text=True,
                timeout=1.5, check=False,
            )
            if result.returncode == 0:
                pattern = re.compile(
                    r"^\s*(\S+)\s+connected(\s+primary)?\s+"
                    r"(\d+)x(\d+)([+-]\d+)([+-]\d+)"
                )
                for line in result.stdout.splitlines():
                    match = pattern.match(line)
                    if not match:
                        continue
                    _, prim, width, height, x, y = match.groups()
                    rect = (int(x), int(y), int(width), int(height))
                    if rect not in found:
                        found.append(rect)
                    if prim:
                        primary = rect
        except (OSError, subprocess.SubprocessError):
            log.debug("Não foi possível consultar os monitores com xrandr", exc_info=True)
        return found, primary

    def _refresh_monitors(self) -> None:
        """Lê os retângulos físicos; fallback para o desktop X11 inteiro.

        O monitor "primário" é onde o JDesk fica; sem primário, o mais à esquerda."""
        found, primary = self._ler_monitores()
        if found is None:
            return
        if not found:
            found = [(0, 0, self.width, self.height)]
        novos = sorted(found, key=lambda r: (r[0], r[1]))
        # A disposição é normalizada para a origem: mexer um pouquinho no VGA pode deslocar
        # o HDMI inteiro no espaço absoluto. Leva cada janela junto com o monitor dela, para
        # ela ficar no mesmo lugar da tela física em vez de "voar" para outro canto.
        mudancas = _deslocamentos_monitores(self.monitors, novos)
        nomes_antes, self.mon_names = self.mon_names, [self._nomes_rect.get(r) for r in novos]
        antigos, self.monitors = self.monitors, novos
        self.desk_monitor = self.monitors.index(primary) if primary in self.monitors else 0
        if self.active_monitor in mudancas:
            self.active_monitor = mudancas[self.active_monitor][0]
        self.active_monitor = max(0, min(self.active_monitor, len(self.monitors) - 1))
        for c in self.clients.values():
            # O monitor da janela sumiu: guarda onde ela morava (antes de ser puxada para outro).
            if c.casa is None and c.monitor < len(nomes_antes):
                nome = nomes_antes[c.monitor]
                if nome and nome not in self.mon_names:
                    mx, my = antigos[c.monitor][:2]
                    x, y, w, h = c.geom
                    c.casa = (nome, x - mx, y - my, w, h)
            # Ele voltou: a janela volta junto.
            if c.casa and c.casa[0] in self.mon_names:
                nome, rx, ry, w, h = c.casa
                c.monitor = self.mon_names.index(nome)
                mx, my = self.monitors[c.monitor][:2]
                c.geom = (mx + rx, my + ry, w, h)
                c.casa = None
                continue
            if c.monitor in mudancas:
                _novo, dx, dy = mudancas[c.monitor]
                if dx or dy:
                    x, y, w, h = c.geom
                    c.geom = (x + dx, y + dy, w, h)
            x, y, w, h = c.geom
            c.monitor = self._monitor_for_point(x + w // 2, y + h // 2)

    def _connected_signature(self) -> Optional[tuple]:
        """(saídas conectadas, saídas ativas): detecta ligar/desligar e CRTC apagado com o cabo no lugar."""
        est = self._estado_randr()
        if est is not None:
            ativas = tuple(sorted(s.nome for s in est.saidas if s.conectada and s.ativa and s.w and s.h))
            return est.monitores()[2], ativas
        if jcrtc is not None and self._randr_base is not None:
            return None     # não misturar com o xrandr: a assinatura anterior continua valendo
        try:
            result = subprocess.run(["xrandr", "--query"], capture_output=True, text=True,
                                    timeout=1.5, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        conectadas = re.findall(r"^(\S+) connected", result.stdout, re.M)
        ativas = re.findall(r"^(\S+) connected(?: primary)? \d+x\d+[+-]", result.stdout, re.M)
        return tuple(sorted(conectadas)), tuple(sorted(ativas))

    def _place_desktop(self) -> None:
        """JDesk sempre cobre o monitor primário (e só ele)."""
        if not self.desktop_id:
            return
        try:
            mx, my, mw, mh = self._monitor_rect(self.desk_monitor)
            self.dpy.create_resource_object("window", self.desktop_id).configure(
                x=mx, y=my, width=mw, height=mh, border_width=0, stack_mode=X.Below)
        except error.BadWindow:
            self.desktop_id = None

    def _poll_outputs(self) -> None:
        """Chamado quando chega evento RandR (já com debounce) e, enquanto o jwm-layout roda, a cada 0.3 s."""
        proc = self._layout_proc
        if proc is not None:
            if proc.poll() is None:
                return
            self._layout_proc = None
            self._outputs_sig = self._connected_signature()
            self._monitores_em = None      # os eventos do próprio layout já foram absorvidos aqui
            self._after_layout()
            return
        sig = self._connected_signature()
        if sig is None:
            if self._randr_base is not None:
                self._reler_depois()
            return
        antes, self._outputs_sig = self._outputs_sig, sig
        if antes is None or sig == antes or not LAYOUT_SCRIPT.is_file():
            self._after_layout()           # mesmas saídas: só mudou modo/posição
            return
        # Só a transição ativa -> apagada conta: se o layout não religar (ou a config mandar desligar),
        # a assinatura absorvida ao fim dele já vem sem a saída, e não há loop.
        apagadas = (set(antes[1]) - set(sig[1])) & set(sig[0])
        if sig[0] == antes[0] and (not apagadas or _jscreens_aberto()):
            self._after_layout()
            return
        log.info("Monitores mudaram: %s -> %s; reaplicando layout", antes, sig)
        try:
            self._layout_proc = subprocess.Popen(
                ["sh", str(LAYOUT_SCRIPT)], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            log.exception("Não foi possível executar %s", LAYOUT_SCRIPT)

    def _after_layout(self) -> None:
        self._refresh_size()
        self._refresh_monitors()
        self._place_desktop()
        self.arrange()

    def _monitor_rect(self, index: Optional[int] = None) -> tuple[int, int, int, int]:
        if not self.monitors:
            return (0, 0, self.width, self.height)
        if index is None:
            index = self.active_monitor
        index = max(0, min(int(index), len(self.monitors) - 1))
        return self.monitors[index]

    def _bar_bottom(self, monitor_index: int) -> int:
        """Altura reservada no RODAPÉ pela JBar (a do JDesk ou a solo do modo clean); só existe no monitor
        primário e some com Super+Shift+B."""
        if self.bar_visible and (self.desktop_id is not None or self.bar_solo) and monitor_index == self.desk_monitor:
            return JDESK_BAR
        return 0

    def _fullscreen_no_primario(self) -> bool:
        """Há janela em tela cheia neste workspace, no monitor da barra? Então barra e docks cedem."""
        return (not BARRA_EM_FULLSCREEN) and any(
            c.fullscreen and c.monitor == self.desk_monitor for c in self._visible_clients())

    def _set_fs_state(self, c: Client) -> None:
        try:
            fs = self.a["_NET_WM_STATE_FULLSCREEN"]
            states = [a for a in self._property_values(c.window, self.a["_NET_WM_STATE"]) if a != fs]
            if c.fullscreen:
                states.append(fs)
            c.window.change_property(self.a["_NET_WM_STATE"], Xatom_atom(), 32, states)
        except Exception:
            pass

    def _write_state(self) -> None:
        """Publica o estado do WM para a JBar (que só lê). Escrita atômica e só quando algo muda."""
        c = self.clients.get(self.active) if self.active is not None else None
        ws = self.workspaces[self.current_ws]
        dados = {"pid": os.getpid(), "bar": self.bar_visible and not (self.bar_solo and self._fullscreen_no_primario()),
                 "mode": self.mode, "split": ws.next_orient,
                 "title": (c.title if c else "") or "", "ws": self.current_ws + 1,
                 # classe da janela focada: o JToast segura a notificação do app que o usuário já está vendo
                 "wm_class": (c.wm_class if c else "") or "",
                 # para a JBar solo: quantos workspaces, quais têm janelas (0-based) e onde fica a faixa dela
                 "n_ws": len(self.workspaces), "tema_rev": self.tema_rev,
                 "ws_used": [i for i, w in enumerate(self.workspaces) if w.clients]}
        if self.bar_solo:
            mx, my, mw, mh = self._monitor_rect(self.desk_monitor)
            dados["bar_rect"] = [mx, my + mh - JDESK_BAR, mw, JDESK_BAR]
        texto = json.dumps(dados, ensure_ascii=False)
        if texto == self._state_json:
            return
        self._state_json = texto
        try:
            tmp = STATE_PATH.with_suffix(".tmp")
            tmp.write_text(texto, encoding="utf-8")
            os.replace(tmp, STATE_PATH)
        except OSError:
            pass

    def _desktop_box(self) -> tuple[int, int, int, int]:
        """Retângulo que envolve todos os monitores: (x1, y1, x2, y2)."""
        ms = self.monitors or [(0, 0, self.width, self.height)]
        return (min(m[0] for m in ms), min(m[1] for m in ms),
                max(m[0] + m[2] for m in ms), max(m[1] + m[3] for m in ms))

    def _monitor_for_point(self, x: int, y: int) -> int:
        for i, (mx, my, mw, mh) in enumerate(self.monitors):
            if mx <= x < mx + mw and my <= y < my + mh:
                return i
        # Pontos fora de todos os outputs vão para o centro físico mais próximo.
        return min(
            range(len(self.monitors)),
            key=lambda i: (x - (self.monitors[i][0] + self.monitors[i][2] / 2)) ** 2
                           + (y - (self.monitors[i][1] + self.monitors[i][3] / 2)) ** 2,
        ) if self.monitors else 0

    def _monitor_under_pointer(self) -> int:
        try:
            pointer = self.root.query_pointer()
            return self._monitor_for_point(int(pointer.root_x), int(pointer.root_y))
        except Exception:
            return self.active_monitor

    def _grab_keys(self) -> None:
        # Alt é deliberadamente livre para os atalhos que JDesk/JTerm já usam.
        bindings = [
            ("Return", 0), ("d", 0), ("e", 0), ("q", 0), ("q", X.ShiftMask),
            ("f", 0), ("space", 0), ("Tab", 0),
            ("1", 0), ("2", 0), ("3", 0), ("4", 0),
            ("1", X.ShiftMask), ("2", X.ShiftMask), ("3", X.ShiftMask), ("4", X.ShiftMask),
            ("h", 0), ("j", 0), ("k", 0), ("l", 0),
            ("Left", 0), ("Right", 0), ("Up", 0), ("Down", 0),
            ("h", X.ShiftMask), ("j", X.ShiftMask), ("k", X.ShiftMask), ("l", X.ShiftMask),
            ("Left", X.ShiftMask), ("Right", X.ShiftMask), ("Up", X.ShiftMask), ("Down", X.ShiftMask),
            ("Left", X.ControlMask), ("Right", X.ControlMask), ("Up", X.ControlMask), ("Down", X.ControlMask),
            ("Escape", X.ShiftMask),
            ("b", 0), ("v", 0), ("t", 0), ("r", 0), ("b", X.ShiftMask), ("c", X.ShiftMask),
        ]
        for keysym_name, extra in bindings:
            code = self.dpy.keysym_to_keycode(XK.string_to_keysym(keysym_name))
            if not code:
                continue
            self.key_names[code] = keysym_name
            for lock in self.lock_masks:
                try:
                    self.root.grab_key(code, X.Mod4Mask | extra | lock, False,
                                       X.GrabModeAsync, X.GrabModeAsync)
                except error.BadAccess:
                    log.warning("Atalho ocupado: Super+%s", keysym_name)
        self.dpy.sync()

    def _scan_existing_windows(self) -> None:
        try:
            for win in self.root.query_tree().children:
                if win.id == self.wm_check.id:
                    continue
                attrs = win.get_attributes()
                if attrs.map_state != X.IsUnmapped and not attrs.override_redirect:
                    self.manage(win, already_mapped=True)
                elif attrs.override_redirect and attrs.map_state != X.IsUnmapped:
                    self._ver_dock(win)
        except Exception:
            log.exception("Falha ao examinar janelas que já existiam")

    def _title(self, win) -> str:
        for atom in (self.a["_NET_WM_NAME"], self.a["WM_NAME"]):
            try:
                prop = win.get_full_property(atom, X.AnyPropertyType)
                if prop and prop.value is not None:
                    value = prop.value
                    if isinstance(value, bytes):
                        return value.decode("utf-8", "replace")
                    if hasattr(value, "tobytes"):
                        return value.tobytes().decode("utf-8", "replace").rstrip("\0")
                    return str(value)
            except Exception:
                pass
        return ""

    def _class(self, win) -> str:
        try:
            parts = win.get_wm_class() or ()
            return " ".join(x.decode(errors="replace") if isinstance(x, bytes) else str(x) for x in parts).lower()
        except Exception:
            return ""

    def _window_types(self, win) -> list[int]:
        try:
            p = win.get_full_property(self.a["_NET_WM_WINDOW_TYPE"], X.AnyPropertyType)
            return list(p.value) if p else []
        except Exception:
            return []

    def _is_desktop(self, win, title: str, klass: str) -> bool:
        return (title.strip().lower() == "jdesk" or
                "jdesk" in klass or
                self.a["_NET_WM_WINDOW_TYPE_DESKTOP"] in self._window_types(win))

    def _is_dialog(self, win, klass: str, title: str) -> bool:
        types = self._window_types(win)
        if any(self.a[t] in types for t in ("_NET_WM_WINDOW_TYPE_DIALOG", "_NET_WM_WINDOW_TYPE_UTILITY",
                                            "_NET_WM_WINDOW_TYPE_SPLASH")):
            return True
        if any(s in klass for s in ("jrun", "gtk-file-chooser", "calendar", "dialog")):
            return True
        try:
            if win.get_wm_transient_for():
                return True
        except Exception:
            pass
        return title.strip().lower() in {"jrun", "run command", "executar comando"}

    def _geom(self, win) -> tuple[int, int, int, int]:
        """Retângulo EXTERNO que a janela terá com a borda do JWM, mantendo o tamanho interno dela."""
        try:
            g = win.get_geometry()
            xy = self.root.translate_coords(win, 0, 0)
            bw = int(g.border_width)
            return int(xy.x) - bw, int(xy.y) - bw, int(g.width) + 2 * BORDER, int(g.height) + 2 * BORDER
        except Exception:
            return (60, 60, max(MIN_W, self.width // 2), max(MIN_H, self.height // 2))

    def _tamanho_fixo(self, win) -> Optional[tuple[int, int]]:
        """(largura, altura) externas se o app declarou min == max; senão None."""
        try:
            h = win.get_wm_normal_hints()
            pede = Xutil.PMinSize | Xutil.PMaxSize
            if (h and h.flags & pede == pede and h.min_width == h.max_width > 0
                    and h.min_height == h.max_height > 0):
                return int(h.min_width) + 2 * BORDER, int(h.min_height) + 2 * BORDER
        except Exception:
            log.debug("WM_NORMAL_HINTS ilegível", exc_info=True)
        return None

    def _minimo(self, c: Client) -> tuple[int, int]:
        return (1, 1) if c.fixo else (MIN_W, MIN_H)

    def _atualizar_fixo(self, c: Client) -> None:
        """O app mudou os WM_NORMAL_HINTS depois de gerenciado."""
        fixo = self._tamanho_fixo(c.window)
        c.fixo = fixo is not None
        if fixo is None or c.fullscreen:
            return
        if not c.floating:
            c.floating = True
            c.geom = self._rect_novo(c.monitor, *fixo, True)
        elif c.geom[2:] != fixo:
            c.geom = (*c.geom[:2], *fixo)
        else:
            return
        self.arrange()

    def manage(self, win, already_mapped: bool = False) -> None:
        wid = win.id
        if wid in self.clients:
            # De outro workspace: ignora o MapRequest; o switch_workspace mapeia quando ela for visível.
            if not already_mapped and self.clients[wid].workspace == self.current_ws:
                win.map()
            return
        try:
            attrs = win.get_attributes()
            if attrs.override_redirect:
                return
            title = self._title(win)
            klass = self._class(win)
            if self._is_desktop(win, title, klass):
                self.desktop_id = wid
                win.change_attributes(event_mask=X.EnterWindowMask | X.PropertyChangeMask)
                self._grab_window_buttons(win, wid)
                # JDesk fica restrito ao monitor primário (HDMI quando ligado).
                self._place_desktop()
                win.change_property(self.a["_NET_WM_WINDOW_TYPE"], Xatom_atom(), 32,
                                    [self.a["_NET_WM_WINDOW_TYPE_DESKTOP"]])
                if not already_mapped:
                    win.map()
                self._lower_desktop()
                self.arrange()  # passa a reservar a faixa da JBar no rodapé
                log.info("JDesk reconhecido como desktop de fundo (0x%x)", wid)
                return

            trans = False
            try:
                trans = bool(win.get_wm_transient_for())
            except Exception:
                pass
            geom = self._geom(win)
            monitor = self._monitor_under_pointer()
            try:
                parent = win.get_wm_transient_for()
                if parent and parent.id in self.clients:
                    monitor = self.clients[parent.id].monitor
            except Exception:
                pass
            dialogo = self._is_dialog(win, klass, title) or trans
            if not dialogo and not already_mapped and self._lotado() and self._recusar(win, title or klass):
                return
            novo_flutuante = ABRIR_FLUTUANTE and not already_mapped and not dialogo
            fixo = self._tamanho_fixo(win)
            if fixo:
                geom = (*geom[:2], *fixo)
            cheia = self.a["_NET_WM_STATE_FULLSCREEN"] in self._property_values(win, self.a["_NET_WM_STATE"])
            c = Client(window=win, wid=wid, title=title, wm_class=klass,
                       workspace=self.current_ws,
                       floating=dialogo or novo_flutuante or bool(fixo), dialog=dialogo, auto=novo_flutuante,
                       fixo=bool(fixo), fullscreen=cheia, monitor=monitor, geom=geom)
            if novo_flutuante:
                c.geom = self._rect_novo(c.monitor, *geom[2:], c.fixo)
            elif c.floating:
                mx, my, mw, mh = self._monitor_rect(c.monitor)
                gx, gy, gw, gh = c.geom
                bot = self._bar_bottom(c.monitor)
                # Janela sem posição própria nasce em (0,0): num monitor que NÃO começa em 0,0 isso já cai
                # "fora" e centraliza, mas no monitor da origem ficava colada no canto. Centraliza nos dois casos.
                sem_posicao = (gx, gy) in ((0, 0), (mx, my))
                if sem_posicao or gx + gw <= mx or gx >= mx + mw or gy + gh <= my or gy >= my + mh - bot:
                    gx, gy = mx + (mw - min(gw, mw)) // 2, my + (mh - bot - min(gh, mh - bot)) // 2
                c.geom = (gx, gy, min(gw, mw), min(gh, max(MIN_H, mh - bot)))
            if cheia:
                # Geometria para quando sair; se o app já nasceu do tamanho do monitor, usa o padrão.
                mx, my, mw, mh = self._monitor_rect(c.monitor)
                x, y, w, h = c.geom
                if not c.fixo and (w >= mw or h >= mh - self._bar_bottom(c.monitor)):
                    x, y, w, h = self._rect_novo(c.monitor, mw * 3 // 5, mh * 2 // 3, False)
                c.antes_fs = (x - mx, y - my, w, h)
            self.clients[wid] = c
            self.workspaces[self.current_ws].clients.append(wid)
            win.change_attributes(event_mask=(X.EnterWindowMask | X.FocusChangeMask | X.PropertyChangeMask))
            self._grab_window_buttons(win, wid)
            win.change_attributes(border_pixel=self.pix_border)
            win.configure(border_width=BORDER)
            win.change_property(self.a["_NET_WM_DESKTOP"], Xatom_cardinal(), 32, [self.current_ws])
            win.change_property(self.a["WM_STATE"], self.a["WM_STATE"], 32, [1, X.NONE])
            if not already_mapped and self.current_ws == c.workspace:
                win.map()
            elif c.workspace != self.current_ws:
                self._unmap_by_wm(c)
            self._update_client_list()
            self.arrange()
            if c.workspace == self.current_ws:
                self.focus(c.wid)
            if not already_mapped:
                _tocar("janela-abrir")   # pop curtinho; janelas já abertas no início não tocam
            log.info("Gerenciada: %s (0x%x)%s", c.title or c.wm_class or "sem título", wid,
                     " [flutuante]" if c.floating else "")
        except error.BadWindow:
            return
        except Exception:
            log.exception("Falha ao gerenciar janela 0x%x", wid)

    # ── teto de janelas, janelas novas flutuantes e avisos ──
    def _lotado(self) -> bool:
        """O workspace atual já tem o máximo de janelas (JWM_MAX_JANELAS)? Diálogos não contam."""
        if not MAX_JANELAS:
            return False
        ws = self.workspaces[self.current_ws]
        return sum(1 for w in ws.clients if w in self.clients and not self.clients[w].dialog) >= MAX_JANELAS

    def _aviso_cheio(self) -> None:
        self._avisar("Workspace cheio", f"Limite de {MAX_JANELAS} janelas neste workspace. "
                                        "Feche alguma antes de abrir outra.")

    def _recusar(self, win, nome: str) -> bool:
        """Workspace cheio: não gerencia a janela nova e pede que ela feche (WM_DELETE_WINDOW).
        Sem esse protocolo não mato o cliente (um app com várias janelas cairia inteiro): devolve False e
        a janela é gerenciada normalmente."""
        try:
            if self.a["WM_DELETE_WINDOW"] not in (win.get_wm_protocols() or []):
                return False
            ev = protocol.event.ClientMessage(
                window=win, client_type=self.a["WM_PROTOCOLS"],
                data=(32, [self.a["WM_DELETE_WINDOW"], X.CurrentTime, 0, 0, 0]),
            )
            win.send_event(ev, event_mask=0, propagate=False)
        except error.BadWindow:
            return True
        log.warning("workspace %d cheio (%d janelas): recusei '%s'", self.current_ws + 1, MAX_JANELAS, nome or "sem título")
        self._aviso_cheio()
        return True

    def _rect_novo(self, monitor: int, pw: int, ph: int, fixo: bool) -> tuple[int, int, int, int]:
        """Retângulo de uma janela nova flutuante: o tamanho pedido (limitado à área útil), centralizado,
        em cascata (uma não esconde a outra exatamente)."""
        mx, my, mw, mh = self._monitor_rect(monitor)
        bot = self._bar_bottom(monitor)
        mnw, mnh = (1, 1) if fixo else (MIN_W, MIN_H)
        w, h = min(mw, max(mnw, pw)), min(mh - bot, max(mnh, ph))
        n = sum(1 for c in self._visible_clients() if c.floating and not c.dialog and c.monitor == monitor)
        d = (n % 6) * 30 - 75
        x = max(mx, min(mx + (mw - w) // 2 + d, mx + mw - w))
        y = max(my, min(my + (mh - bot - h) // 2 + d, my + mh - bot - h))
        return (x, y, w, h)

    def _avisar(self, titulo: str, corpo: str) -> None:
        """Notificação pelo JToast, se ele existir (JToast.py ao lado + D-Bus de sessão); senão só o log."""
        log.info("aviso: %s — %s", titulo, corpo)
        if self.bare:                  # sem JToast, nem por ativação do D-Bus
            return
        agora = time.monotonic()
        if agora - self._ultimo_aviso < 1.0:
            return
        if not (APP_DIR / "jcore" / "JToast.py").is_file() or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            return
        self._ultimo_aviso = agora
        threading.Thread(target=_enviar_toast, args=(titulo, corpo), daemon=True).start()

    # ── recarga de cores (Super+Shift+C ou SIGUSR1) ──
    def recarregar_cores(self) -> None:
        """Relê o jtheme e repinta as bordas sem reiniciar a sessão. Com o jbirds.py, a cortina de
        passarinhos cobre a troca (mesmo protocolo cortina/pronto do jwm-session; JBIRDS=0 desliga)."""
        if self._recarga is not None:
            return
        script = APP_DIR / "jcore" / "jbirds.py"
        if not self.bare and os.environ.get("JBIRDS", "1").strip() != "0" and script.is_file():
            try:
                JDEV_CACHE.mkdir(parents=True, exist_ok=True)
                for nome in ("pronto", "cortina"):
                    (JDEV_CACHE / nome).unlink(missing_ok=True)
                args = [sys.executable, str(script), "--recarga"] + (["--sem-ui"] if self.solo_bar else [])
                proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=open(LOG_PATH, "a"),
                                        stderr=subprocess.STDOUT, start_new_session=True)
                self._recarga = {"t0": time.monotonic(), "proc": proc}
                return
            except OSError:
                log.exception("Não foi possível iniciar o jbirds; recarregando sem ele")
        self._aplicar_tema()

    def _tick_recarga(self) -> None:
        r = self._recarga
        if r is None:
            return
        if (JDEV_CACHE / "cortina").exists() or r["proc"].poll() is not None or time.monotonic() - r["t0"] > 2.0:
            self._recarga = None
            self._aplicar_tema()
            try:
                (JDEV_CACHE / "pronto").touch()   # libera a cortina: os passarinhos voam
            except OSError:
                pass

    def _aplicar_tema(self) -> None:
        global COLOR_BG, COLOR_BORDER, COLOR_FOCUS, COLOR_FLOAT, COLOR_MODE
        if not isinstance(_T, types.ModuleType):
            self._avisar("JWM", "jtheme.py não encontrado: não há tema para recarregar.")
            return
        os.environ.pop("JTHEME", None)   # na recarga vale o arquivo ~/.config/jdev/theme (o que `tema` grava)
        try:
            importlib.reload(_T)
        except Exception:
            log.exception("Falha ao recarregar o jtheme")
            self._avisar("JWM", f"Não consegui recarregar o tema (veja {LOG_PATH}).")
            return
        COLOR_BG, COLOR_BORDER, COLOR_FOCUS = _T.PANE_BG, _T.BORDER, _T.FOCUS
        COLOR_FLOAT, COLOR_MODE = _T.FLOAT, _T.MODE
        self.pix_focus, self.pix_border = self._color(COLOR_FOCUS), self._color(COLOR_BORDER)
        self.pix_float, self.pix_mode, self.pix_bg = self._color(COLOR_FLOAT), self._color(COLOR_MODE), self._color(COLOR_BG)
        self._pix_cache.clear()
        self._anim.clear()
        for c in self.clients.values():
            c.border_hex = ""         # sem cor anterior: repinta direto, sem fade
            self._set_border(c)
        try:
            self.dpy.flush()
        except Exception:
            pass
        nome = getattr(_T, "NOME", "?")
        log.info("Cores recarregadas (tema %s)", nome)
        self._aplicar_wallpaper()
        self._atualizar_raio_tpc()
        self.tema_rev += 1
        self._write_state()
        self._avisar("JWM", f"Cores recarregadas: {nome}")

    def _aplicar_wallpaper(self) -> None:
        """Troca o wallpaper junto com o tema, sem esperar a próxima sessão."""
        script = APP_DIR / "jwm-wallpaper"
        if not script.is_file():
            return
        try:
            subprocess.Popen(["sh", str(script)], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError:
            log.exception("Não foi possível aplicar o wallpaper do tema")

    def _atualizar_raio_tpc(self) -> None:
        """Grava o raio do tema e avisa o TPC (SIGUSR1) para arredondar/des-arredondar na hora."""
        try:
            JDEV_CACHE.mkdir(parents=True, exist_ok=True)
            (JDEV_CACHE / "tpc-raio").write_text(f"{int(getattr(_T, 'CORNER_R', 14))}\n", encoding="utf-8")
            subprocess.run(["pkill", "-USR1", "-x", "tpc"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=1, check=False)
        except (OSError, subprocess.SubprocessError, ValueError):
            log.debug("Não consegui avisar o TPC do raio novo", exc_info=True)

    def _grab_window_buttons(self, win, wid: int) -> None:
        """Implementa foco por clique sem perder o clique original do aplicativo.

        O ponteiro fica síncrono no ButtonPress. Clique normal é repassado com
        ReplayPointer; Super+botão inicia arraste e libera os eventos de movimento.
        """
        for button in (1, 3):
            try:
                win.grab_button(
                    button, X.AnyModifier, False,
                    X.ButtonPressMask | X.ButtonReleaseMask | X.PointerMotionMask,
                    X.GrabModeSync, X.GrabModeAsync, X.NONE, X.NONE,
                )
            except error.BadAccess:
                log.warning("Não foi possível reservar botão %d em 0x%x", button, wid)

    def _unmap_by_wm(self, c: Client) -> None:
        try:
            self.ignored_unmaps[c.wid] = self.ignored_unmaps.get(c.wid, 0) + 1
            c.window.unmap()
        except error.BadWindow:
            pass

    def _ver_dock(self, win) -> None:
        """Dock override-redirect (JDock) não é gerenciado, mas precisa ficar acima das janelas que
        o arrange() levanta. Reconhece pelo _NET_WM_WINDOW_TYPE_DOCK (ou pelo título) na janela ou nos filhos.
        O cartão do JToast (override-redirect, tipo NOTIFICATION) entra na mesma regra: sem isso ele
        ficava por baixo de qualquer janela que ganhasse foco."""
        tipos = (self.a["_NET_WM_WINDOW_TYPE_DOCK"], self.a["_NET_WM_WINDOW_TYPE_NOTIFICATION"])
        try:
            for w in (win, *win.query_tree().children):
                if any(t in tipos for t in self._window_types(w)) or self._title(w) == "JDock":
                    self.docks.add(win.id)
                    self._subir_docks()
                    return
        except error.BadWindow:
            pass

    def _subir_docks(self) -> None:
        """Docks no topo da pilha, mas só se já não estiverem lá: levantar à toa faz o Xorg redesenhar."""
        if not self.docks or self._fullscreen_no_primario():
            return
        try:
            filhos = self.root.query_tree().children
            topo = {w.id for w in filhos[-len(self.docks):]}
            for wid in self.docks - topo:
                self.dpy.create_resource_object("window", wid).configure(stack_mode=X.Above)
        except error.BadWindow:
            pass

    def _lower_desktop(self) -> None:
        if self.desktop_id:
            try:
                self.dpy.create_resource_object("window", self.desktop_id).configure(stack_mode=X.Below)
            except error.BadWindow:
                self.desktop_id = None

    def _update_client_list(self) -> None:
        ids = list(self.clients)
        try:
            self.root.change_property(self.a["_NET_CLIENT_LIST"], Xatom_window(), 32, ids)
            self.root.change_property(self.a["_NET_CLIENT_LIST_STACKING"], Xatom_window(), 32, ids)
        except Exception:
            pass

    def _visible_clients(self) -> list[Client]:
        return [self.clients[w] for w in self.workspaces[self.current_ws].clients if w in self.clients]

    def _tile_clients(self, monitor: Optional[int] = None) -> list[Client]:
        if monitor is None:
            monitor = self.clients[self.active].monitor if self.active in self.clients else self.active_monitor
        return [c for c in self._visible_clients()
                if c.monitor == monitor and not c.floating and not c.fullscreen]

    def _onde_dividir(self, tree: Arvore, area, orient):
        """(folha, orientação) onde uma janela nova cabe respeitando MIN_W/MIN_H; (False, None) se não cabe."""
        def cabe(r, o):
            return (r[2] - GAP) // 2 >= MIN_W if o == "h" else (r[3] - GAP) // 2 >= MIN_H
        if not tree.folhas:
            return None, "h"
        # 1º a janela focada, depois as maiores
        cand = [self.active] if self.active in tree.folhas else []
        cand += sorted((w for w in tree.folhas if w not in cand),
                       key=lambda w: -(tree.folhas[w].rect[2] * tree.folhas[w].rect[3]))
        for w in cand:
            r = tree.folhas[w].rect
            prefer = orient or ("h" if r[2] >= r[3] else "v")
            for o in (prefer, "v" if prefer == "h" else "h"):
                if cabe(r, o):
                    return w, o
        return False, None

    def _sync_tree(self, monitor: int, ids: list[int], area: tuple[int, int, int, int]) -> Arvore:
        """Deixa a árvore deste monitor/workspace com exatamente as janelas `ids`.
        Quem saiu (fechou, virou flutuante, mudou de workspace/monitor) é removido e o espaço volta
        para o vizinho; quem chegou divide a janela focada, no lado maior (ou como Super+B/V pediu)."""
        ws = self.workspaces[self.current_ws]
        tree = ws.trees.setdefault(monitor, Arvore())
        wanted = set(ids)
        for wid in [w for w in tree.ids() if w not in wanted]:
            tree.remover(wid)
        self._sem_lugar = []
        for wid in ids:
            if wid in tree:
                continue
            tree.layout(*area, GAP, MIN_W, MIN_H)               # atualiza os retângulos antes de dividir
            orient = ws.next_orient
            alvo, orient = self._onde_dividir(tree, area, orient)
            if alvo is False:                                   # nenhuma folha comporta outra janela
                self._sem_lugar.append(wid)
                continue
            ws.next_orient = None
            tree.inserir(wid, alvo, orient)
        return tree

    def arrange(self) -> None:
        self._refresh_size()
        visible = self._visible_clients()

        # Cada monitor tem seu próprio layout. O JDesk fica apenas no monitor 0
        # (HDMI à esquerda); janelas comuns são organizadas no monitor onde abriram.
        for monitor_index, (mx, my, mw, mh) in enumerate(self.monitors or [(0, 0, self.width, self.height)]):
            group = [c for c in visible if c.monitor == monitor_index]
            tile = [c for c in group if not c.floating]          # inclui a tela cheia: mantém o lugar na árvore
            full = next((c for c in group if c.fullscreen), None)
            bot = self._bar_bottom(monitor_index)
            area_y = my
            area_h = max(MIN_H, mh - bot)
            ax, ay = mx + OUTER, area_y + OUTER
            aw, ah = max(MIN_W, mw - 2 * OUTER), max(MIN_H, area_h - 2 * OUTER)
            tree = self._sync_tree(monitor_index, [c.wid for c in tile], (ax, ay, aw, ah))
            for wid in self._sem_lugar:               # não coube no mosaico: vira flutuante, centralizada
                c = self.clients[wid]
                w, h = min(mw, max(MIN_W, mw * 3 // 5)), min(mh - bot, max(MIN_H, mh * 2 // 3))
                c.geom = (mx + (mw - w) // 2, my + (mh - bot - h) // 2, w, h)
                c.floating = True
                log.info("sem espaço no mosaico: 0x%x virou flutuante", wid)
            tile = [c for c in tile if c.wid not in self._sem_lugar]
            if full:
                self._place(full, mx, my, mw, mh, border=0)
            elif tile:
                for wid, (rx, ry, rw, rh) in tree.layout(ax, ay, aw, ah, GAP, MIN_W, MIN_H).items():
                    self._place(self.clients[wid], rx, ry, rw, rh)

        # Janelas flutuantes podem ocupar qualquer ponto do desktop, inclusive a emenda entre os
        # monitores. Só garantimos que fiquem inteiras dentro da caixa que une os monitores, que
        # não cubram a barra do JDesk e que o centro delas caia sobre algum monitor (sem "vazio").
        bx1, by1, bx2, by2 = self._desktop_box()
        m0x, m0y, m0w, m0h = self._monitor_rect(self.desk_monitor)
        for c in visible:
            if c.fullscreen or not c.floating:
                continue
            x, y, w, h = c.geom
            mnw, mnh = self._minimo(c)
            w = min(bx2 - bx1, max(mnw, w))
            h = min(by2 - by1, max(mnh, h))
            x = max(bx1, min(x, bx2 - w))
            toca_jdesk = (self.desktop_id is not None or self.bar_solo) and x < m0x + m0w and x + w > m0x
            bot0 = self._bar_bottom(self.desk_monitor)
            if toca_jdesk and bot0:                    # mais alta que a área útil: encolhe (senão cobriria a barra)
                h = min(h, max(MIN_H, m0y + m0h - bot0 - by1))
            y = max(by1, min(y, by2 - h))
            if toca_jdesk and bot0:                    # não deixa a flutuante cobrir a faixa da barra
                barra_y = m0y + m0h - bot0
                if y < m0y + m0h and y + h > barra_y:
                    y = max(by1, barra_y - h)
            # Beiradas reais: nada de parar no vazio acima/abaixo do monitor desalinhado.
            x, y, w, h = _prender_na_uniao((x, y, w, h), self.monitors)
            c.geom = (x, y, w, h)
            c.monitor = self._monitor_for_point(x + w // 2, y + h // 2)
            self._place(c, *c.geom)

        for c in visible:
            self._set_border(c)

        # Camadas, de baixo para cima: JDesk < janelas em mosaico < tela cheia < flutuantes.
        # As flutuantes mantêm a ordem do último foco (a ativa por cima); dar foco a uma janela em
        # mosaico nunca a coloca por cima de uma flutuante.
        try:
            for c in visible:
                if not c.floating and not c.fullscreen:
                    c.window.configure(stack_mode=X.Above)
            for c in visible:
                if c.fullscreen:
                    c.window.configure(stack_mode=X.Above)
            ordem = {wid: i for i, wid in enumerate(self.mru)}
            for c in sorted((c for c in visible if c.floating), key=lambda c: ordem.get(c.wid, -1)):
                c.window.configure(stack_mode=X.Above)
        except error.BadWindow:
            pass
        self._lower_desktop()
        self._subir_docks()
        self._update_client_list()
        self.dpy.flush()

        # Outra janela entrou em tela cheia (ou a ativa foi parar atrás de uma): o teclado vai junto.
        a = self.clients.get(self.active)
        if a is not None and a.workspace == self.current_ws and not a.fullscreen:
            cheia = self._tampada(a)
            if cheia is not None:
                self.focus(cheia.wid)

    def _place(self, c: Client, x: int, y: int, w: int, h: int, border: int = BORDER) -> None:
        """(x, y, w, h) é o retângulo EXTERNO da janela, borda incluída.

        No X11 width/height são o tamanho interno e a borda é somada por fora; sem descontar
        2*border aqui, toda janela passaria da área que recebeu (alguns pixels à direita/embaixo)."""
        mnw, mnh = self._minimo(c)
        w, h = max(mnw, int(w)), max(mnh, int(h))
        iw, ih = max(1, w - 2 * border), max(1, h - 2 * border)
        try:
            # _place: tira o border_pixel do configure e pinta depois
            c.window.configure(x=int(x), y=int(y), width=iw, height=ih, border_width=border)
            if c.wid not in self._anim:      # fade em curso: quem pinta é o _tick_anim
                alvo = self._hex_borda(c, com_modo=False)
                c.window.change_attributes(border_pixel=self._pix(alvo))
                c.border_hex = alvo
            c.geom = (int(x), int(y), w, h)
        except error.BadWindow:
            pass

    # ── cor e fade da borda ──
    def _pix(self, hexcor: str) -> int:
        """Pixel para #rrggbb (com cache). Em tela TrueColor alocar uma cor não gasta a paleta."""
        p = self._pix_cache.get(hexcor)
        if p is None:
            try:
                r, g, b = (int(hexcor[k:k + 2], 16) * 257 for k in (1, 3, 5))
                p = self.screen.default_colormap.alloc_color(r, g, b).pixel
            except Exception:
                p = self._color(hexcor)
            if len(self._pix_cache) < 512:
                self._pix_cache[hexcor] = p
        return p

    def _hex_borda(self, c: Client, com_modo: bool = True) -> str:
        if c.wid == self.active:
            return COLOR_MODE if (com_modo and self.mode) else COLOR_FOCUS
        return COLOR_FLOAT if c.floating else COLOR_BORDER

    def _set_border(self, c: Client) -> None:
        try:
            alvo = self._hex_borda(c)
            atual = c.border_hex
            if not ANIM or not atual or atual == alvo:
                self._anim.pop(c.wid, None)
                c.border_hex = alvo
                c.window.change_attributes(border_pixel=self._pix(alvo))
                return
            em_curso = self._anim.get(c.wid)
            if em_curso is None or em_curso[2] != alvo:     # recomeça do ponto onde a cor está agora
                self._anim[c.wid] = [time.monotonic(), atual, alvo, c]
        except error.BadWindow:
            self._anim.pop(c.wid, None)

    def _tick_anim(self) -> None:
        """Avança o fade de todas as bordas em transição (chamado pelo laço principal, ~60 vezes por s)."""
        if not self._anim:
            return
        agora = time.monotonic()
        for wid in list(self._anim):
            inicio, de, para, c = self._anim[wid]
            t = (agora - inicio) / ANIM_S
            fim = t >= 1.0
            cor = para if fim else _misturar(de, para, 1 - (1 - t) ** 3)    # ease-out: começa rápido, assenta suave
            try:
                c.window.change_attributes(border_pixel=self._pix(cor))
                c.border_hex = cor
            except error.BadWindow:
                fim = True
            except Exception:
                log.exception("Erro no fade da borda (ignorado)")
                fim = True
                c.border_hex = ""
            if fim:
                self._anim.pop(wid, None)
        try:
            self.dpy.flush()
        except Exception:
            pass


    def _tampada(self, c: Client) -> Optional[Client]:
        """A janela em tela cheia que esconde `c`, se houver. Flutuante comum fica por cima."""
        if c.floating and not c.fullscreen:
            return None
        return next((o for o in self._visible_clients()
                     if o is not c and o.fullscreen and o.monitor == c.monitor), None)

    def _mais_recente(self) -> Optional[int]:
        """A janela visível usada há menos tempo neste workspace."""
        ids = [w for w in self.workspaces[self.current_ws].clients if w in self.clients]
        ordem = [w for w in ids if w not in self.mru] + [w for w in self.mru if w in ids]
        return next((w for w in reversed(ordem) if not self._tampada(self.clients[w])),
                    ordem[-1] if ordem else None)

    def focus(self, wid: Optional[int]) -> None:
        alvo = self.clients.get(wid)
        if alvo is not None and alvo.workspace == self.current_ws:
            while (cheia := self._tampada(alvo)) is not None:     # a tela cheia sai antes
                self._set_fullscreen(cheia, False)
        old_wid = self.active
        old = self.clients.get(old_wid) if old_wid is not None else None

        if wid is None or wid not in self.clients:
            self.active = None
            if old is not None:
                self._set_border(old)
            try:
                self.root.set_input_focus(X.RevertToPointerRoot, X.CurrentTime)
                self.root.change_property(self.a["_NET_ACTIVE_WINDOW"], Xatom_window(), 32, [X.NONE])
                self.dpy.flush()
            except Exception:
                pass
            return

        c = self.clients[wid]
        if c.workspace != self.current_ws:
            return

        # A janela pode continuar marcada como ativa internamente enquanto o foco X11
        # foi transferido para o JDesk (desktop). Ao clicar nela de novo, restaure o
        # foco real mesmo que o ID já seja self.active.
        if wid == old_wid:
            try:
                c.window.set_input_focus(X.RevertToPointerRoot, X.CurrentTime)
                self.root.change_property(self.a["_NET_ACTIVE_WINDOW"], Xatom_window(), 32, [wid])
                self.dpy.flush()
            except error.BadWindow:
                self.remove(wid)
            return

        self.active = wid
        self.active_monitor = c.monitor
        if wid in self.mru:
            self.mru.remove(wid)
        self.mru.append(wid)

        try:
            c.window.set_input_focus(X.RevertToPointerRoot, X.CurrentTime)
            # Só janelas flutuantes precisam subir ao receber foco. Uma janela em mosaico
            # elevada aqui poderia ficar por cima de um diálogo flutuante.
            if c.floating:
                c.window.configure(stack_mode=X.Above)
                self._subir_docks()
            self.root.change_property(self.a["_NET_ACTIVE_WINDOW"], Xatom_window(), 32, [wid])
            if old is not None:
                self._set_border(old)
            self._set_border(c)
            self.dpy.flush()
        except error.BadWindow:
            self.remove(wid)

    def focus_step(self, step: int = 1) -> None:
        ws = self.workspaces[self.current_ws]
        ids = [w for w in ws.clients if w in self.clients]
        if not ids:
            self.focus(None)
            return
        try:
            i = ids.index(self.active) if self.active in ids else -1
        except ValueError:
            i = -1
        self.focus(ids[(i + step) % len(ids)])

    def focus_direction(self, direction: str) -> None:
        visible = self._visible_clients()
        if not visible:
            return
        if self.active not in self.clients:
            self.focus(visible[0].wid)
            return
        cur = self.clients[self.active]
        visible = [c for c in visible if c.monitor == cur.monitor]
        direction = {"h": "left", "j": "down", "k": "up", "l": "right"}.get(direction, direction)
        tile = self._tile_clients(cur.monitor)
        if cur in tile:
            alvo = vizinho({c.wid: c.geom for c in tile}, cur.wid, direction)
            if alvo is not None:
                self.focus(alvo)
                return
        x, y, w, h = cur.geom
        cx, cy = x + w / 2, y + h / 2
        eligible = []
        for c in visible:
            if c is cur:
                continue
            xx, yy, ww, hh = c.geom
            tx, ty = xx + ww / 2, yy + hh / 2
            if direction in ("left", "h") and tx < cx:
                dist = cx - tx + abs(cy - ty) * 0.4
            elif direction in ("right", "l") and tx > cx:
                dist = tx - cx + abs(cy - ty) * 0.4
            elif direction in ("up", "k") and ty < cy:
                dist = cy - ty + abs(cx - tx) * 0.4
            elif direction in ("down", "j") and ty > cy:
                dist = ty - cy + abs(cx - tx) * 0.4
            else:
                continue
            eligible.append((dist, c))
        if eligible:
            self.focus(min(eligible, key=lambda pair: pair[0])[1].wid)
        else:
            self.focus_step(1)

    def reorder(self, direction: str) -> None:
        """Super+Shift+setas/hjkl: troca a janela de lugar com a vizinha nessa direção."""
        if self.active not in self.clients:
            return
        c = self.clients[self.active]
        direction = {"h": "left", "j": "down", "k": "up", "l": "right"}.get(direction, direction)
        tile = self._tile_clients(c.monitor)
        tree = self.workspaces[self.current_ws].trees.get(c.monitor)
        if c not in tile or tree is None:
            return
        c.casa = None
        if tree.mover(c.wid, direction):         # regra estilo Sway (jtile.Arvore.mover)
            self.arrange()
            self.focus(c.wid)
            _tocar_mosaico(direction)   # toque suave da setinha, depois de arrumar
            return
        alvo = vizinho({t.wid: t.geom for t in tile}, c.wid, direction)
        if alvo is None:
            return
        tree.trocar(c.wid, alvo)
        self.arrange()
        self.focus(c.wid)
        _tocar_mosaico(direction)

    def resize_tiling(self, direction: str) -> None:
        if self.active not in self.clients:
            return
        c = self.clients[self.active]
        if c.fullscreen or c.fixo:
            return
        c.casa = None
        if c.floating:
            c.auto = False
            x, y, w, h = c.geom
            if direction == "left": w -= RESIZE_STEP
            elif direction == "right": w += RESIZE_STEP
            elif direction == "up": h -= RESIZE_STEP
            elif direction == "down": h += RESIZE_STEP
            c.geom = (x, y, max(MIN_W, w), max(MIN_H, h))
        else:
            tree = self.workspaces[self.current_ws].trees.get(c.monitor)
            if tree is None or len(tree) < 2:
                return
            direction = {"h": "left", "j": "down", "k": "up", "l": "right"}.get(direction, direction)
            if not tree.redimensionar(c.wid, direction, RESIZE_STEP, GAP):
                return
        self.arrange()

    def toggle_float(self) -> None:
        if self.active not in self.clients:
            return
        c = self.clients[self.active]
        if c.fullscreen or c.fixo:  # tela cheia travada (só Super+F sai); tamanho fixo não vira mosaico
            return
        c.auto = False
        c.casa = None
        if not c.floating:
            # Retângulo confortável centralizado no monitor da janela ativa.
            mx, my, mw, mh = self._monitor_rect(c.monitor)
            bot = self._bar_bottom(c.monitor)
            w, h = min(mw, max(MIN_W, mw * 3 // 5)), min(mh - bot, max(MIN_H, mh * 2 // 3))
            c.geom = (mx + (mw - w) // 2, my + (mh - bot - h) // 2, w, h)
            c.floating = True
        else:
            c.floating = False
        self.arrange()
        self.focus(c.wid)

    def toggle_fullscreen(self) -> None:
        if self.active not in self.clients:
            return
        c = self.clients[self.active]
        self._set_fullscreen(c, not c.fullscreen)

    def _set_fullscreen(self, c: Client, quer: bool) -> None:
        if quer == c.fullscreen:
            return
        mx, my = self._monitor_rect(c.monitor)[:2]
        if quer:
            x, y, w, h = c.geom
            c.antes_fs = (x - mx, y - my, w, h)
        elif c.antes_fs:
            x, y, w, h = c.antes_fs
            c.geom = (mx + x, my + y, w, h)
            c.antes_fs = None
        c.fullscreen = quer
        self._set_fs_state(c)
        self.arrange()
        # Entrar em tela cheia: mesmo pop de abrir janela nova. Sair: mosaico.
        _tocar("janela-abrir" if c.fullscreen else "mosaico")

    def switch_workspace(self, idx: int) -> None:
        idx = max(0, min(3, idx))
        if idx == self.current_ws:
            return
        self._enter_mode(None)
        old = self.workspaces[self.current_ws]
        for wid in list(old.clients):
            c = self.clients.get(wid)
            if c:
                self._unmap_by_wm(c)
        self.current_ws = idx
        self.root.change_property(self.a["_NET_CURRENT_DESKTOP"], Xatom_cardinal(), 32, [idx])
        ws = self.workspaces[idx]
        for wid in ws.clients:
            c = self.clients.get(wid)
            if c:
                try:
                    c.window.map()
                    c.window.configure(border_width=BORDER)
                except error.BadWindow:
                    pass
        self.active = None
        self.arrange()
        self.focus(self._mais_recente())

    def send_to_workspace(self, idx: int) -> None:
        if self.active not in self.clients:
            return
        c = self.clients[self.active]
        old_ws = c.workspace
        if old_ws == idx:
            return
        c.casa = None
        if c.wid in self.workspaces[old_ws].clients:
            self.workspaces[old_ws].clients.remove(c.wid)
        c.workspace = idx
        self.workspaces[idx].clients.append(c.wid)
        c.window.change_property(self.a["_NET_WM_DESKTOP"], Xatom_cardinal(), 32, [idx])
        if old_ws == self.current_ws:
            self._unmap_by_wm(c)
            self.active = None
            self.arrange()
        if idx == self.current_ws:
            c.window.map()
            self.arrange()
            self.focus(c.wid)

    def launch(self, argv: list[str]) -> None:
        try:
            subprocess.Popen(argv, cwd=str(Path.home()), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=open(LOG_PATH, "a"), stderr=subprocess.STDOUT)
        except OSError as exc:
            log.error("Falha ao executar %r: %s", argv, exc)

    def launch_terminal(self) -> None:
        if self._lotado():
            self._aviso_cheio()
            return
        jterm = APP_DIR / "jcore" / "JTerm.py"
        if jterm.is_file():
            self.launch([sys.executable, str(jterm)])
            return
        for name in ("foot", "kitty", "alacritty", "xterm", "uxterm"):
            found = shutil.which(name)
            if found:
                self.launch([found])
                return
        self.launch_runner()

    def launch_file_manager(self) -> None:
        """Abre a pasta pessoal no gerenciador instalado, com fallback via xdg-open."""
        if self._lotado():
            self._aviso_cheio()
            return
        for name in ("thunar", "pcmanfm", "pcmanfm-qt", "spacefm", "xfe", "nemo", "dolphin", "nautilus"):
            executable = shutil.which(name)
            if executable:
                self.launch([executable, str(Path.home())])
                return
        xdg_open = shutil.which("xdg-open")
        if xdg_open:
            self.launch([xdg_open, str(Path.home())])
        else:
            log.error("Nenhum gerenciador de arquivos encontrado; instale Thunar/PCManFM ou xdg-utils")

    def launch_runner(self) -> None:
        runner = APP_DIR / "jcore" / "JRun.py"
        if runner.is_file():
            self.launch([sys.executable, str(runner)])
        else:
            log.error("JRun.py não encontrado em %s", APP_DIR)

    def close_active(self) -> None:
        if self.active in self.clients:
            self.close_window(self.clients[self.active])

    def close_window(self, c: Client) -> None:
        """Pede para fechar esta janela, em qualquer workspace, sem mexer no foco."""
        try:
            protocols = c.window.get_wm_protocols() or []
            if self.a["WM_DELETE_WINDOW"] in protocols:
                ev = protocol.event.ClientMessage(
                    window=c.window, client_type=self.a["WM_PROTOCOLS"],
                    data=(32, [self.a["WM_DELETE_WINDOW"], X.CurrentTime, 0, 0, 0]),
                )
                c.window.send_event(ev, event_mask=0, propagate=False)
            else:
                c.window.kill_client()
        except error.BadWindow:
            self.remove(c.wid)

    def remove(self, wid: int) -> None:
        c = self.clients.pop(wid, None)
        if not c:
            return
        for ws in self.workspaces:
            if wid in ws.clients:
                ws.clients.remove(wid)
        self.ignored_unmaps.pop(wid, None)
        if wid in self.mru:
            self.mru.remove(wid)
        if self.active == wid:
            self.active = None
        self._update_client_list()
        self.arrange()
        if self.active is None:
            self.focus(self._mais_recente())

    def request_quit(self) -> None:
        script = Path(__file__).resolve().parent / "jbye.py"
        if script.exists():
            try:
                subprocess.Popen([sys.executable, str(script)], cwd=str(Path.home()),
                                 start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except OSError:
                pass
        self.running = False

    def _property_values(self, win, atom) -> list[int]:
        try:
            prop = win.get_full_property(atom, X.AnyPropertyType)
            return list(prop.value) if prop else []
        except Exception:
            return []

    def _enter_mode(self, nome: Optional[str]) -> None:
        """Modo \"resize\" (como o do sway): captura o teclado; hjkl/setas redimensionam, Enter/Esc saem."""
        if nome == self.mode:
            return
        try:
            if nome:
                self.root.grab_keyboard(True, X.GrabModeAsync, X.GrabModeAsync, X.CurrentTime)
            else:
                self.dpy.ungrab_keyboard(X.CurrentTime)
        except Exception:
            log.warning("não consegui %s o teclado", "capturar" if nome else "soltar")
            return
        self.mode = nome
        log.info("modo: %s", nome or "normal")
        if self.active in self.clients:
            self._set_border(self.clients[self.active])
        self.dpy.flush()

    def _key_resize(self, ev) -> None:
        k = self.key_names.get(ev.detail, "").lower()
        if k in ("return", "escape"):
            self._enter_mode(None)
            return
        direction = {"h": "left", "j": "down", "k": "up", "l": "right"}.get(k, k)
        if direction in ("left", "right", "up", "down"):
            self.resize_tiling(direction)

    def _key(self, ev) -> None:
        state = ev.state
        if self.mode == "resize":
            self._key_resize(ev)
            return
        if not (state & X.Mod4Mask):
            return
        shift = bool(state & X.ShiftMask)
        ctrl = bool(state & X.ControlMask)
        # Xlib não converte todos os keysyms especiais (Left/Right/space) em texto;
        # usamos os keycodes registrados na hora de instalar os atalhos.
        k = self.key_names.get(ev.detail, "").lower()
        if k in ("return", "kp_enter") and not shift and not ctrl:
            self.launch_terminal()
        elif k == "d" and not shift:
            self.launch_runner()
        elif k == "e" and not shift and not ctrl:
            self.launch_file_manager()
        elif k == "q" and shift:
            self.request_quit()

        elif k == "q" and not shift:
            self.close_active()
        elif k == "f" and not shift:
            self.toggle_fullscreen()
        elif k == "space" and not shift:
            self.toggle_float()
        elif k == "tab" and not shift:
            self.focus_step(1)
        elif k == "b" and shift and not ctrl:
            self.bar_visible = not self.bar_visible
            self.arrange()
        elif k in ("b", "v") and not shift and not ctrl:
            self.workspaces[self.current_ws].next_orient = "h" if k == "b" else "v"
        elif k == "t" and not shift and not ctrl:
            c = self.clients.get(self.active)
            tree = self.workspaces[self.current_ws].trees.get(c.monitor) if c else None
            if tree is not None and tree.alternar_divisao(c.wid):
                self.arrange()
        elif k == "c" and shift and not ctrl:
            self.recarregar_cores()
        elif k == "r" and not shift and not ctrl:
            self._enter_mode("resize")
        elif k == "escape" and shift:
            self.running = False
        elif k in ("1", "2", "3", "4"):
            idx = int(k) - 1
            if shift:
                self.send_to_workspace(idx)
            else:
                self.switch_workspace(idx)
        elif ctrl and k in ("left", "right", "up", "down"):
            self.resize_tiling(k)
        elif shift and k in ("h", "j", "k", "l", "left", "right", "up", "down"):
            direction = {"h": "left", "j": "down", "k": "up", "l": "right"}.get(k, k)
            if self.active in self.clients and self.clients[self.active].floating:
                self.resize_tiling(direction)
            else:
                self.reorder(direction)
        elif k in ("left", "right", "up", "down", "h", "j", "k", "l"):
            direction = {"h": "left", "j": "down", "k": "up", "l": "right"}.get(k, k)
            if self.active in self.clients and self.clients[self.active].floating and k in ("left", "right", "up", "down"):
                self.move_floating(direction)
            else:
                self.focus_direction(direction)

    def move_floating(self, direction: str) -> None:
        if self.active not in self.clients:
            return
        c = self.clients[self.active]
        if not c.floating or c.fullscreen:
            return
        c.auto = False
        c.casa = None
        x, y, w, h = c.geom
        if direction == "left": x -= MOVE_STEP
        elif direction == "right": x += MOVE_STEP
        elif direction == "up": y -= MOVE_STEP
        elif direction == "down": y += MOVE_STEP
        c.geom = _prender_na_uniao(
            (max(0, min(x, self.width - w)), max(0, min(y, self.height - h)), w, h), self.monitors)
        c.monitor = self._monitor_for_point(c.geom[0] + w // 2, c.geom[1] + h // 2)
        self.active_monitor = c.monitor
        self.arrange()

    def _start_drag(self, ev) -> None:
        wid = ev.window.id
        if wid == self.desktop_id:
            return
        c = self.clients.get(wid)
        if not c or c.fullscreen or not (ev.state & X.Mod4Mask):
            return
        button = ev.detail
        if button not in (1, 3):
            return
        self.focus(wid)
        # só ARMA o arraste: a janela só vira flutuante quando o mouse andar de verdade (_motion)
        self.drag = {"wid": wid, "button": button, "root_x": ev.root_x, "root_y": ev.root_y,
                     "geom": c.geom, "ativo": False}
        self.dpy.flush()

    def _motion(self, ev) -> None:
        if not self.drag:
            return
        c = self.clients.get(self.drag["wid"])
        if not c or c.fullscreen:
            return
        dx, dy = ev.root_x - self.drag["root_x"], ev.root_y - self.drag["root_y"]
        if not self.drag["ativo"]:
            if abs(dx) < DRAG_MIN and abs(dy) < DRAG_MIN:
                return                      # clique sem arrasto: a janela não muda
            self.drag["ativo"] = True
            c.auto = False
            c.casa = None
            if not c.floating:
                c.floating = True
                self.arrange()
            c.geom = self._geom(c.window)
            self.drag["geom"] = c.geom
        sx, sy, sw, sh = self.drag["geom"]
        if self.drag["button"] == 1:
            x, y = sx + dx, sy + dy
            c.geom = _prender_na_uniao(
                (max(0, min(x, self.width - sw)), max(0, min(y, self.height - sh)), sw, sh),
                self.monitors)
            c.monitor = self._monitor_for_point(c.geom[0] + sw // 2, c.geom[1] + sh // 2)
            self.active_monitor = c.monitor
        elif not c.fixo:
            c.geom = (sx, sy, max(MIN_W, sw + dx), max(MIN_H, sh + dy))
        self._place(c, *c.geom)

    def _button(self, ev) -> None:
        wid = ev.window.id
        if self.desktop_id and wid == self.desktop_id:
            # Só um clique no desktop pode transferir o foco para o JDesk; passar o mouse
            # por ele não rouba o teclado das aplicações.
            try:
                self.dpy.set_input_focus(ev.window, X.RevertToPointerRoot, X.CurrentTime)
            except error.BadWindow:
                pass
            self.dpy.allow_events(X.ReplayPointer, X.CurrentTime)
            return

        if wid not in self.clients:
            self.dpy.allow_events(X.ReplayPointer, X.CurrentTime)
            return

        self.focus(wid)
        if (ev.state & X.Mod4Mask) and ev.detail in (1, 3):
            self._start_drag(ev)
            # A passive grab já está ativa; liberta os eventos seguintes para mover/redimensionar.
            self.dpy.allow_events(X.AsyncPointer, X.CurrentTime)
        else:
            # Reenvia o mesmo clique ao aplicativo (botões, seleção de texto e menus continuam a funcionar).
            self.dpy.allow_events(X.ReplayPointer, X.CurrentTime)

    def _client_message(self, ev) -> None:
        typ = ev.client_type
        data = list(ev.data) if not isinstance(ev.data, tuple) else list(ev.data[1])
        wid = ev.window.id
        if typ == self.a["_NET_ACTIVE_WINDOW"]:
            if wid in self.clients:
                self.focus(wid)
        elif typ == self.a["_NET_CLOSE_WINDOW"]:
            if wid in self.clients:
                self.close_window(self.clients[wid])
        elif typ == self.a["_NET_CURRENT_DESKTOP"] and data:
            self.switch_workspace(int(data[0]))
        elif typ == self.a["_NET_WM_STATE"] and wid in self.clients:
            c = self.clients[wid]
            # action 0=remove, 1=add, 2=toggle; handle fullscreen atom in either slot
            action = data[0] if data else 0
            atoms = data[1:3]
            if self.a["_NET_WM_STATE_FULLSCREEN"] in atoms:
                want = (action == 1) or (action == 2 and not c.fullscreen)
                self._set_fullscreen(c, want)

    def _confirmar_geom(self, c: Client) -> None:
        """ConfigureNotify sintético (ICCCM): diz ao app onde a janela realmente está."""
        x, y, w, h = c.geom
        bw = 0 if c.fullscreen else BORDER
        try:
            ev = protocol.event.ConfigureNotify(
                window=c.window, event=c.window, x=x, y=y,
                width=max(1, w - 2 * bw), height=max(1, h - 2 * bw),
                border_width=bw, above_sibling=X.NONE, override=False)
            c.window.send_event(ev, event_mask=X.StructureNotifyMask, propagate=False)
        except error.BadWindow:
            pass

    def _configure_request(self, ev) -> None:
        wid = ev.window.id
        if self.desktop_id and wid == self.desktop_id:
            self._place_desktop()
            return
        c = self.clients.get(wid)
        mask = ev.value_mask
        values = {}
        for bit, name in ((X.CWX, "x"), (X.CWY, "y"), (X.CWWidth, "width"),
                          (X.CWHeight, "height"), (X.CWBorderWidth, "border_width"),
                          (X.CWSibling, "sibling"), (X.CWStackMode, "stack_mode")):
            if mask & bit:
                values[name] = getattr(ev, name)
        if c is None:
            try:
                ev.window.configure(**values)
            except error.BadWindow:
                pass
            return
        if c.fullscreen:
            self._confirmar_geom(c)
            return
        if c.floating:
            x, y, w, h = c.geom
            if not c.auto:
                x, y = values.get("x", x), values.get("y", y)
            elif "x" in values or "y" in values:
                # Posicionada pelo JWM (ex.: Firefox restaurando a posição da sessão): só o tamanho vale.
                # Mexer na janela (arrastar, Super+setas, redimensionar, Super+Espaço) devolve o controle.
                if not c.ign:
                    log.info("ignorando pedido de posição de '%s' (%s)", c.title or c.wm_class, values)
                c.ign += 1
            mnw, mnh = self._minimo(c)
            if "width" in values:       # o app fala em tamanho interno; c.geom é externo
                w = max(mnw, values["width"] + 2 * BORDER)
            if "height" in values:
                h = max(mnh, values["height"] + 2 * BORDER)
            c.geom = (x, y, w, h)
            c.monitor = self._monitor_for_point(x + w // 2, y + h // 2)
            self.arrange()
            self._confirmar_geom(c)     # geometria igual não gera ConfigureNotify do servidor
            return
        self.arrange()

    def _handle(self, ev) -> None:
        if self._randr_base is not None and ev.type in (self._randr_base, self._randr_base + 1):
            if self._layout_proc is None:      # (rajada de eventos: o prazo só é empurrado, nunca multiplicado)
                self._monitores_em = time.monotonic() + RANDR_DEBOUNCE
        elif ev.type == X.MapNotify and ev.override:
            self._ver_dock(ev.window)
        elif ev.type == X.MapRequest:
            self.manage(ev.window)
        elif ev.type == X.ConfigureRequest:
            self._configure_request(ev)
        elif ev.type == X.DestroyNotify:
            self.docks.discard(ev.window.id)
            self.remove(ev.window.id)
        elif ev.type == X.UnmapNotify:
            wid = ev.window.id
            count = self.ignored_unmaps.get(wid, 0)
            if count:
                if count <= 1:
                    self.ignored_unmaps.pop(wid, None)
                else:
                    self.ignored_unmaps[wid] = count - 1
            elif wid in self.clients:
                self.remove(wid)
        elif ev.type == X.KeyPress:
            self._key(ev)
        elif ev.type == X.ButtonPress:
            self._button(ev)
        elif ev.type == X.EnterNotify:
            if (FOCUS_FOLLOWS_MOUSE and ev.mode == X.NotifyNormal
                    and ev.detail not in (X.NotifyInferior, X.NotifyVirtual, X.NotifyNonlinearVirtual)):
                wid = ev.window.id
                if wid in self.clients and self.clients[wid].workspace == self.current_ws:
                    self.focus(wid)
            # O JDesk não recebe foco ao mero movimento do ponteiro; use clique ou atalho.
        elif ev.type == X.MotionNotify:
            self._motion(ev)
        elif ev.type == X.ButtonRelease:
            if self.drag:
                moveu = self.drag.get("ativo")
                self.drag = None
                try:
                    self.dpy.ungrab_pointer(X.CurrentTime)
                except Exception:
                    pass
                if moveu:
                    self.arrange()
        elif ev.type == X.PropertyNotify:
            wid = ev.window.id
            if wid in self.clients and ev.atom in (self.a["WM_NAME"], self.a["_NET_WM_NAME"], self.a["WM_CLASS"]):
                c = self.clients[wid]
                c.title, c.wm_class = self._title(c.window), self._class(c.window)
            elif wid in self.clients and ev.atom == self.a["WM_NORMAL_HINTS"]:
                self._atualizar_fixo(self.clients[wid])
        elif ev.type == X.ClientMessage:
            self._client_message(ev)
        elif ev.type == X.ConfigureNotify and ev.window.id == self.root.id:
            self._refresh_size()
            self._refresh_monitors()
            self._place_desktop()
            self.arrange()

    def run(self) -> None:
        """Dorme em select() até chegar evento do X (ou até a próxima checagem de monitores):
        o WM parado não gasta CPU, e um erro num evento não derruba a sessão."""
        fd = self.dpy.fileno()
        next_filhos = time.monotonic() + CHECK_FILHOS
        # SIGUSR1 (ex.: `tema` do JShell) = recarregar cores. O pipe acorda o select na hora.
        self._sig_r, sig_w = os.pipe()
        os.set_blocking(self._sig_r, False)
        os.set_blocking(sig_w, False)
        try:
            signal.set_wakeup_fd(sig_w)
            signal.signal(signal.SIGUSR1, lambda *_: setattr(self, "_pedir_recarga", True))
            # SIGUSR2 = reler monitores já (o VGA não tem hotplug: plugou/desplugou, `pkill -USR2 -f JWM.py`)
            signal.signal(signal.SIGUSR2, lambda *_: setattr(self, "_monitores_em", time.monotonic()))
        except (ValueError, OSError):
            log.warning("Sem SIGUSR1: a recarga de cores só funciona pelo atalho")
        # SIGTERM/SIGINT saem pelo mesmo caminho do Super+Shift+Esc (shutdown no finally).
        def _encerrar(num, _quadro):
            log.info("Sinal %s recebido", signal.Signals(num).name)
            self.running = False
        try:
            signal.signal(signal.SIGTERM, _encerrar)
            signal.signal(signal.SIGINT, _encerrar)
        except (ValueError, OSError):
            log.warning("Sem tratamento de SIGTERM/SIGINT")
        try:
            while self.running:
                while self.dpy.pending_events():
                    try:
                        self._handle(self.dpy.next_event())
                    except Exception:
                        log.exception("Erro ao tratar evento do X11 (ignorado)")
                    if not self.running:
                        break
                if not self.running:
                    break
                self._write_state()
                self._tick_anim()
                if self._pedir_recarga:
                    self._pedir_recarga = False
                    self.recarregar_cores()
                self._tick_recarga()
                now = time.monotonic()
                if now >= next_filhos:
                    _girar_log()   # só aqui e na subida: nunca durante o encerramento
                    try:
                        self._check_solo_bar()
                        self._check_desktop()
                    except Exception:
                        log.exception("Erro ao checar processos filhos (ignorado)")
                    next_filhos = now + CHECK_FILHOS
                if self._layout_proc is not None or (self._monitores_em is not None and now >= self._monitores_em):
                    self._monitores_em = None
                    try:
                        self._poll_outputs()
                    except Exception:
                        log.exception("Erro ao tratar mudança de monitores (ignorado)")
                prazos = [next_filhos - now]
                if self._monitores_em is not None:
                    prazos.append(self._monitores_em - now)
                if self._layout_proc is not None:
                    prazos.append(0.3)
                if self._anim or self._recarga:
                    prazos.append(0.016)
                lidos, _, _ = select.select([fd, self._sig_r], [], [], max(0.01, min(prazos)))
                if self._sig_r in lidos:
                    try:
                        os.read(self._sig_r, 256)
                    except OSError:
                        pass
        except KeyboardInterrupt:
            pass
        finally:
            try:
                signal.set_wakeup_fd(-1)
            except (ValueError, OSError):
                pass
            self.shutdown()

    def shutdown(self) -> None:
        log.info("Encerrando JWM")
        # Deixa uma cortina escura cobrir o desktop antes do X encerrar.
        birds = None
        if not self.bare and os.environ.get("JBIRDS", "1").strip() != "0":
            try:
                script = APP_DIR / "jcore" / "jbirds.py"
                if script.is_file():
                    birds = subprocess.Popen([sys.executable, str(script), "--saida"])
                    birds.wait(timeout=1.5)
            except (OSError, subprocess.SubprocessError):
                if birds and birds.poll() is None:
                    birds.kill()
        try:
            STATE_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            if self.drag:
                self.dpy.ungrab_pointer(X.CurrentTime)
            for c in list(self.clients.values()):
                try:
                    c.window.configure(border_width=0)
                except error.BadWindow:
                    pass
            if self.desktop_id:
                try:
                    self.dpy.create_resource_object("window", self.desktop_id).configure(border_width=0)
                except Exception:
                    pass
            # Fechar JDesk de forma normal; o X server também encerra os clientes ao sair da sessão.
            if self.desktop_proc and self.desktop_proc.poll() is None:
                self.desktop_proc.terminate()
                try:
                    self.desktop_proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    self.desktop_proc.kill()
            if self.bar_proc and self.bar_proc.poll() is None:
                self.bar_proc.terminate()
                try:
                    self.bar_proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    self.bar_proc.kill()
            try:
                self.root.change_property(self.a["_NET_ACTIVE_WINDOW"], Xatom_window(), 32, [X.NONE])
                self.root.delete_property(self.a["_NET_SUPPORTING_WM_CHECK"])
            except Exception:
                pass
            self.dpy.sync()
            self.dpy.close()
        except Exception:
            log.exception("Erro durante encerramento")


def Xatom_atom():
    from Xlib import Xatom
    return Xatom.ATOM


def Xatom_window():
    from Xlib import Xatom
    return Xatom.WINDOW


def Xatom_cardinal():
    from Xlib import Xatom
    return Xatom.CARDINAL


def main() -> int:
    parser = argparse.ArgumentParser(description="JWM: window manager X11 do ecossistema J", allow_abbrev=False,
                                     epilog="Sem opção: JWM e a JBar no rodapé, sem JDesk.")
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument("--desk", dest="modo", action="store_const", const="desk",
                      help="JDesk como fundo (a JBar é a dele)")
    modo.add_argument("--bare", dest="modo", action="store_const", const="bare",
                      help="só o WM: sem JDesk, sem JBar e sem extras")
    modo.add_argument("--no-ui", "--no-jdesk", dest="modo", action="store_const", const="padrao",
                      help="apelidos do modo padrão (compatibilidade)")

    args = parser.parse_args()
    escolhido = args.modo or "padrao"
    try:
        JWM(jdesk=escolhido == "desk", solo_bar=escolhido == "padrao", bare=escolhido == "bare").run()
    except SystemExit as exc:
        return int(exc.code or 0)
    except Exception:
        log.exception("JWM terminou com erro; veja %s", LOG_PATH)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
