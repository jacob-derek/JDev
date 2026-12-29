"""Popups da JBar e lógica pura, sem dependências externas.

PopupBase (sem moldura, fecha com clique fora/Esc) é a base de tudo: CalendarioPopup, VolumePopup e o
PainelCentral (relógio, calendário, notificações do JToast, botões rápidos e volume). As cores vêm
sempre do jtheme.
"""
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path


def grade_mes(ano, mes, hoje=None):
    """Retorna seis semanas (domingo a sábado), incluindo dias adjacentes."""
    hoje = hoje or date.today()
    dia1 = date(ano, mes, 1)
    offset = (dia1.weekday() + 1) % 7   # Python: segunda=0; grade: domingo=0
    base = dia1 - timedelta(days=offset)
    return [[[(d := base + timedelta(days=i)).day, d.month == mes, d == hoje] for i in range(s, s + 7)]
            for s in range(0, 42, 7)]


def mouse_para_percentual(x, largura, minimo=0, maximo=100):
    if largura <= 0:
        return minimo
    return round(max(minimo, min(maximo, (x / largura) * (maximo - minimo) + minimo)))


def limitar_popup(x, y, largura, altura, tela_w, tela_h, origem_y=None):
    """Prende popup à tela e tenta posicioná-lo acima da pílula."""
    x = max(0, min(int(x), max(0, tela_w - largura)))
    y = int(y if origem_y is None else origem_y - altura)
    y = max(0, min(y, max(0, tela_h - altura)))
    return x, y


# ── textos em português ───────────────────────────────────────────────────────
MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
         "outubro", "novembro", "dezembro")
DIAS = ("dom", "seg", "ter", "qua", "qui", "sex", "sáb")
DIAS_EXTENSO = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


def data_extenso(d):
    """'quinta-feira, 10 de dezembro' (sem depender do locale do sistema)."""
    return f"{DIAS_EXTENSO[d.weekday()]}, {d.day} de {MESES[d.month - 1]}"


def hora_curta(ts):
    try:
        return time.strftime("%H:%M", time.localtime(float(ts)))
    except (OverflowError, OSError, ValueError, TypeError):
        return "--:--"


def cortar(texto, n):
    texto = " ".join(str(texto or "").split())
    return texto if len(texto) <= n else texto[: max(1, n - 1)].rstrip() + "…"


def cor_nivel(pct, warn=65, crit=85):
    """Cor do medidor de RAM/CPU: verde, amarelo ou vermelho (apagado sem leitura)."""
    if pct is None:
        return DIM
    return RED if pct >= crit else YELLOW if pct >= warn else GREEN


def proximo_tema(nomes, atual):
    """O tema seguinte da lista (dá a volta); sem atual conhecido, o primeiro."""
    nomes = list(nomes)
    if not nomes:
        return None
    return nomes[(nomes.index(atual) + 1) % len(nomes)] if atual in nomes else nomes[0]


# ── estado e comandos do JToast (arquivos em ~/.cache; sem D-Bus) ───────────────
def _cache_dir():
    return os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")


def caminho_estado_toast():
    return os.path.join(_cache_dir(), "jtoast-state.json")


def caminho_cmd_toast():
    return os.path.join(_cache_dir(), "jtoast-cmd.json")


def _pid_vivo(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


_cache_toast = {"caminho": None, "mtime": None, "dados": {}}


def ler_estado_toast(caminho=None, vivo=_pid_vivo):
    """Estado escrito pelo JToast; {} se não existe, está ilegível ou o JToast não está mais rodando.
    Só relê o JSON quando o arquivo muda."""
    caminho = caminho or caminho_estado_toast()
    try:
        mtime = os.stat(caminho).st_mtime_ns
    except OSError:
        return {}
    c = _cache_toast
    if c["caminho"] != caminho or c["mtime"] != mtime:
        try:
            with open(caminho, encoding="utf-8") as f:
                dados = json.load(f)
        except (OSError, ValueError):
            dados = {}
        c.update(caminho=caminho, mtime=mtime, dados=dados if isinstance(dados, dict) else {})
    dados = c["dados"]
    return dados if dados and vivo(dados.get("pid")) else {}


def enviar_comando_toast(cmd, valor=None, caminho=None):
    """Escreve o comando (limpar | lidas | dnd) para o JToast, de forma atômica. False se não conseguiu."""
    caminho = caminho or caminho_cmd_toast()
    dados = {"seq": time.time_ns(), "cmd": cmd}
    if valor is not None:
        dados["valor"] = valor
    try:
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        tmp = f"{caminho}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dados, f)
        os.replace(tmp, caminho)
        return True
    except OSError:
        return False


# ── Wi-Fi e Bluetooth: o botão só mexe no que a máquina de fato permite ────────────
def _rodar(cmd, timeout=1.5):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def _rodar_ok(cmd, timeout=5):
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=timeout).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def parse_rfkill(saida):
    """[(soft_bloqueado, hard_bloqueado)] de um `rfkill list <tipo>`; lista vazia se não há dispositivo."""
    entradas = []
    for bloco in re.split(r"^\d+:", saida or "", flags=re.M)[1:]:
        soft = re.search(r"Soft blocked:\s*(yes|no)", bloco)
        hard = re.search(r"Hard blocked:\s*(yes|no)", bloco)
        if soft and hard:
            entradas.append((soft.group(1) == "yes", hard.group(1) == "yes"))
    return entradas


def parse_nmcli_radio(saida):
    t = (saida or "").strip().lower()
    return True if t == "enabled" else False if t == "disabled" else None


def parse_bluetoothctl_show(saida):
    m = re.search(r"Powered:\s*(yes|no)", saida or "")
    return None if not m else m.group(1) == "yes"


def parse_ssid_wpa(saida):
    m = re.search(r"^ssid=(.+)$", saida or "", re.M)
    return m.group(1).strip() if m else ""


def interfaces_wifi(sysnet="/sys/class/net"):
    try:
        return [n for n in sorted(os.listdir(sysnet)) if os.path.isdir(os.path.join(sysnet, n, "wireless"))]
    except OSError:
        return []


def _rfkill_gravavel():
    return os.access("/dev/rfkill", os.W_OK)


def _operstate(sysnet, iface):
    try:
        with open(os.path.join(sysnet, iface, "operstate"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _ssid(rodar, which, ifaces):
    if which("iwgetid"):
        return (rodar(["iwgetid", "-r"]) or "").strip()
    if which("wpa_cli"):
        for i in ifaces:
            ssid = parse_ssid_wpa(rodar(["wpa_cli", "-i", i, "status"]))
            if ssid:
                return ssid
    return ""


def estado_wifi(rodar=_rodar, which=shutil.which, sysnet="/sys/class/net", gravavel=_rfkill_gravavel):
    """{'presente', 'ligado', 'controle' (nmcli|rfkill|None = só leitura), 'detalhe' (SSID)}.
    Não assume NetworkManager: sem ele cai no rfkill e, sem permissão, só mostra o estado."""
    ifaces = interfaces_wifi(sysnet)
    rf = parse_rfkill(rodar(["rfkill", "list", "wifi"])) if which("rfkill") else []
    if not ifaces and not rf:
        return {"presente": False, "ligado": None, "controle": None, "detalhe": ""}
    ligado, controle = None, None
    if which("nmcli"):
        v = parse_nmcli_radio(rodar(["nmcli", "radio", "wifi"]))   # NM parado: sem saída -> segue
        if v is not None:
            ligado, controle = v, "nmcli"
    if ligado is None and rf:
        ligado = any(not s and not h for s, h in rf)
        controle = "rfkill" if gravavel() and not any(h for _s, h in rf) else None
    if ligado is None:
        ligado = any(_operstate(sysnet, i) == "up" for i in ifaces)
    return {"presente": True, "ligado": ligado, "controle": controle,
            "detalhe": _ssid(rodar, which, ifaces) if ligado else ""}


def estado_bluetooth(rodar=_rodar, which=shutil.which, gravavel=_rfkill_gravavel):
    """Mesmo formato do Wi-Fi. Sem controlador (ou sem bluetoothd): presente=False e o botão some."""
    if which("bluetoothctl"):
        v = parse_bluetoothctl_show(rodar(["bluetoothctl", "show"]))
        if v is not None:
            return {"presente": True, "ligado": v, "controle": "bluetoothctl", "detalhe": ""}
    if which("rfkill"):
        rf = parse_rfkill(rodar(["rfkill", "list", "bluetooth"]))
        if rf:
            return {"presente": True, "ligado": any(not s and not h for s, h in rf),
                    "controle": "rfkill" if gravavel() and not any(h for _s, h in rf) else None, "detalhe": ""}
    return {"presente": False, "ligado": None, "controle": None, "detalhe": ""}


def comando_alternar(tipo, info):
    """argv que liga/desliga o rádio ('wifi' ou 'bt'); None se a máquina não deixa controlar."""
    if not info or not info.get("controle") or info.get("ligado") is None:
        return None
    ligar = not info["ligado"]
    c = info["controle"]
    if c == "nmcli":
        return ["nmcli", "radio", "wifi", "on" if ligar else "off"]
    if c == "bluetoothctl":
        return ["bluetoothctl", "power", "on" if ligar else "off"]
    if c == "rfkill":
        return ["rfkill", "unblock" if ligar else "block", "wifi" if tipo == "wifi" else "bluetooth"]
    return None


class Radios:
    """Estado de Wi-Fi/Bluetooth lido numa thread (os comandos podem demorar; o Tk nunca espera)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._ocupado = False
        self.wifi = None      # None = ainda não lido
        self.bt = None

    def atualizar(self):
        w, b = estado_wifi(), estado_bluetooth()
        with self._lock:
            self.wifi, self.bt = w, b

    def atualizar_async(self):
        with self._lock:
            if self._ocupado:
                return
            self._ocupado = True

        def _rodar_tudo():
            try:
                self.atualizar()
            finally:
                self._ocupado = False
        threading.Thread(target=_rodar_tudo, daemon=True).start()

    def snapshot(self):
        with self._lock:
            return self.wifi, self.bt

    def alternar_async(self, tipo, ao_terminar=None):
        info = self.snapshot()[0 if tipo == "wifi" else 1]
        cmd = comando_alternar(tipo, info)
        if cmd is None:
            return False

        def _fazer():
            _rodar_ok(cmd)
            self.atualizar()
            if ao_terminar:
                ao_terminar()
        threading.Thread(target=_fazer, daemon=True).start()
        return True


RADIOS = Radios()


def aquecer():
    """A JBar chama ao subir: quando o painel abrir, o estado dos rádios já está lido."""
    RADIOS.atualizar_async()


# ── ferramentas e tema ───────────────────────────────────────────────────────────
RAIZ = Path(__file__).resolve().parent.parent

try:
    import jcore.jtheme as jtheme
    from jcore.jtheme import (DESK_BG as BAR_BG, PILL_BG, PILL_HOVER, LINE, FG, DIM, FOCUS, CYAN, RED, GREEN,
                        YELLOW, BLUE, DARK, ON_ACCENT, GAP, PILL_H, BAR_FONT)
except ImportError:   # sem o jtheme.py ao lado vale o Tokyo Night embutido
    jtheme = None
    BAR_BG, PILL_BG, PILL_HOVER, LINE = "#13141c", "#1f2335", "#2a2f45", "#292e42"
    FG, DIM, FOCUS, CYAN, RED, DARK, ON_ACCENT = "#a9b1d6", "#565f89", "#b04a67", "#7dcfff", "#f7768e", "#16161e", "#fbe9ef"
    GREEN, YELLOW, BLUE = "#9ece6a", "#e0af68", "#7aa2f7"
    GAP, PILL_H, BAR_FONT = 8, 34, 12

import jcore.janim as janim

_ACENTOS = ("FOCUS", "CYAN", "RED", "GREEN", "YELLOW", "BLUE")
for _n in _ACENTOS:      # as mesmas cores "NES" da JBar, derivadas do tema
    globals()[_n] = janim.viva(globals()[_n], bool(jtheme and getattr(jtheme, "PAPEL", False)))

_NOMES_COR = (("BAR_BG", "DESK_BG"), ("PILL_BG", "PILL_BG"), ("PILL_HOVER", "PILL_HOVER"), ("LINE", "LINE"),
              ("FG", "FG"), ("DIM", "DIM"), ("FOCUS", "FOCUS"), ("CYAN", "CYAN"), ("RED", "RED"),
              ("GREEN", "GREEN"), ("YELLOW", "YELLOW"), ("BLUE", "BLUE"), ("DARK", "DARK"),
              ("ON_ACCENT", "ON_ACCENT"))


def recarregar_paleta(tema=None):
    """Relê as cores do jtheme (já recarregado pela JBar, que passa o módulo em `tema`: assim os dois
    olham o mesmo objeto). Popups abertos DEPOIS disto saem no tema novo."""
    global COR_GATO_CINZA, jtheme
    if tema is not None:
        jtheme = tema
    if jtheme is None:
        return
    g = globals()
    for aqui, no_tema in _NOMES_COR:
        g[aqui] = getattr(jtheme, no_tema)
    for n in _ACENTOS:
        g[n] = janim.viva(g[n], bool(getattr(jtheme, "PAPEL", False)))
    COR_GATO_CINZA = {"B": FG, "D": DIM, "E": DARK, "N": RED, "Z": CYAN, "H": RED}


try:   # a gatinha é a mesma da JBar (importada, nunca copiada)
    import jcore.jcatsprite as jcat
except ImportError:
    jcat = None
try:   # sons do painel (opcional): sem o jsom.py/assets, silêncio
    from jcore import jsom as _jsom
    _tocar = _jsom.tocar
except ImportError:
    def _tocar(_nome):
        return False


def achar_script(*candidatos, raiz=None):
    raiz = Path(raiz) if raiz else RAIZ
    return next((raiz / c for c in candidatos if (raiz / c).is_file()), None)


def abrir_destacado(script, args=()):
    """Abre uma ferramenta gráfica sem prender nada; False se não conseguiu."""
    if script is None:
        return False
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(
        [str(RAIZ)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))}
    try:
        proc = subprocess.Popen([sys.executable, str(script), *args], env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return False
    threading.Thread(target=proc.wait, daemon=True).start()
    return True


def tema_gravado():
    if jtheme is None:
        return None
    try:
        nome = jtheme._resolver(jtheme._arquivo().read_text(encoding="utf-8"))
    except OSError:
        nome = None
    return nome or jtheme.PADRAO


def recarregar_jwm():
    """SIGUSR1 no JWM (ele relê as cores). Só sinaliza um processo que é mesmo o JWM."""
    try:
        with open(os.path.join(_cache_dir(), "jwm-state.json"), encoding="utf-8") as f:
            pid = int(json.load(f)["pid"])
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            if b"JWM.py" not in f.read():
                return False
        os.kill(pid, signal.SIGUSR1)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def trocar_para_proximo_tema():
    """Grava o próximo tema do jtheme e pede ao JWM que recarregue. Devolve o nome novo (None se não deu)."""
    if jtheme is None:
        return None
    nomes = [n for n in jtheme.THEMES if n != "wallpaper"]
    novo = proximo_tema(nomes, tema_gravado())
    try:
        arq = jtheme._arquivo()
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text(novo + "\n", encoding="utf-8")
    except OSError:
        return None
    recarregar_jwm()
    return novo


# ── volume (compartilhado entre o VolumePopup e o painel) ─────────────────────────
def em_thread(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def definir_volume(valor):
    valor = max(0, min(100, int(valor)))
    if shutil.which("pactl"):
        _rodar_ok(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{valor}%"], timeout=1)
    elif shutil.which("amixer"):
        _rodar_ok(["amixer", "set", "Master", f"{valor}%"], timeout=1)


def alternar_mudo():
    if shutil.which("pactl"):
        _rodar_ok(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"], timeout=1)
    elif shutil.which("amixer"):
        _rodar_ok(["amixer", "set", "Master", "toggle"], timeout=1)


# ══════════════════════════════════════════════════════════════════════════════
#  Tk
# ══════════════════════════════════════════════════════════════════════════════
import _tkinter  # noqa: E402
import tkinter as tk  # noqa: E402
from tkinter import font as tkfont  # noqa: E402


class PopupBase(tk.Toplevel):
    """Popup sem moldura, com fechamento por clique externo e Escape."""
    def __init__(self, barra, pill, largura, altura, abrir=True):
        super().__init__(barra)
        self.barra, self.pill = barra, pill
        self.overrideredirect(True)
        self.configure(bg=BAR_BG)
        self.attributes("-topmost", True)
        self.withdraw()
        self.bind("<Escape>", lambda e: self.fechar())
        self.bind_all("<Button-1>", self._clique_global, add="+")
        self.bind_all("<Button-2>", self._clique_global, add="+")
        self.bind_all("<Button-3>", self._clique_global, add="+")
        self.bind_all("<Escape>", self._escape_global, add="+")
        if abrir:
            self.abrir(largura, altura)

    def abrir(self, largura, altura):
        self._mostrar(largura, altura)
        self._pegar_grab()

    def _pegar_grab(self):
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _mostrar(self, w, h):
        self.update_idletasks()
        px = self.barra.winfo_rootx() + self.pill[0]
        py = self.barra.winfo_rooty() + self.pill[1]
        x, y = limitar_popup(px, py - h, w, h, self.winfo_screenwidth(), self.winfo_screenheight(), py)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.deiconify()
        self.lift()

    def _escape_global(self, e):
        self.fechar()
        return "break"

    def _clique_global(self, e):
        try:
            widget = e.widget
            dentro_popup = widget == self or str(widget).startswith(str(self))
            dentro_pilula = widget == self.barra
            if not dentro_popup and not dentro_pilula:
                self.fechar()
        except tk.TclError:
            self.fechar()

    def fechar(self):
        try:
            self.grab_release()
            self.unbind_all("<Button-1>")
            self.unbind_all("<Button-2>")
            self.unbind_all("<Button-3>")
            self.unbind_all("<Escape>")
            self.destroy()
        except tk.TclError:
            pass


class CalendarioPopup(PopupBase):
    MESES = MESES
    DIAS = DIAS

    def __init__(self, barra, pill):
        self.ano, self.mes = date.today().year, date.today().month
        super().__init__(barra, pill, 252, 286)
        self._montar()

    def _botao(self, parent, text, command, **kw):
        b = tk.Button(parent, text=text, command=command, bg=PILL_BG, fg=FG, activebackground=PILL_HOVER,
                      activeforeground=FG, bd=0, relief="flat",
                      font=(self.barra.font.actual("family"), BAR_FONT), padx=6, **kw)
        b.pack(side=kw.pop("side", "left"))
        return b

    def _montar(self):
        for w in self.winfo_children():
            w.destroy()
        fam = self.barra.font.actual("family")
        head = tk.Frame(self, bg=BAR_BG)
        head.pack(fill="x", padx=8, pady=(8, 4))
        self._botao(head, "‹", lambda: self._mudar(-1))
        tk.Label(head, text=f"{self.MESES[self.mes - 1].title()} {self.ano}", bg=BAR_BG, fg=FG,
                 font=(fam, BAR_FONT, "bold")).pack(side="left", expand=True)
        self._botao(head, "›", lambda: self._mudar(1))
        grid = tk.Frame(self, bg=BAR_BG)
        grid.pack(padx=8)
        for i, d in enumerate(self.DIAS):
            tk.Label(grid, text=d, bg=BAR_BG, fg=DIM, width=4, font=(fam, BAR_FONT - 1)).grid(row=0, column=i)
        for r, semana in enumerate(grade_mes(self.ano, self.mes, date.today()), 1):
            for c, (dia, atual, eh_hoje) in enumerate(semana):
                bg = FOCUS if eh_hoje else PILL_BG
                fg = ON_ACCENT if eh_hoje else (FG if atual else DIM)
                tk.Label(grid, text=str(dia), bg=bg, fg=fg, width=3, padx=2, pady=3,
                         font=(fam, BAR_FONT)).grid(row=r, column=c, padx=1, pady=1)
        rodape = tk.Frame(self, bg=BAR_BG)
        rodape.pack(fill="x", padx=8, pady=6)
        self._botao(rodape, "hoje", self._hoje)

    def _mudar(self, delta):
        self.mes += delta
        if self.mes < 1:
            self.mes, self.ano = 12, self.ano - 1
        if self.mes > 12:
            self.mes, self.ano = 1, self.ano + 1
        self._montar()

    def _hoje(self):
        self.ano, self.mes = date.today().year, date.today().month
        self._montar()


class VolumePopup(PopupBase):
    def __init__(self, barra, pill):
        super().__init__(barra, pill, 260, 220)
        self.volume = barra.dados.get("vol") or 0
        self.muted = bool(barra.dados.get("muted"))
        self._montar()
        self.after(80, self._listar_sinks)

    def _montar(self):
        fam = self.barra.font.actual("family")
        for w in self.winfo_children():
            w.destroy()
        tk.Label(self, text="Volume", bg=BAR_BG, fg=FG, font=(fam, BAR_FONT, "bold")).pack(pady=(10, 5))
        self.canvas = tk.Canvas(self, width=220, height=24, bg=BAR_BG, highlightthickness=0)
        self.canvas.pack(padx=16)
        self.canvas.bind("<Button-1>", self._slider)
        self.canvas.bind("<B1-Motion>", self._slider)
        self._desenhar_slider()
        row = tk.Frame(self, bg=BAR_BG)
        row.pack(pady=5)
        tk.Button(row, text="Mudo" if not self.muted else "Ativar som", command=self._mudo, bg=PILL_BG, fg=FG,
                  activebackground=PILL_HOVER, bd=0, padx=10).pack()
        self.lista = tk.Frame(self, bg=BAR_BG)
        self.lista.pack(fill="x", padx=8, pady=(2, 8))

    def _desenhar_slider(self):
        self.canvas.delete("all")
        self.canvas.create_line(8, 12, 212, 12, fill=PILL_BG, width=6, capstyle="round")
        x = 8 + (self.volume / 100) * 204
        self.canvas.create_line(8, 12, x, 12, fill=CYAN, width=6, capstyle="round")
        self.canvas.create_oval(x - 6, 6, x + 6, 18, fill=FOCUS, outline="")
        self.canvas.create_text(220, 12, text=f"{self.volume}%", anchor="e", fill=FG,
                                font=(self.barra.font.actual("family"), BAR_FONT - 1))

    def _slider(self, e):
        self.volume = mouse_para_percentual(max(0, min(204, e.x - 8)), 204)
        self._desenhar_slider()
        em_thread(definir_volume, self.volume)

    def _mudo(self):
        em_thread(alternar_mudo)
        self.muted = not self.muted
        self._montar()

    def _listar_sinks(self):
        fam = self.barra.font.actual("family")
        if not shutil.which("pactl"):
            tk.Label(self.lista, text="Saídas indisponíveis (pactl não encontrado)", bg=BAR_BG, fg=DIM,
                     font=(fam, BAR_FONT - 1)).pack()
            return
        try:
            res = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True,
                                 timeout=1, check=False)
            sinks = [linha.split("\t") for linha in res.stdout.splitlines() if linha.strip()]
            amigaveis = {}
            try:
                detalhes = subprocess.run(["pactl", "list", "sinks"], capture_output=True, text=True,
                                          timeout=1, check=False).stdout
                for b in detalhes.split("Sink #"):
                    m = re.search(r"Name: (.+)\n.*?Description: (.+)", b, re.S)
                    if m:
                        amigaveis[m.group(1).strip()] = m.group(2).strip()
            except Exception:
                pass
            for sink in sinks:
                if len(sink) < 2:
                    continue
                nome = sink[1]
                tk.Button(self.lista, text=amigaveis.get(nome, nome),
                          command=lambda n=nome: em_thread(self._trocar_sink, n), bg=PILL_BG, fg=FG,
                          activebackground=PILL_HOVER, bd=0, anchor="w").pack(fill="x", pady=1)
            if not sinks:
                tk.Label(self.lista, text="Nenhuma saída encontrada", bg=BAR_BG, fg=DIM).pack()
        except Exception:
            tk.Label(self.lista, text="Não foi possível listar saídas", bg=BAR_BG, fg=DIM).pack()

    def _trocar_sink(self, nome):
        _rodar_ok(["pactl", "set-default-sink", nome], timeout=1)


# ══════════════════════════════════════════════════════════════════════════════
#  Painel central
# ══════════════════════════════════════════════════════════════════════════════
COR_GATO_CINZA = {"B": FG, "D": DIM, "E": DARK, "N": RED, "Z": CYAN, "H": RED}
MAX_CARTOES = 4


class VigiaFora:
    """Vê cliques (e Esc) em qualquer lugar da tela pelo XInput2, sem grab: o clique segue para o
    programa clicado e o foco não muda."""
    _d = None          # uma conexão só, reaproveitada entre aberturas

    def __init__(self):
        from Xlib import display
        from Xlib.ext import xinput
        self.xi = xinput
        if VigiaFora._d is None:
            d = display.Display()
            # 2.2: eventos "raw" chegam mesmo quando outro programa (ou o JWM) segura o mouse
            v = xinput.XIQueryVersion(display=d.display, opcode=d.display.get_extension_major(xinput.extname),
                                      major_version=2, minor_version=2)
            if (v.major_version, v.minor_version) < (2, 1):
                d.close()
                raise RuntimeError("XInput antigo")
            VigiaFora._d = d
        self.d = VigiaFora._d
        self.raiz = self.d.screen().root
        self.esc = self.d.keysym_to_keycode(0xff1b)
        self.eventos()                      # descarta o que sobrou da vez anterior
        self._pedir(xinput.RawButtonPressMask | xinput.RawKeyPressMask)

    def _pedir(self, mascara):
        self.raiz.xinput_select_events([(self.xi.AllMasterDevices, mascara)])
        self.d.sync()

    def eventos(self):
        """[(x, y)] dos cliques e [None] para cada Esc desde a última chamada."""
        saida = []
        while self.d.pending_events():
            ev = self.d.next_event()
            tipo = getattr(ev, "evtype", None)
            if tipo not in (self.xi.RawButtonPress, self.xi.RawKeyPress):
                continue
            detalhe = struct.unpack_from("=I", ev.data, 6)[0]
            if tipo == self.xi.RawKeyPress:
                if detalhe == self.esc:
                    saida.append(None)
            elif detalhe in (1, 2, 3):      # a roda do mouse não fecha
                p = self.raiz.query_pointer()
                saida.append((p.root_x, p.root_y))
        return saida

    def fechar(self):
        try:
            self._pedir(0)
        except Exception:
            pass


def faixas_gaveta(x, largura, altura, raio=9):
    """Recorte com cantos em degrau (poucos retângulos) da parte visível, de x até a borda direita."""
    w = largura - x
    if w <= 0:
        return []
    if w <= 2 * raio:
        return [(x, raio, w, altura - 2 * raio)]
    a, b, c = raio, raio * 2 // 3, raio // 3
    saida = [(x, a, w, altura - 2 * a)]
    for topo, alt, rec in ((0, c, b), (c, b - c, c), (b, a - b, 1)):
        for y in (topo, altura - topo - alt):
            saida.append((x + rec, y, w - 2 * rec, alt))
    return saida


class PainelCentral(PopupBase):
    """Relógio, calendário, últimas notificações (JToast), botões rápidos e volume, num canvas só
    (cápsulas arredondadas como as da JBar). Só lê o estado do JToast; para limpar, marcar como lido ou
    ligar o não perturbe, escreve o arquivo de comandos que o JToast observa."""

    LARG = round(BAR_FONT * 31.5)

    def __init__(self, barra):
        self.k = max(0.8, BAR_FONT / 12)
        W = self.LARG
        pill = (barra.winfo_width() - GAP - W, (barra.HEIGHT - PILL_H) // 2)
        super().__init__(barra, pill, W, 100, abrir=False)
        self.W, self._h, self._ancora = W, 100, (0, 0)
        fam = barra.font.actual("family")
        self.f = {
            "peq": tkfont.Font(family=fam, size=max(8, BAR_FONT - 2)),
            "peq_b": tkfont.Font(family=fam, size=max(8, BAR_FONT - 2), weight="bold"),
            "norm": tkfont.Font(family=fam, size=BAR_FONT),
            "neg": tkfont.Font(family=fam, size=BAR_FONT, weight="bold"),
            "data": tkfont.Font(family=fam, size=BAR_FONT + 1),
            "hora": tkfont.Font(family=fam, size=round(BAR_FONT * 2.8), weight="bold"),
        }
        hoje = date.today()
        self.ano, self.mes = hoje.year, hoje.month
        self.toast = ler_estado_toast()
        self.novas = {h.get("id") for h in self.toast.get("history", []) if not h.get("lida")}
        self.volume = barra.dados.get("vol") or 0
        self.mudo = bool(barra.dados.get("muted"))
        self.tema_nome = tema_gravado()
        self.hits, self.hover, self.pend = [], None, {}
        self.removendo = {}      # id -> prazo: some do painel só depois de o comando ter sido gravado
        self._sig, self._arrastando, self._t_volume, self._t_local = None, False, 0.0, 0.0
        self._slider = None
        self._job = None
        self._t_abertura = time.monotonic()
        self._som_fechado = False
        self._tick_n = 0
        self.anim = janim.Animador(self)
        self._frac, self._y, self._fechando = 1.0, 0, False
        self._blocos, self._marca, self._desl = [], 0, {}    # cascata: blocos do desenho e deslocamento
        self._vistos = {(h.get("id"), h.get("n")) for h in self.toast.get("history", [])}
        self._brilho = set()
        self._vigia = self._job_vigia = self._involucro = self._dx = None
        self.gato = None
        if jcat and os.environ.get("JGATO", "1").strip() != "0":
            self.gato = jcat.Gato(skin=os.environ.get("JGATO_SKIN", "gatinha").strip().lower())
            self.gato.estado, self.gato.dir = "dorme", 1
        self.cv = tk.Canvas(self, bg=BAR_BG, highlightthickness=0, bd=0, width=W, height=100)
        self.cv.bind("<Motion>", self._ao_mover)
        self.cv.bind("<Leave>", lambda e: self._definir_hover(None))
        self.cv.bind("<Button-1>", self._ao_clicar)
        self.cv.bind("<B1-Motion>", self._ao_arrastar)
        self.cv.bind("<ButtonRelease-1>", self._ao_soltar)
        self.bind("<FocusOut>", self._perdeu_foco)
        h = self._redesenhar(force=True)
        for i, nome in enumerate(self._blocos):     # cachoeira junto com a gaveta, sem pausa entre as duas
            self.anim.ir(nome, 210, lambda t, n=nome: self._mover_bloco(n, self.S(72) * (1 - t)),
                         atraso=30 + i * 38)
        self.abrir(W, h)
        self.after(600, RADIOS.atualizar_async)     # nmcli/bluetoothctl só depois do movimento
        self.after(700, self._marcar_lidas)
        self._job = self.after(500, self._tick)

    # ── medidas ──
    def S(self, n):
        return round(n * self.k)

    def _elidir(self, texto, fonte, largura):
        if largura <= 0:
            return ""
        if fonte.measure(texto) <= largura:
            return texto
        while texto and fonte.measure(texto + "…") > largura:
            texto = texto[:-1]
        return texto.rstrip() + "…" if texto else ""

    # ── gaveta: a janela nasce no lugar final e NÃO muda de tamanho nem de posição (mover ou
    #    redimensionar faz o compositor refazer tudo a cada quadro). Só o conteúdo anda, e o recorte
    #    SHAPE revela da direita para a esquerda, sem nunca passar para o outro monitor.
    def _mostrar(self, w, h):
        self.update_idletasks()
        px = self.barra.winfo_rootx() + self.pill[0]
        py = self.barra.winfo_rooty() + self.pill[1] - self.S(6)
        x, y = limitar_popup(px, py - h, w, h, self.winfo_screenwidth(), self.winfo_screenheight(), py)
        self._ancora, self._h, self._y = (x, py), h, y
        self.cv.place(x=w, y=0, width=w, height=h)
        self.geometry(f"{w}x{h}+{x}+{y}")
        try:
            self.attributes("-alpha", 0.98)       # uma vez só, nunca por quadro
        except tk.TclError:
            pass
        self._achar_involucro()
        self._gaveta(0.0)                          # recortada a zero ANTES de aparecer
        self.deiconify()
        self.lift()
        self.update_idletasks()
        em_thread(_tocar, "painel-abrir")          # abrir processo não pode travar o primeiro quadro
        self.anim.ir("gaveta", 190, self._gaveta)

    def _achar_involucro(self):
        """A janela que o Tk cria em volta, filha da raiz: é nela que o recorte vale."""
        try:
            self.winfo_pointerxy()                 # ida e volta: a janela já existe no servidor
            d = self._tela_recorte()
            w = d.create_resource_object("window", self.winfo_id())
            while True:
                pai = w.query_tree().parent
                if not pai or pai.id == d.screen().root.id:
                    break
                w = pai
            self._involucro = w
        except Exception as exc:                   # sem python-xlib/SHAPE: desliza sem recorte
            print(f"JBar: painel sem recorte ({exc!r})", file=sys.stderr)

    _d_recorte = None

    @classmethod
    def _tela_recorte(cls):
        if cls._d_recorte is None:
            from Xlib import display
            d = display.Display()
            if not d.has_extension("SHAPE"):
                raise RuntimeError("servidor X sem SHAPE")
            d.set_error_handler(lambda *a: None)
            cls._d_recorte = d
        return cls._d_recorte

    def _recortar(self):
        if self._involucro is None:
            return
        from Xlib import X
        from Xlib.ext import shape
        self._involucro.shape_rectangles(shape.SO.Set, shape.SK.Bounding, X.Unsorted, 0, 0,
                                         faixas_gaveta(self._dx, self.W, self._h, self.S(9)))
        self._d_recorte.flush()

    def _gaveta(self, f):
        """f = fração visível (0..1)."""
        self._frac = f
        dx = round(self.W * (1 - f))
        if dx == self._dx:
            return
        self._dx = dx
        try:
            self._recortar()
            self.cv.place_configure(x=dx)
            self._pintar()
        except tk.TclError:
            pass

    def _pintar(self):
        """Pinta já o que o recorte acabou de revelar. Sem isto a caixa escura aparece um quadro
        antes do conteúdo, porque o Expose só seria atendido depois."""
        if self._involucro is not None:
            self._d_recorte.sync()
        self.update_idletasks()
        self.winfo_pointerxy()             # ida e volta: os Expose já chegaram
        for _ in range(50):
            if not self.tk.dooneevent(_tkinter.WINDOW_EVENTS | _tkinter.DONT_WAIT):
                break
        self.update_idletasks()

    def _reposicionar(self, h):
        if h == self._h:
            return
        x, py = self._ancora
        _x, y = limitar_popup(x, py - h, self.W, h, self.winfo_screenwidth(), self.winfo_screenheight(), py)
        self._h, self._y = h, y
        self.cv.place_configure(height=h)
        self.geometry(f"{self.W}x{h}+{x}+{y}")
        self.update_idletasks()
        self._recortar()

    # ── clicar fora fecha ──
    def _vigiar(self):
        self._job_vigia = None
        try:
            for onde in self._vigia.eventos():
                if onde is None or not self._dentro(*onde):
                    self.fechar()
                    return
            self._job_vigia = self.after(30, self._vigiar)
        except tk.TclError:
            pass
        except Exception as exc:
            print(f"JBar: painel: {exc!r}", file=sys.stderr)

    def _dentro(self, px, py):
        """Clique no próprio painel, ou no sino/relógio (a JBar alterna sozinha)."""
        x, y = self._ancora[0], self._y
        if x <= px < x + self.W and y <= py < y + self._h:
            return True
        b = self.barra
        bx, by = b.winfo_rootx(), b.winfo_rooty()
        if bx <= px < bx + b.winfo_width() and by <= py < by + b.winfo_height():
            h = b._hit_em(px - bx)
            return bool(h and h[0] in ("notif", "clock"))
        return False

    def _parar_vigia(self):
        if self._job_vigia is not None:
            try:
                self.after_cancel(self._job_vigia)
            except tk.TclError:
                pass
            self._job_vigia = None
        if self._vigia is not None:
            self._vigia.fechar()
            self._vigia = None

    def _pegar_grab(self):
        # Sem grab: ele engoliria o clique no sino (que fecha o painel) e poderia travar o ponteiro.
        # Clique fora e Esc: o VigiaFora vê sem pegar o foco. Só sem XInput2 caímos no jeito antigo.
        try:
            self._vigia = VigiaFora()
            self._job_vigia = self.after(30, self._vigiar)
        except Exception as exc:
            print(f"JBar: painel sem vigia de cliques ({exc!r})", file=sys.stderr)
            try:
                self.focus_force()
            except tk.TclError:
                pass

    def _perdeu_foco(self, _e):
        if self._vigia is not None:       # quem decide é o clique de verdade, não o foco
            return
        if time.monotonic() - self._t_abertura < 0.6:
            return
        self.after(150, self._checar_foco)

    def _checar_foco(self):
        try:
            if self.focus_displayof() is None:
                self.fechar()
        except tk.TclError:
            pass

    def _clique_global(self, e):
        try:
            w = e.widget
            if w is self or str(w).startswith(str(self)):
                return
            if w is self.barra:
                h = self.barra._hit_em(e.x)
                if h and h[0] in ("notif", "clock"):      # a JBar alterna (fecha) sozinha
                    return
            self.fechar()
        except (tk.TclError, AttributeError):
            self.fechar()

    def fechar(self, rapido=False):
        if self._fechando:
            return
        self._fechando = True
        if not self._som_fechado:
            self._som_fechado = True
            em_thread(_tocar, "painel-fechar")
        self._parar_vigia()
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        if getattr(self.barra, "painel", None) is self:
            self.barra.painel = None
        try:           # solta os atalhos globais já: um painel novo pode abrir durante a saída
            for ev in ("<Button-1>", "<Button-2>", "<Button-3>", "<Escape>"):
                self.unbind_all(ev)
            visivel = bool(self.winfo_viewable())
        except tk.TclError:
            visivel = False
        self.anim.parar()
        if rapido or not visivel:
            self._destruir()
            return
        de = self._frac          # volta pelo mesmo caminho
        self.anim.ir("gaveta", 160, lambda t: self._gaveta(de * (1 - t)), fim=self._destruir)

    def _destruir(self):
        self._parar_vigia()
        self.anim.parar()
        try:
            self.destroy()
        except tk.TclError:
            pass

    # ── cascata e notificação que chega ──
    def _bloco(self, nome):
        """Marca tudo o que foi desenhado desde o último bloco com a tag `nome`."""
        itens = self.cv.find_all()
        for item in itens[self._marca:]:
            self.cv.addtag_withtag(nome, item)
        self._marca = len(itens)
        self._blocos.append(nome)

    def _mover_bloco(self, nome, dx):
        self.cv.move(nome, dx - self._desl.get(nome, 0), 0)
        self._desl[nome] = dx

    def _chegadas(self):
        """Cartão novo desliza da direita e a moldura pisca. Nada aqui mexe no foco."""
        for h in self.toast.get("history") or []:
            chave, id_ = (h.get("id"), h.get("n")), h.get("id")
            if chave in self._vistos:
                continue
            self._vistos.add(chave)
            self.novas.add(id_)
            self._brilho.add(id_)
            self._sig = None
            self._redesenhar()      # sem force: o painel cresce para CIMA, sem passar da barra
            nome = f"n{id_}"
            if nome not in self._blocos:       # não coube no painel
                self._brilho.discard(id_)
                continue
            self.anim.ir(nome, 260, lambda t, n=nome: self._mover_bloco(n, self.W * (1 - t)))
            self.anim.ir(("brilho", id_), 1600, lambda t, i=id_, a=h.get("urgencia", 1): self.cv.itemconfigure(
                f"q{i}", outline=(RED if a >= 2 else FOCUS) if int(t * 7) % 2 == 0 else PILL_HOVER),
                fim=lambda i=id_: (self._brilho.discard(i), self.cv.delete(f"q{i}")))

    # ── dados vivos ──
    def _tick(self):
        try:
            self._tick_n += 1
            self.toast = ler_estado_toast()
            if not self._arrastando and time.monotonic() - self._t_local > 2.0:
                self.volume = self.barra.dados.get("vol") or self.volume
                self.mudo = bool(self.barra.dados.get("muted"))
            if self.gato and not self.toast.get("history") and self._tick_n % 2 == 0:
                self.gato.quadro_i ^= 1
            if self._tick_n % 20 == 0:
                RADIOS.atualizar_async()
            self._chegadas()
            self._redesenhar()
        except tk.TclError:
            return
        except Exception as exc:       # o painel nunca derruba a barra
            print(f"JBar: erro no painel: {exc!r}", file=sys.stderr)
        self._job = self.after(500, self._tick)

    def _marcar_lidas(self):
        if self.toast.get("unread"):
            enviar_comando_toast("lidas")

    # ── botões rápidos ──
    def _botoes(self):
        """Lista de (id, rótulo, detalhe, ligado, clicável, ícone). O que a máquina não tem, não aparece;
        o que ela não deixa controlar mostra só o estado."""
        wifi, bt = RADIOS.snapshot()
        agora = time.monotonic()
        lista = []

        def pendente(id_, ligado):
            p = self.pend.get(id_)
            if p and agora < p[0] and p[1] == ligado:
                return True
            self.pend.pop(id_, None)
            return False

        for id_, rotulo, info, icone in (("wifi", "Wi-Fi", wifi, "wifi"), ("bt", "Bluetooth", bt, "bt")):
            if info is None:
                lista.append((id_, rotulo, "…", None, False, icone))
            elif info["presente"]:
                clic = info["controle"] is not None
                det = "…" if pendente(id_, info["ligado"]) else (info["detalhe"] or ("só estado" if not clic else ""))
                lista.append((id_, rotulo, det, info["ligado"], clic, icone))
        vivo = bool(self.toast)
        dnd = bool(self.toast.get("dnd")) if vivo else None
        det = "sem JToast" if not vivo else ("…" if pendente("dnd", dnd) else "")
        lista.append(("dnd", "Silêncio", det, dnd, vivo, "lua"))
        kbd = self.barra.dados.get("kbd")
        if kbd:
            lista.append(("kbd", "Teclado", kbd.upper(), None, True, "teclado"))
        if achar_script("tools/JScreens.py", "JScreens.py"):
            lista.append(("telas", "Telas", "", None, True, "telas"))
        if jtheme is not None:
            lista.append(("tema", "Tema", (self.tema_nome or "").replace("_", " "), None, True, "tema"))
        if achar_script("tools/JGrab.py", "JGrab.py"):
            lista.append(("foto", "Foto", "", None, True, "foto"))
        if achar_script("jcore/jbye.py"):
            lista.append(("energia", "Energia", "", None, True, "energia"))
        return lista

    # ── desenho ──
    def _ret(self, x1, y1, x2, y2, cor, r=None, tag=None):
        r = min(r if r is not None else self.S(14), (y2 - y1) / 2, (x2 - x1) / 2)
        pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r,
               x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
               x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
        return self.cv.create_polygon(pts, smooth=True, fill=cor, outline="", tags=tag or ())

    def _hit(self, x1, y1, x2, y2, acao, dado=None):
        self.hits.append((x1, y1, x2, y2, acao, dado))

    def _fundo_hover(self, acao, dado, base):
        return PILL_HOVER if self.hover == (acao, dado) and base == PILL_BG else base

    def _desenhar(self):
        cv, S, W, f = self.cv, self.S, self.W, self.f
        cv.delete("all")
        self.hits, self._blocos, self._marca = [], [], 0
        pad = GAP
        x1, x2 = pad, W - pad
        y = pad
        agora, hoje = datetime.now(), date.today()

        # relógio e data
        h = S(88)
        self._ret(x1, y, x2, y + h, PILL_BG)
        cv.create_text(x1 + S(18), y + S(8), text=agora.strftime("%H:%M"), font=f["hora"], fill=FG, anchor="nw")
        cv.create_text(x1 + S(20), y + h - S(14), text=data_extenso(hoje), font=f["data"], fill=DIM, anchor="sw")
        for i, cor in enumerate((BLUE, CYAN, GREEN, YELLOW, RED, FOCUS)):     # tirinha do tema
            cv.create_rectangle(x2 - S(76) + i * S(10), y + S(12), x2 - S(68) + i * S(10), y + S(20), fill=cor, outline="")
        self._bloco("relogio")
        y += h + pad

        # RAM e CPU (saíram da barra)
        h = S(54)
        mw = (x2 - x1 - pad) / 2
        for i, (nome, chave) in enumerate((("RAM", "ram"), ("CPU", "cpu"))):
            self._medidor(nome, self.barra.dados.get(chave), x1 + i * (mw + pad), y, x1 + i * (mw + pad) + mw, y + h)
        self._bloco("medidores")
        y += h + pad

        # calendário
        cab, sem, lin = S(36), S(22), S(27)
        h = cab + sem + 6 * lin + S(10)
        self._ret(x1, y, x2, y + h, PILL_BG)
        cv.create_text((x1 + x2) / 2, y + cab / 2, text=f"{MESES[self.mes - 1].capitalize()} {self.ano}",
                       font=f["neg"], fill=FG)
        self._hit((x1 + x2) / 2 - S(70), y, (x1 + x2) / 2 + S(70), y + cab, "mes_hoje")
        for sinal, texto, cx in ((-1, "‹", x1 + S(26)), (1, "›", x2 - S(26))):
            cor = FG if self.hover == ("mes", sinal) else DIM
            cv.create_text(cx, y + cab / 2, text=texto, font=f["data"], fill=cor)
            self._hit(cx - S(18), y, cx + S(18), y + cab, "mes", sinal)
        lc = (x2 - x1 - S(16)) / 7
        for c, nome in enumerate(DIAS):
            cv.create_text(x1 + S(8) + (c + 0.5) * lc, y + cab + sem / 2, text=nome, font=f["peq"], fill=DIM)
        for r, semana in enumerate(grade_mes(self.ano, self.mes, hoje)):
            for c, (dia, atual, eh_hoje) in enumerate(semana):
                cx, cy = x1 + S(8) + (c + 0.5) * lc, y + cab + sem + (r + 0.5) * lin
                if eh_hoje:
                    self._ret(cx - S(15), cy - S(11), cx + S(15), cy + S(11), FOCUS, r=S(11))
                cv.create_text(cx, cy, text=str(dia), font=f["norm"],
                               fill=ON_ACCENT if eh_hoje else (FG if atual else DIM))
        self._bloco("calendario")
        y += h + pad

        # notificações
        agora_m = time.monotonic()
        ids_vivos = {i.get("id") for i in (self.toast.get("history") or [])}
        self.removendo = {i: t for i, t in self.removendo.items() if i in ids_vivos and t > agora_m}
        hist = [i for i in (self.toast.get("history") or []) if i.get("id") not in self.removendo]
        espaco = self.winfo_screenheight() - self.barra.HEIGHT - S(40) - y - S(190) - S(36) - 2 * pad
        ih = S(64)
        n_cart = max(1, min(MAX_CARTOES, len(hist), espaco // (ih + S(6)))) if hist else 0
        cab = S(36)
        h = cab + (n_cart * (ih + S(6)) + S(4) if n_cart else S(104))
        self._ret(x1, y, x2, y + h, PILL_BG)
        titulo = "Notificações" + (f"  {len(hist)}" if hist else "")
        cv.create_text(x1 + S(16), y + cab / 2, text=titulo, font=f["neg"], fill=FG, anchor="w")
        if hist:
            larg = f["peq_b"].measure("limpar") + S(24)
            bx2, by1, by2 = x2 - S(10), y + S(7), y + cab - S(7)
            cor = self._fundo_hover("limpar", None, LINE)
            self._ret(bx2 - larg, by1, bx2, by2, PILL_HOVER if self.hover == ("limpar", None) else LINE, r=S(11))
            cv.create_text(bx2 - larg / 2, (by1 + by2) / 2, text="limpar", font=f["peq_b"], fill=FG)
            self._hit(bx2 - larg, by1, bx2, by2, "limpar")
        self._bloco("notificacoes")
        if n_cart:
            cy = y + cab
            for item in hist[:n_cart]:
                self._cartao(item, x1 + S(8), cy, x2 - S(8), cy + ih)
                self._bloco(f"n{item.get('id')}")
                cy += ih + S(6)
        else:
            self._vazio((x1 + x2) / 2, y + cab, y + h)
            self._bloco("vazio")
        y += h + pad

        # botões rápidos (3 colunas) + volume
        botoes = self._botoes()
        colunas, g, bh = 3, S(6), S(46)
        bw = (x2 - x1 - g * (colunas - 1)) / colunas
        for i, b in enumerate(botoes):
            col, lin_ = i % colunas, i // colunas
            self._botao(b, x1 + col * (bw + g), y + lin_ * (bh + g), x1 + col * (bw + g) + bw, y + lin_ * (bh + g) + bh)
        linhas = (len(botoes) + colunas - 1) // colunas
        livres = (-len(botoes)) % colunas
        if livres >= 2:
            col, lin_, span = colunas - livres, linhas - 1, livres
        else:
            col, lin_, span = 0, linhas, colunas
        sx1 = x1 + col * (bw + g)
        sx2 = sx1 + span * bw + (span - 1) * g
        self._volume(sx1, y + lin_ * (bh + g), sx2, y + lin_ * (bh + g) + bh)
        self._bloco("botoes")
        for nome, dx in self._desl.items():        # redesenho no meio da cascata não perde o passo
            cv.move(nome, dx, 0)
        y += (lin_ + 1) * (bh + g) - g + pad
        return int(y)

    def _medidor(self, nome, v, x1, y1, x2, y2):
        cv, S, f = self.cv, self.S, self.f
        self._ret(x1, y1, x2, y2, PILL_BG)
        cv.create_text(x1 + S(16), y1 + S(17), text=nome, font=f["peq_b"], fill=DIM, anchor="w")
        cv.create_text(x2 - S(16), y1 + S(17), text="--" if v is None else f"{v:.0f}%", font=f["neg"],
                       fill=cor_nivel(v), anchor="e")
        bx1, bx2, by = x1 + S(16), x2 - S(16), y2 - S(14)
        cv.create_line(bx1, by, bx2, by, fill=LINE, width=S(6), capstyle="round")
        if v:
            fim = bx1 + (bx2 - bx1) * max(0.02, min(100, v) / 100)
            cv.create_line(bx1, by, fim, by, fill=cor_nivel(v), width=S(6), capstyle="round")

    def _cartao(self, item, x1, y1, x2, y2):
        cv, S, f = self.cv, self.S, self.f
        urg = item.get("urgencia", 1)
        acento = RED if urg >= 2 else (DIM if urg == 0 else BLUE)
        self._ret(x1, y1, x2, y2, PILL_HOVER, r=S(12))
        if item.get("id") in self._brilho:
            cv.create_rectangle(x1 + 1, y1 + 1, x2 - 1, y2 - 1, outline=RED if urg >= 2 else FOCUS,
                                width=S(2), tags=f"q{item.get('id')}")
        self._ret(x1 + S(7), y1 + S(10), x1 + S(11), y2 - S(10), acento, r=S(2))
        tx = x1 + S(22)
        largura = x2 - tx - S(12)
        nova = item.get("id") in self.novas and not item.get("lida")
        cv.create_text(tx, y1 + S(10), text=self._elidir(str(item.get("app", "")).upper() + (f"  ×{item['n']}" if (item.get("n") or 1) > 1 else ""),
                                           self.f["peq_b"], largura - S(90)),
                       font=f["peq_b"], fill=acento if urg >= 2 else DIM, anchor="w")
        cv.create_text(x2 - S(32), y1 + S(10), text=hora_curta(item.get("hora")), font=f["peq"], fill=DIM, anchor="e")
        # × para tirar só esta notificação (o comando vai ao JToast; o card só some se ele aceitar)
        xc, yc = x2 - S(16), y1 + S(10)
        sobre = self.hover == ("remover", item.get("id"))
        if sobre:
            self._ret(xc - S(9), yc - S(9), xc + S(9), yc + S(9), LINE, r=S(9))
        d = S(3)
        cor_x = RED if sobre else DIM
        cv.create_line(xc - d, yc - d, xc + d, yc + d, fill=cor_x, width=max(1, S(1.5)), capstyle="round")
        cv.create_line(xc - d, yc + d, xc + d, yc - d, fill=cor_x, width=max(1, S(1.5)), capstyle="round")
        self._hit(xc - S(10), yc - S(10), xc + S(10), yc + S(10), "remover", item.get("id"))
        if nova:
            cv.create_oval(x2 - S(86), y1 + S(7), x2 - S(80), y1 + S(13), fill=FOCUS, outline="")
        cv.create_text(tx, y1 + S(28), text=self._elidir(item.get("resumo", ""), f["neg"], largura),
                       font=f["neg"], fill=FG, anchor="w")
        corpo = " ".join(str(item.get("corpo", "")).split())
        if corpo:
            cv.create_text(tx, y1 + S(47), text=self._elidir(corpo, f["norm"], largura),
                           font=f["norm"], fill=DIM, anchor="w")

    def _vazio(self, cx, y1, y2):
        cv, S = self.cv, self.S
        meio = (y1 + y2) / 2
        if self.gato is not None:
            e = max(2, S(3))
            cores = jcat.CORES_GATINHA if self.gato.skin == "gatinha" else COR_GATO_CINZA
            x0, y0 = cx - jcat.LARG * e / 2, meio - jcat.ALT * e / 2 - S(10)
            for col, lin, ch in self.gato.pixels():
                cor = cores.get(ch)
                if cor:
                    cv.create_rectangle(x0 + col * e, y0 + lin * e, x0 + (col + 1) * e, y0 + (lin + 1) * e,
                                        fill=cor, outline="")
            meio = y0 + jcat.ALT * e + S(14)
        cv.create_text(cx, meio if self.gato is not None else meio, text="nenhuma notificação",
                       font=self.f["peq"], fill=DIM)

    def _botao(self, b, x1, y1, x2, y2):
        id_, rotulo, detalhe, ligado, clic, icone = b
        cv, S, f = self.cv, self.S, self.f
        if ligado and clic:
            fundo, fg, fg2 = FOCUS, ON_ACCENT, ON_ACCENT
        elif ligado:                                   # só estado (a máquina não deixa controlar)
            fundo, fg, fg2 = PILL_BG, CYAN, DIM
        else:
            fundo = PILL_HOVER if (clic and self.hover == ("btn", id_)) else PILL_BG
            fg, fg2 = (FG if clic else DIM), DIM
        if ligado and clic and self.hover == ("btn", id_):
            fundo = FOCUS
        self._ret(x1, y1, x2, y2, fundo, r=(y2 - y1) / 2)
        self._icone(icone, x1 + S(22), (y1 + y2) / 2, fg, fundo)
        tx, larg = x1 + S(40), x2 - x1 - S(46)
        if detalhe:
            cv.create_text(tx, (y1 + y2) / 2 - S(8), text=self._elidir(rotulo, f["peq_b"], larg), font=f["peq_b"], fill=fg, anchor="w")
            cv.create_text(tx, (y1 + y2) / 2 + S(8), text=self._elidir(detalhe, f["peq"], larg), font=f["peq"], fill=fg2, anchor="w")
        else:
            cv.create_text(tx, (y1 + y2) / 2, text=self._elidir(rotulo, f["peq_b"], larg), font=f["peq_b"], fill=fg, anchor="w")
        if clic:
            self._hit(x1, y1, x2, y2, "btn", id_)

    def _volume(self, x1, y1, x2, y2):
        cv, S, f = self.cv, self.S, self.f
        self._ret(x1, y1, x2, y2, PILL_BG, r=(y2 - y1) / 2)
        cy = (y1 + y2) / 2
        tx1, tx2 = x1 + S(20), x2 - S(58)
        self._slider = (tx1, tx2, y1, y2)
        cv.create_line(tx1, cy, tx2, cy, fill=LINE, width=S(6), capstyle="round")
        x = tx1 + (tx2 - tx1) * max(0, min(100, self.volume)) / 100
        if self.volume > 0:
            cv.create_line(tx1, cy, x, cy, fill=CYAN if not self.mudo else DIM, width=S(6), capstyle="round")
        cv.create_oval(x - S(7), cy - S(7), x + S(7), cy + S(7), fill=FOCUS, outline="")
        texto, cor = ("mudo", RED) if self.mudo else (f"{self.volume}%", FG)
        cv.create_text(x2 - S(16), cy, text=texto, font=f["peq_b"], fill=cor, anchor="e")
        self._hit(tx1 - S(8), y1, tx2 + S(8), y2, "vol")
        self._hit(tx2 + S(14), y1, x2, y2, "mudo")

    def _icone(self, nome, cx, cy, cor, fundo):
        cv, k = self.cv, self.k
        def L(*v):
            return [cx + a * k if i % 2 == 0 else cy + a * k for i, a in enumerate(v)]
        w = max(2, round(2 * k))
        if nome == "wifi":
            for r in (12, 8, 4):
                cv.create_arc(cx - r * k, cy + 6 * k - r * k, cx + r * k, cy + 6 * k + r * k, start=45, extent=90,
                              style="arc", outline=cor, width=w)
            cv.create_oval(cx - 1.5 * k, cy + 5 * k, cx + 1.5 * k, cy + 8 * k, fill=cor, outline="")
        elif nome == "bt":
            cv.create_line(*L(-4, -4, 4, 4, 0, 8, 0, -8, 4, -4, -4, 4), fill=cor, width=w, joinstyle="round")
        elif nome == "lua":
            cv.create_oval(cx - 7 * k, cy - 7 * k, cx + 7 * k, cy + 7 * k, fill=cor, outline="")
            cv.create_oval(cx - 2 * k, cy - 9 * k, cx + 10 * k, cy + 3 * k, fill=fundo, outline="")
        elif nome == "teclado":
            cv.create_rectangle(cx - 9 * k, cy - 6 * k, cx + 9 * k, cy + 6 * k, outline=cor, width=w)
            for dx in (-5, -1, 3):
                cv.create_line(*L(dx, -2, dx + 1, -2), fill=cor, width=w)
            cv.create_line(*L(-5, 2, 5, 2), fill=cor, width=w)
        elif nome == "telas":
            cv.create_rectangle(cx - 9 * k, cy - 7 * k, cx + 9 * k, cy + 4 * k, outline=cor, width=w)
            cv.create_line(*L(-4, 8, 4, 8), fill=cor, width=w)
            cv.create_line(*L(0, 4, 0, 8), fill=cor, width=w)
        elif nome == "tema":
            cv.create_oval(cx - 8 * k, cy - 8 * k, cx + 8 * k, cy + 8 * k, outline=cor, width=w)
            cv.create_arc(cx - 8 * k, cy - 8 * k, cx + 8 * k, cy + 8 * k, start=90, extent=180, style="pieslice",
                          fill=cor, outline=cor)
        elif nome == "foto":
            cv.create_rectangle(cx - 9 * k, cy - 5 * k, cx + 9 * k, cy + 7 * k, outline=cor, width=w)
            cv.create_rectangle(cx - 4 * k, cy - 8 * k, cx + 3 * k, cy - 5 * k, fill=cor, outline="")
            cv.create_oval(cx - 4 * k, cy - 2 * k, cx + 4 * k, cy + 6 * k, outline=cor, width=w)
        elif nome == "energia":
            cv.create_arc(cx - 7 * k, cy - 7 * k, cx + 7 * k, cy + 7 * k, start=120, extent=300, style="arc",
                          outline=cor, width=w)
            cv.create_line(*L(0, -9, 0, -1), fill=cor, width=w, capstyle="round")

    # ── mouse ──
    def _hit_em(self, x, y):
        for x1, y1, x2, y2, acao, dado in self.hits:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return acao, dado
        return None

    def _definir_hover(self, h):
        if h != self.hover:
            self.hover = h
            try:
                self.cv.configure(cursor="hand2" if h else "")
            except tk.TclError:
                pass
            self._redesenhar()

    def _ao_mover(self, e):
        h = self._hit_em(e.x, e.y)
        self._definir_hover(("btn", h[1]) if h and h[0] == "btn" else h if h and h[0] in ("limpar", "mes", "remover") else None)

    def _ao_clicar(self, e):
        try:
            h = self._hit_em(e.x, e.y)
            if not h:
                return
            acao, dado = h
            if acao == "mes":
                self.mes += dado
                if self.mes < 1:
                    self.mes, self.ano = 12, self.ano - 1
                elif self.mes > 12:
                    self.mes, self.ano = 1, self.ano + 1
            elif acao == "mes_hoje":
                self.ano, self.mes = date.today().year, date.today().month
            elif acao == "limpar":
                if enviar_comando_toast("limpar"):
                    self.novas = set()
            elif acao == "remover":
                if dado is not None and enviar_comando_toast("remover", dado):
                    self.removendo[dado] = time.monotonic() + 3.0   # volta sozinho se o JToast não confirmar
                    self.hover = None
            elif acao == "vol":
                self._arrastando = True
                self._volume_para(e.x)
            elif acao == "mudo":
                self.mudo = not self.mudo
                self._t_local = time.monotonic()
                em_thread(alternar_mudo)
            elif acao == "btn":
                self._acionar(dado)
            self._redesenhar(force=True)
        except Exception as exc:       # um clique ruim nunca deixa o painel travado
            print(f"JBar: erro no clique do painel: {exc!r}", file=sys.stderr)

    def _ao_arrastar(self, e):
        if self._arrastando:
            self._volume_para(e.x)
            self._redesenhar()

    def _ao_soltar(self, _e):
        if self._arrastando:
            self._arrastando = False
            em_thread(definir_volume, self.volume)

    def _volume_para(self, x):
        if not self._slider:
            return
        x1, x2 = self._slider[0], self._slider[1]
        novo = mouse_para_percentual(x - x1, x2 - x1)
        self.mudo = False if novo else self.mudo
        self._t_local = time.monotonic()
        if novo != self.volume:
            self.volume = novo
            if time.monotonic() - self._t_volume > 0.08:      # sem inundar o pactl durante o arrasto
                self._t_volume = time.monotonic()
                em_thread(definir_volume, novo)

    def _acionar(self, id_):
        agora = time.monotonic()
        if id_ in ("wifi", "bt"):
            info = RADIOS.snapshot()[0 if id_ == "wifi" else 1]
            if RADIOS.alternar_async(id_):
                self.pend[id_] = (agora + 6.0, info["ligado"])
        elif id_ == "dnd":
            if self.toast and enviar_comando_toast("dnd", not bool(self.toast.get("dnd"))):
                self.pend["dnd"] = (agora + 3.0, bool(self.toast.get("dnd")))
        elif id_ == "kbd":
            self.barra.trocar_kbd()
        elif id_ == "tema":
            novo = trocar_para_proximo_tema()
            if novo:
                self.tema_nome = novo
        else:
            alvo = {"telas": ("tools/JScreens.py", "JScreens.py"), "foto": ("tools/JGrab.py", "JGrab.py"),
                    "energia": ("jcore/jbye.py",)}.get(id_)
            if alvo and abrir_destacado(achar_script(*alvo)):
                self.after(50, lambda: self.fechar(rapido=True))       # a foto não pode sair com o painel na imagem

    # ── redesenho só quando algo mudou ──
    def _redesenhar(self, force=False):
        sig = (datetime.now().strftime("%H:%M"), self.ano, self.mes, date.today(), repr(self.toast),
               repr(RADIOS.snapshot()), self.tema_nome,
               round(self.barra.dados.get("ram") or 0), round(self.barra.dados.get("cpu") or 0),
               self.barra.dados.get("kbd"), self.volume, self.mudo, self.hover,
               tuple(sorted(self.pend)), tuple(sorted(i for i in self.removendo if i is not None)), self.gato.quadro_i if self.gato else 0, tuple(sorted(
                   i for i in self.novas if i is not None)))
        if not force and sig == self._sig:
            return self._h
        self._sig = sig
        h = self._desenhar()
        if h != self._h:
            self.cv.configure(height=h)
            if force:
                self._h = h
            else:
                self._reposicionar(h)
        return h
