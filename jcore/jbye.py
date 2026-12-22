#!/usr/bin/env python3
"""jbye - a despedida do JDev: a tela escurece em blocos (sem depender do picom) e aparece um menu calmo.

    python3 jcore/jbye.py            menu: SAIR (volta ao tty) · REINICIAR · DESLIGAR · CANCELAR
    python3 jcore/jbye.py --teste    mesma tela, mas nada é executado de verdade (só imprime o que faria)
Teclas: ← → ou Tab escolhem · Enter confirma · Esc ou C cancela · S, R, D atalhos.
O fade usa a extensão SHAPE do X11: a janela "cresce" em blocos de pixels, então não existe tela branca,
não depende de compositor e a cortina fica opaca até a sessão acabar (nada de flash do wallpaper).

Comandos: reiniciar/desligar tentam `loginctl reboot|poweroff`, depois `sudo -n reboot|poweroff`.
Para usar outro: JBYE_REBOOT_CMD="..." e JBYE_POWEROFF_CMD="...". SAIR manda SIGTERM ao JWM (pid do jwm-state.json).
"""
from __future__ import annotations

import json
import os
import random
import re
import select
import shlex
import signal
import subprocess
import sys
import time

ESTADO_JWM = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "jwm-state.json")
LOCK = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "jdev", "jbye.lock")
BLOCO = 40                       # lado dos blocos da dissolução, em px
DISSOLVER_S = 0.9
OPCOES = ["SAIR", "REINICIAR", "DESLIGAR", "CANCELAR"]
ATALHOS = {"s": 0, "r": 1, "d": 2, "c": 3}
# Cores-base (Tokyo Night) para quando nao ha jtheme.py ao lado. As cores da
# interface (bg/caixa/sel/texto/fraco/estrela/zz) sao substituidas pelas do
# tema atual em cores_do_tema(); as do desenho (bichinhos, lua, galho) ficam.
CORES = {"bg": "#0f1220", "caixa": "#1b2036", "sel": "#b04a67", "sel_texto": "#fbe9ef",
         "texto": "#d8e0ff", "fraco": "#6c7399",
         "estrela": "#cdd6f4", "lua": "#f6e8a8", "K": "#2b2b33", "W": "#fbf7ee", "Y": "#ffd23f",
         "O": "#ff8c2a", "R": "#e0443a", "B": "#4aa8d8", "P": "#15151a", "F": "#f08a24",
         "M": "#8a6a4a", "N": "#c9a77a", "Q": "#d9d2c0", "G": "#6fbf5a", "H": "#3f7d3a", "S": "#6e6e80",
         "T": "#9a9aae", "p": "#f2a0b5", "madeira": "#a8723b", "madeira2": "#7d5128",
         "folha": "#3f9a4a", "zz": "#7fa9c9",
         # paleta da gatinha da JBar (jcatsprite.CORES_GATINHA), em minusculas
         # para nao colidir com as letras da coruja e do sapo
         "g": "#55555c", "k": "#c8894a", "m": "#8a5a36", "c": "#dcc6a2", "w": "#f4f0e6",
         "f": "#2e2e34", "y": "#f0b020", "n": "#b06a6a", "d": "#2a2a2f"}


def cores_do_tema(tema=None) -> dict:
    """CORES com a interface pintada pelo jtheme atual (Mod+Shift+Q acompanha o tema).

    Sem jtheme importavel, ou com cor invalida nele, vale a cor-base daquela chave.
    """
    cores = dict(CORES)
    if tema is None:
        try:
            import jcore.jtheme as tema
        except Exception:
            return cores
    mapa = {"bg": "DESK_BG", "caixa": "PILL_BG", "sel": "FOCUS", "sel_texto": "ON_ACCENT",
            "texto": "FG", "fraco": "DIM", "estrela": "FG", "zz": "CYAN"}
    for chave, atributo in mapa.items():
        valor = getattr(tema, atributo, None)
        if isinstance(valor, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", valor):
            cores[chave] = valor
    return cores

# Bichinhos dormindo no galho (16x15, letras = cores de CORES). Um é sorteado a cada despedida.
CORUJA = [
    "..MM........MM..", ".MMMM......MMMM.", ".MMMMMMMMMMMMMM.", "MMQQQQMMMMQQQQMM",
    "MQQQQQQMMQQQQQQM", "MQKKKKQMMQKKKKQM", "MQQQQQQYYQQQQQQM", "MMQQQQMYYMQQQQMM",
    "MMMMMMMMMMMMMMMM", "MNNMMNNMMNNMMNNM", "MMNNMMNNMMNNMMNM", ".MNNMNNMMNNMNNM.",
    "..MMMMMMMMMMMM..", "..MMMMMMMMMMMM..", "...FFF....FFF...",
]
SAPO = [
    "................", "..GGG......GGG..", ".GGGGG....GGGGG.", ".GKKKG....GKKKG.",
    "GGGGGGGGGGGGGGGG", "GGGGGGGGGGGGGGGG", "GGHHGGGGGGGGHHGG", "GGGGGGGGGGGGGGGG",
    ".GGGGWWWWWWGGGG.", ".GGGGWWWWWWGGGG.", "..GGGGWWWWGGGG..", "..GGGGGGGGGGGG..",
    ".HGGHGGGGGGHGGH.", "GGGGG......GGGGG", "GGG..........GGG",
]
# Gato paozinho dormindo de frente: orelhas com rosa dentro, olhos fechados em
# arco, focinho e bochechas rosas, patinhas claras na frente.
GATO = [
    "...S........S...", "..SSS......SSS..", ".SSSS......SSSS.", ".SpSS......SSpS.",
    ".SSSSSSSSSSSSSS.", "..SSSSSSSSSSSS..", ".SSKSKSSSSKSKSS.", ".SSSKSSSSSSKSSS.",
    "..pSSSSppSSSSp..", "...SSSKSSKSSS...", "..SSSSSSSSSSSS..", ".SSSSSSSSSSSSSS.",
    "SSSSSTTSSTTSSSSS", "SSSSSTTTTTTSSSSS", ".SSSSSSSSSSSSSS.",
]
def _gatinha():
    """A gatinha da JBar dormindo, importada do jcatsprite: e a mesma, nao uma copia.

    O sprite dela tem 16x12; ganha 3 linhas vazias no topo para alinhar com os
    outros bichinhos (16x15) e perde o Z proprio (o zZ animado daqui ja faz isso).
    As letras viram minusculas para usar a paleta dela sem colidir com coruja/sapo.
    Sem o jcatsprite ao lado, vale o gato paozinho desenhado acima.
    """
    try:
        import jcore.jcatsprite as jcatsprite
    except Exception:
        return GATO
    traducao = str.maketrans({"G": "g", "K": "k", "M": "m", "C": "c", "W": "w",
                              "F": "f", "Y": "y", "N": "n", "P": "d", "Z": "."})
    return ["." * 16] * 3 + [linha.translate(traducao) for linha in jcatsprite.GATINHA_DORME_A]


GATINHA = _gatinha()
BICHOS = {"coruja": CORUJA, "sapo": SAPO, "gatinha": GATINHA}
LUA = ["...XXXX..", "..XXX....", ".XXX.....", ".XXX.....", ".XXX.....", ".XXX.....", "..XXX....", "...XXXX.."]

FONTE = {   # 5x7
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01111"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "00100", "00100", "01110"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    ".": ["0", "0", "0", "0", "0", "0", "1"],
    " ": ["00", "00", "00", "00", "00", "00", "00"],
}


# ── lógica pura ───────────────────────────────────────────────────────────────
def blocos(largura: int, altura: int, lado: int = BLOCO, semente: int = 7):
    """Todos os blocos (x, y, w, h) que cobrem a tela, em ordem aleatória (a dissolução)."""
    lista = [(x, y, min(lado, largura - x), min(lado, altura - y))
             for y in range(0, altura, lado) for x in range(0, largura, lado)]
    random.Random(semente).shuffle(lista)
    return lista


def fatias(lista, n_quadros: int):
    """Divide a lista em n_quadros pedaços quase iguais (cada um vira um quadro da animação)."""
    n = max(1, n_quadros)
    tam = -(-len(lista) // n)
    return [lista[i:i + tam] for i in range(0, len(lista), tam)]


def largura_texto(texto: str) -> int:
    return sum(len(FONTE.get(c, FONTE[" "])[0]) + 1 for c in texto) - 1 if texto else 0


def texto_rects(texto: str, x: int, y: int, e: int):
    """Retângulos (x, y, w, h) em px de um texto em pixel art (fonte 5x7) com origem em (x, y)."""
    out = []
    for c in texto:
        g = FONTE.get(c, FONTE[" "])
        for j, linha in enumerate(g):
            i = 0
            while i < len(linha):
                if linha[i] == "1":
                    k = i
                    while k + 1 < len(linha) and linha[k + 1] == "1":
                        k += 1
                    out.append((x + i * e, y + j * e, (k - i + 1) * e, e))
                    i = k + 1
                else:
                    i += 1
        x += (len(g[0]) + 1) * e
    return out


def layout(mx: int, my: int, mw: int, mh: int, e: int):
    """Posições (px) da cena no monitor (mx, my, mw, mh): título, tucano, lua, galho e botões das opções."""
    cx = mx + mw // 2
    topo = my + max(0, (mh - 62 * e) // 2)
    titulo = ("BOA NOITE", cx - largura_texto("BOA NOITE") * e // 2, topo)
    tuc_y = topo + 14 * e
    tuc_x = cx - 8 * e
    galho = (cx - 16 * e, tuc_y + 15 * e, 32 * e, 2 * e)
    lua = (cx + 14 * e, tuc_y - 2 * e)
    botoes = []
    larguras = [largura_texto(o) * e + 8 * e for o in OPCOES]
    total = sum(larguras) + 4 * e * (len(OPCOES) - 1)
    x = cx - total // 2
    y = tuc_y + 28 * e
    for nome, w in zip(OPCOES, larguras, strict=True):
        botoes.append((nome, x, y, w, 11 * e))
        x += w + 4 * e
    return {"titulo": titulo, "tucano": (tuc_x, tuc_y), "galho": galho, "lua": lua, "botoes": botoes}


def opcao_em(botoes, px: int, py: int):
    for i, (_n, x, y, w, h) in enumerate(botoes):
        if x <= px <= x + w and y <= py <= y + h:
            return i
    return None


def mover(indice: int, delta: int) -> int:
    return (indice + delta) % len(OPCOES)


def tecla(keysym: int):
    """('mover', ±1) | ('ir', índice) | ('ok',) | ('cancelar',) | None para um keysym do X."""
    if keysym in (0xff51, 0xff52):       # Left, Up
        return ("mover", -1)
    if keysym in (0xff53, 0xff54, 0xff09):   # Right, Down, Tab
        return ("mover", 1)
    if keysym == 0xfe20:                  # Shift+Tab
        return ("mover", -1)
    if keysym in (0xff0d, 0xff8d):
        return ("ok",)
    if keysym == 0xff1b:
        return ("cancelar",)
    if 0x20 <= keysym < 0x7f:
        i = ATALHOS.get(chr(keysym).lower())
        return ("ir", i) if i is not None else None
    return None


def saudacao(hora: int) -> str:
    return "BOA NOITE" if (hora >= 18 or hora < 5) else "ATE LOGO"


def comandos(acao: str, env=None):
    """Lista de comandos (argv) a tentar, em ordem, para 'reboot' ou 'poweroff'."""
    env = os.environ if env is None else env
    personalizado = env.get("JBYE_REBOOT_CMD" if acao == "reboot" else "JBYE_POWEROFF_CMD", "").strip()
    if personalizado:
        return [shlex.split(personalizado)]
    return [["loginctl", acao], ["sudo", "-n", acao]]


def pid_do_jwm(caminho: str = ESTADO_JWM):
    try:
        with open(caminho, encoding="utf-8") as f:
            pid = int(json.load(f).get("pid"))
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError, TypeError):
        return None


def monitor_primario(w: int, h: int):
    try:
        out = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=1.0, check=False).stdout
        for linha in out.splitlines():
            m = re.search(r"(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", linha)
            if m and "*" in linha.split(":", 1)[-1][:6]:
                mw, mh, mx, my = (int(v) for v in m.groups())
                return mx, my, mw, mh
    except (OSError, subprocess.SubprocessError):
        pass
    return 0, 0, w, h


# ── X11 ───────────────────────────────────────────────────────────────────────
class Despedida:
    def __init__(self, teste: bool = False):
        from Xlib import X, display
        from Xlib.ext import shape
        self.X, self.shape, self.teste = X, shape, teste
        self.d = display.Display()
        if not self.d.has_extension("SHAPE"):
            raise RuntimeError("o servidor X não tem a extensão SHAPE")
        scr = self.d.screen()
        self.root = scr.root
        geo = self.root.get_geometry()
        self.W, self.H = geo.width, geo.height
        mx, my, mw, mh = monitor_primario(self.W, self.H)
        self.e = max(4, min(10, mh // 130))
        self.lay = layout(mx, my, mw, mh, self.e)
        cmap = scr.default_colormap
        self.px = {}
        for nome, hexa in cores_do_tema().items():
            r, g, b = (int(hexa[i:i + 2], 16) * 257 for i in (1, 3, 5))
            self.px[nome] = cmap.alloc_color(r, g, b).pixel
        self.win = self.root.create_window(
            0, 0, self.W, self.H, 0, scr.root_depth, X.InputOutput, X.CopyFromParent,
            background_pixel=self.px["bg"], override_redirect=1,
            event_mask=X.KeyPressMask | X.ButtonPressMask | X.ExposureMask)
        self.win.set_wm_name("jbye")
        self.gc = self.win.create_gc()
        self.indice = 0
        self.bicho_nome, self.bicho = random.choice(list(BICHOS.items()))
        self.titulo = saudacao(time.localtime().tm_hour)
        self.rodape = None           # texto que substitui os botões (ENCERRANDO...)
        rnd = random.Random(3)
        self.estrelas = [(rnd.randrange(self.W), rnd.randrange(self.H), rnd.random() * 6.3) for _ in range(40)]
        self._nivel = {}
        self.cobertura = []

    # primitivas
    def _forma(self, op, rects):
        shp = self.shape
        self.win.shape_rectangles(op, shp.SK.Bounding, self.X.Unsorted, 0, 0, rects)

    def _cor(self, nome):
        self.gc.change(foreground=self.px[nome])

    def _rects(self, cor, rects):
        if rects:
            self._cor(cor)
            self.win.poly_fill_rectangle(self.gc, rects)

    def iniciar(self):
        shp, X = self.shape, self.X
        self._forma(shp.SO.Set, [])                                    # invisível: nenhum bloco ainda
        self.win.shape_rectangles(shp.SO.Set, shp.SK.Input, X.Unsorted, 0, 0, [(0, 0, self.W, self.H)])
        self.win.configure(stack_mode=X.Above)
        self.win.map()
        self.d.flush()
        for _ in range(20):                                            # pega o teclado (tenta algumas vezes)
            if self.win.grab_keyboard(True, X.GrabModeAsync, X.GrabModeAsync, X.CurrentTime) == 0:
                break
            time.sleep(0.05)

    def dissolver(self, entrando: bool):
        shp = self.shape
        todos = blocos(self.W, self.H)
        passos = fatias(todos, int(DISSOLVER_S * 30))
        for parte in passos:
            self._forma(shp.SO.Union if entrando else shp.SO.Subtract, parte)
            self.d.flush()
            time.sleep(DISSOLVER_S / len(passos))
        if not entrando:
            self._forma(shp.SO.Set, [])
            self.d.flush()

    # desenho
    def desenhar_tudo(self):
        self.win.clear_area(0, 0, self.W, self.H)
        self._nivel = {}
        self.animar(0.0, tudo=True)
        nome, x, y = self.lay["titulo"]
        self._rects("texto", texto_rects(self.titulo, x, y, self.e))
        tx, ty = self.lay["tucano"]
        e = self.e
        for j, linha in enumerate(self.bicho):
            for i, ch in enumerate(linha):
                if ch != ".":
                    self._rects(ch if ch in self.px else "K", [(tx + i * e, ty + j * e, e, e)])
        gx, gy, gw, gh = self.lay["galho"]
        self._rects("madeira", [(gx, gy, gw, e)])
        self._rects("madeira2", [(gx, gy + e, gw, e)])
        self._rects("folha", [(gx + gw - 4 * e, gy - 2 * e, 3 * e, e), (gx + gw - 3 * e, gy - e, 3 * e, e)])
        lx, ly = self.lay["lua"]
        self._rects("lua", [(lx + i * e, ly + j * e, e, e) for j, l in enumerate(LUA) for i, ch in enumerate(l) if ch == "X"])
        self.desenhar_botoes()
        self.d.flush()

    def desenhar_botoes(self):
        e = self.e
        bx0 = self.lay["botoes"][0][1] - 2 * e
        by0 = self.lay["botoes"][0][2] - e
        bw = self.lay["botoes"][-1][1] + self.lay["botoes"][-1][3] - bx0 + 2 * e
        self.win.clear_area(bx0, by0, bw, 13 * e)
        if self.rodape:
            cx = self.lay["botoes"][0][1] + (bw - 2 * e) // 2
            self._rects("fraco", texto_rects(self.rodape, cx - largura_texto(self.rodape) * e // 2, by0 + 2 * e, e))
            return
        for i, (nome, x, y, w, h) in enumerate(self.lay["botoes"]):
            self._rects("sel" if i == self.indice else "caixa", [(x, y, w, h)])
            self._rects("sel_texto" if i == self.indice else "fraco",
                        texto_rects(nome, x + 4 * e, y + 2 * e + e // 2, e))

    def animar(self, t: float, tudo: bool = False):
        """Estrelas piscando e zZ do bichinho: só repinta o que mudou."""
        for k, (x, y, f) in enumerate(self.estrelas):
            nivel = 2 if ((t * 1.3 + f) % 6.3) < 1.0 else (1 if ((t * 0.7 + f) % 6.3) < 3.5 else 0)
            if tudo or self._nivel.get(k) != nivel:
                self._nivel[k] = nivel
                self._rects("bg", [(x, y, 3, 3)])
                if nivel:
                    self._rects("estrela" if nivel == 2 else "fraco", [(x, y, 2 if nivel == 1 else 3, 2 if nivel == 1 else 3)])
        tx, ty = self.lay["tucano"]
        e = self.e
        k = int(t / 0.8) % 3
        if tudo or self._nivel.get("z") != k:
            self._nivel["z"] = k
            # a cabeca da gatinha fica a direita do sprite; a dos outros, no meio
            zx = 10 if self.bicho_nome == "gatinha" else 4
            self.win.clear_area(tx + zx * e, ty - 7 * e, 6 * e, 6 * e)
            for dx, dy in ((0, 0), (1, 0), (1, -1), (2, -1)):
                self._rects("zz", [(tx + (zx + 1 + dx) * e, ty - (2 + k - dy) * e, e, e)])

    # laço
    def esperar_acao(self):
        X = self.X
        t0 = time.monotonic()
        while True:
            pronto, _, _ = select.select([self.d.fileno()], [], [], 0.1)
            self.animar(time.monotonic() - t0)
            self.d.flush()
            while self.d.pending_events():
                e = self.d.next_event()
                if e.type == X.Expose and e.count == 0:
                    self.desenhar_tudo()
                elif e.type == X.KeyPress:
                    a = tecla(self.d.keycode_to_keysym(e.detail, 0))
                    if a is None:
                        continue
                    if a[0] == "mover":
                        self.indice = mover(self.indice, a[1])
                        self.desenhar_botoes()
                    elif a[0] == "ir":
                        self.indice = a[1]
                        self.desenhar_botoes()
                        return OPCOES[self.indice] if a[1] != 3 else "CANCELAR"
                    elif a[0] == "ok":
                        return OPCOES[self.indice]
                    else:
                        return "CANCELAR"
                elif e.type == X.ButtonPress:
                    i = opcao_em(self.lay["botoes"], e.event_x, e.event_y)
                    if i is not None:
                        self.indice = i
                        return OPCOES[i]
            if not pronto:
                self.d.flush()

    def mensagem(self, texto: str, segundos: float):
        self.rodape = texto
        self.desenhar_botoes()
        self.d.flush()
        t0 = time.monotonic()
        while time.monotonic() - t0 < segundos:
            self.animar(time.monotonic() - t0)
            self.d.flush()
            time.sleep(0.1)

    def fechar(self):
        for f in (lambda: self.d.ungrab_keyboard(self.X.CurrentTime), self.win.destroy, self.d.flush, self.d.close):
            try:
                f()
            except Exception:    # o X pode já ter acabado
                pass


def executar(acao: str, teste: bool) -> bool:
    """Roda a ação escolhida. True se foi (ou, em teste, seria) feita."""
    if acao == "SAIR":
        pid = pid_do_jwm()
        if teste:
            print(f"[teste] enviaria SIGTERM ao JWM (pid={pid})")
            return True
        if pid is None:
            return False
        os.kill(pid, signal.SIGTERM)
        return True
    chave = "reboot" if acao == "REINICIAR" else "poweroff"
    if teste:
        print(f"[teste] tentaria: {comandos(chave)}")
        return True
    for argv in comandos(chave):
        try:
            if subprocess.run(argv, timeout=15, capture_output=True, check=False).returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def _tomar_lock() -> bool:
    try:
        os.makedirs(os.path.dirname(LOCK), exist_ok=True)
        try:
            with open(LOCK, encoding="utf-8") as f:
                os.kill(int(f.read().strip()), 0)
            return False                 # já tem uma despedida aberta
        except (OSError, ValueError):
            pass
        with open(LOCK, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    return True


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    teste = "--teste" in argv
    if not _tomar_lock():
        return 0
    desp = None
    try:
        desp = Despedida(teste)
        desp.iniciar()
        desp.dissolver(True)
        desp.desenhar_tudo()
        while True:
            escolha = desp.esperar_acao()
            if escolha == "CANCELAR":
                desp.dissolver(False)
                return 0
            desp.mensagem({"SAIR": "ENCERRANDO...", "REINICIAR": "REINICIANDO...", "DESLIGAR": "DESLIGANDO..."}[escolha], 1.4)
            if executar(escolha, teste):
                if teste:
                    desp.dissolver(False)
                    return 0
                t0 = time.monotonic()               # a cortina fica até a sessão acabar
                while time.monotonic() - t0 < 12:
                    desp.animar(time.monotonic() - t0)
                    desp.d.flush()
                    time.sleep(0.2)
            desp.mensagem("NAO FOI POSSIVEL", 2.0)
            desp.rodape = None
            desp.desenhar_botoes()
            desp.d.flush()
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(f"jbye: {exc}", file=sys.stderr)
        return 1
    finally:
        if desp:
            desp.fechar()
        try:
            os.unlink(LOCK)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
