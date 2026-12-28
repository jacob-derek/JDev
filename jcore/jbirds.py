#!/usr/bin/env python3
"""jbirds - abertura do JDev, simples de propósito (SHAPE do X11, sem Tk e sem picom):

  1. uma cortina escura cobre tudo assim que a sessão começa (o jwm-session espera o arquivo `cortina`);
  2. enquanto o JDev carrega, a cortina fica PARADA com três pontinhos: nada pesado disputando CPU;
  3. quando o JDesk avisa (~/.cache/jdev/pronto), a cortina se desfaz em blocos e um bando de
     passarinhos atravessa o desktop já montado. Uma travessia só.

    python3 jcore/jbirds.py             tela cheia (clique pula); intro toca com o bando
    python3 jcore/jbirds.py --sem-ui    o jwm-session cria o `pronto` (teto de 6 s)
    python3 jcore/jbirds.py --recarga   cortina de troca de tema, sem som de intro
    JBIRDS=0                      desliga (no jwm-session)
"""
from __future__ import annotations
import math
import os
import random
import re
import subprocess
import sys
import time
from dataclasses import dataclass

FADE_INI, FADE_FIM = 0.9, 4.4
FADE_DUR = 2.4
ESPERA_MAX = 45.0        # proteção: não deixa a cortina presa se o sinal de pronto falhar
REVELA_S = 1.8           # duração da dissolução em blocos
BLOCO = 40               # lado dos blocos, em px
VOO_FINAL_S = 8.0        # teto do 2º bando depois de revelar
PRONTO = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "jdev", "pronto")
PASTA = os.path.dirname(PRONTO)
CORTINA = os.path.join(PASTA, "cortina")
FPS_MS = 33
LIMITE_SEGURANCA = 3.0   # a janela SEMPRE morre DURACAO + isto depois, aconteça o que acontecer

# 11x5, letras = pixels acesos. Quatro batidas de asa: cima, meio, baixo, meio.
ASAS = [
    ["B.........B",
     ".BB.....BB.",
     "..BBB.BBB..",
     "....BBB....",
     "..........."],
    ["...........",
     ".BBBB.BBBB.",
     "....BBB....",
     "...........",
     "..........."],
    ["...........",
     "...........",
     "....BBB....",
     ".BB.BBB.BB.",
     "BB.......BB"],
]
SEQUENCIA = (0, 1, 2, 1)


def _normalizar(sprite):
    larg = max(len(r) for r in sprite)
    return [r.ljust(larg, ".")[:11] for r in sprite]


ASAS = [_normalizar(f) for f in ASAS]
LARG, ALT = 11, 5


def suave(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def alpha_cortina(t: float, ini: float = FADE_INI, fim: float = FADE_FIM) -> float:
    """1 (opaca) até `ini`, depois some suavemente até 0 em `fim`."""
    return 1.0 - suave((t - ini) / (fim - ini))


@dataclass
class Passaro:
    x0: float
    y0: float
    vx: float            # px/s para a direita
    vy: float            # px/s (negativo = sobe)
    amp: float           # balanço vertical, px
    freq: float          # rad/s do balanço
    fase: float
    escala: int
    atraso: float        # segundos até entrar
    asa_hz: float
    asa_fase: float
    cor: str = "fg"
    periodo: float = 0.0   # >0: reaparece pela esquerda a cada `periodo` s (enquanto espera o JDev carregar)
    jit: float = 0.0       # a cada volta a altura muda um pouco (não parece a mesma volta repetida)

    def volta(self, t: float) -> int:
        tt = t - self.atraso
        return int(tt // self.periodo) if (self.periodo and tt >= 0) else 0

    def pos(self, t: float, parar=None):
        """Posição no instante t; None se ainda não entrou ou se a volta começou depois de `parar`."""
        tt = t - self.atraso
        if tt < 0:
            return None
        k = 0
        if self.periodo:
            k = int(tt // self.periodo)
            if parar is not None and self.atraso + k * self.periodo > parar:
                return None
            tt %= self.periodo
        elif parar is not None and t > parar:
            return None
        dy = self.jit * math.sin(k * 12.9898 + self.fase * 78.233) if k else 0.0
        return (self.x0 + self.vx * tt,
                self.y0 + dy + self.vy * tt + self.amp * math.sin(self.freq * tt + self.fase))

    def quadro(self, t: float) -> int:
        return SEQUENCIA[int(t * self.asa_hz * 4 + self.asa_fase) % 4]

    def saiu(self, t: float, area, parar=None) -> bool:
        p = self.pos(t, parar)
        return p is not None and p[0] > area[0] + area[2] + LARG * self.escala


def bando(rng: random.Random, area, n: int = 7) -> list[Passaro]:
    """Bando entrando pela esquerda da `area` (x, y, largura, altura), subindo devagar para a direita.
    Os maiores são mais rápidos (perto), os pequenos mais lentos (longe)."""
    ax, ay, aw, ah = area
    base = max(2, round(min(aw, ah) / 220))
    aves = []
    for i in range(n):
        esc = max(2, base + rng.choice((-1, 0, 0, 1)))
        vx = (aw / 3.3) * (0.78 + 0.11 * esc / base) * rng.uniform(0.9, 1.1)
        aves.append(Passaro(
            x0=ax - LARG * esc - rng.uniform(10, 120), y0=ay + ah * rng.uniform(0.35, 0.8),
            vx=vx, vy=-vx * rng.uniform(0.04, 0.17), amp=rng.uniform(6, 18) * esc / base,
            freq=rng.uniform(1.6, 3.2), fase=rng.uniform(0, math.tau), escala=esc,
            atraso=rng.uniform(0.0, 1.0), asa_hz=rng.uniform(1.8, 2.8), asa_fase=rng.uniform(0, 4),
            cor="destaque" if i in (1, 4) else "fg"))
        aves[-1].jit = ah * 0.12
        aves[-1].periodo = (aw + 2 * LARG * esc + 240) / vx + rng.uniform(0.3, 1.2)
    return aves


def pixels(quadro: int):
    return [(x, y) for y, linha in enumerate(ASAS[quadro]) for x, ch in enumerate(linha) if ch != "."]


def monitor_primario(largura: int, altura: int):
    """(x, y, w, h) do monitor primário via xrandr; a tela inteira se não der para saber."""
    try:
        saida = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=1.0).stdout
        for linha in saida.splitlines():
            m = re.search(r"(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", linha)
            if m and "*" in linha.split(":", 1)[-1][:6]:
                w, h, x, y = (int(v) for v in m.groups())
                return (x, y, w, h)
    except (OSError, subprocess.SubprocessError):
        pass
    return (0, 0, largura, altura)


def monitores(largura: int, altura: int):
    """Todos os monitores (x, y, w, h) que o xrandr enxerga; a tela inteira se não der para saber."""
    achados = []
    try:
        saida = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=1.0).stdout
        for linha in saida.splitlines():
            m = re.search(r"(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", linha)
            if m:
                w, h, x, y = (int(v) for v in m.groups())
                achados.append((x, y, w, h))
    except (OSError, subprocess.SubprocessError):
        pass
    return achados or [(0, 0, largura, altura)]


def ha_compositor() -> bool:
    try:
        return subprocess.run(["pgrep", "-x", "picom"], capture_output=True, timeout=1.0).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def blocos(largura: int, altura: int, lado: int = BLOCO, semente: int = 11):
    """Blocos (x, y, w, h) que cobrem a tela, em ordem aleatória."""
    lista = [(x, y, min(lado, largura - x), min(lado, altura - y))
             for y in range(0, altura, lado) for x in range(0, largura, lado)]
    random.Random(semente).shuffle(lista)
    return lista


def retangulos_ave(ave: Passaro, t: float, area, largura: int, altura: int, parar=None):
    """Retângulos (x, y, w, h) da ave no instante t, juntando pixels vizinhos de cada linha."""
    p = ave.pos(t, parar)
    if p is None or ave.saiu(t, area, parar):
        return []
    e = ave.escala
    linhas: dict[int, list[int]] = {}
    for cx, cy in pixels(ave.quadro(t)):
        linhas.setdefault(cy, []).append(cx)
    rects = []
    for cy, xs in linhas.items():
        ini = prev = xs[0]
        for x in xs[1:] + [None]:
            if x is not None and x == prev + 1:
                prev = x
                continue
            rx, ry, rw, rh = int(p[0] + ini * e), int(p[1] + cy * e), (prev - ini + 1) * e, e
            if rx < largura and ry < altura and rx + rw > 0 and ry + rh > 0:
                rects.append((max(rx, 0), max(ry, 0), min(rw, largura - max(rx, 0)), min(rh, altura - max(ry, 0))))
            if x is not None:
                ini = prev = x
    return rects


class Cena:
    """Cortina + duas camadas de passarinhos (uma por cor, para nunca piscar a cor errada)."""

    def __init__(self):
        from Xlib import X, display
        from Xlib.ext import shape
        self.X, self.shape = X, shape
        self.d = display.Display()
        if not self.d.has_extension("SHAPE"):
            raise RuntimeError("sem extensão SHAPE")
        scr = self.d.screen()
        self.scr, self.root = scr, scr.root
        geo = self.root.get_geometry()
        self.W, self.H = geo.width, geo.height
        self.areas = monitores(self.W, self.H)
        try:
            import jcore.jtheme as jtheme
            bg, fg, destaque = jtheme.DESK_BG, jtheme.FG, jtheme.FOCUS
        except (ImportError, AttributeError):
            bg, fg, destaque = "#13141c", "#c0caf5", "#b04a67"
        self.cortina = self._janela(bg, True)
        self.camadas = {"fg": self._janela(fg, False), "destaque": self._janela(destaque, False)}
        self.restantes = None

    def _pixel(self, hexa):
        r, g, b = (int(hexa[i:i + 2], 16) * 257 for i in (1, 3, 5))
        return self.scr.default_colormap.alloc_color(r, g, b).pixel

    def _janela(self, cor, recebe_clique):
        X, shp = self.X, self.shape
        win = self.root.create_window(
            0, 0, self.W, self.H, 0, self.scr.root_depth, X.InputOutput, X.CopyFromParent,
            background_pixel=self._pixel(cor), override_redirect=1,
            event_mask=X.ButtonPressMask if recebe_clique else 0)
        win.set_wm_name("jbirds")
        if not recebe_clique:     # passarinhos nunca seguram o mouse
            win.shape_rectangles(shp.SO.Set, shp.SK.Input, X.Unsorted, 0, 0, [])
        win.shape_rectangles(shp.SO.Set, shp.SK.Bounding, X.Unsorted, 0, 0,
                             [(0, 0, self.W, self.H)] if recebe_clique else [])
        return win

    def mostrar(self):
        for w in (self.cortina, *self.camadas.values()):
            w.map()
        self.subir()

    def subir(self):
        for w in (self.cortina, *self.camadas.values()):   # cortina embaixo, aves em cima
            w.configure(stack_mode=self.X.Above)

    def pontinhos(self, t: float):
        """Três quadradinhos no centro-baixo do monitor principal; um deles acende de cada vez."""
        x, y, w, h = self.areas[0]
        e = max(4, h // 110)
        lado, passo = e * 2, e * 5
        x0, y0 = x + w // 2 - passo, y + int(h * 0.72)
        ativo = int(t * 2.5) % 3
        return {"fg": [(x0 + i * passo, y0, lado, lado) for i in range(3) if i != ativo],
                "destaque": [(x0 + ativo * passo, y0, lado, lado)]}

    def passaros(self, aves, t, extra=None) -> int:
        """Desenha as aves (e `extra`, retângulos por cor) e devolve quantas estão visíveis."""
        shp, X = self.shape, self.X
        por_cor = {"fg": [], "destaque": []}
        n = 0
        for a, area, t0 in aves:
            rs = retangulos_ave(a, t - t0, area, self.W, self.H)
            n += bool(rs)
            por_cor[a.cor].extend(rs)
        for cor, rs in (extra or {}).items():
            por_cor[cor].extend(rs)
        for cor, win in self.camadas.items():
            win.shape_rectangles(shp.SO.Set, shp.SK.Bounding, X.Unsorted, 0, 0, por_cor[cor])
        return n

    def ajustar_tela(self) -> bool:
        """A resolução mudou (o jwm-layout liga os monitores depois de a cortina subir)? Acompanha."""
        geo = self.root.get_geometry()
        areas = monitores(geo.width, geo.height)
        if (geo.width, geo.height) == (self.W, self.H) and areas == self.areas:
            return False
        self.W, self.H, self.areas = geo.width, geo.height, areas
        if self.restantes is None:      # ainda opaca: forma nova ANTES de crescer a janela (sem fresta)
            self.cortina.shape_rectangles(self.shape.SO.Set, self.shape.SK.Bounding, self.X.Unsorted, 0, 0,
                                          [(0, 0, self.W, self.H)])
        else:
            self.restantes = blocos(self.W, self.H)
        for w in (self.cortina, *self.camadas.values()):
            w.configure(width=self.W, height=self.H)
        return True

    def revelar_passo(self, n: int) -> bool:
        """Tira n blocos da cortina; True quando acabou."""
        if self.restantes is None:
            self.restantes = blocos(self.W, self.H)
        parte, self.restantes = self.restantes[:n], self.restantes[n:]
        if parte:
            self.cortina.shape_rectangles(self.shape.SO.Subtract, self.shape.SK.Bounding,
                                          self.X.Unsorted, 0, 0, parte)
        return not self.restantes

    def clicou(self) -> bool:
        achou = False
        while self.d.pending_events():
            if self.d.next_event().type == self.X.ButtonPress:
                achou = True
        return achou

    def fechar(self):
        try:
            for w in (self.cortina, *self.camadas.values()):
                w.destroy()
            self.d.flush()
            self.d.close()
        except Exception:
            pass


def passaram(aves, t: float) -> bool:
    """Todas as aves já entraram e saíram da tela?"""
    for a, area, t0 in aves:
        p = a.pos(t - t0)
        if p is None or not a.saiu(t - t0, area):
            return False
    return True


def tocar(caminho: str) -> None:
    try:
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        open(caminho, "w").close()
    except OSError:
        pass


def _tocar_intro() -> bool:
    """Vuum longo da abertura, disparado só quando o bando começa a voar.

    Import preguiçoso e à prova de falha: rodando como script (`python3
    jcore/jbirds.py`) o pacote `jcore` pode não estar no caminho, então cai
    para o módulo irmão. Sem player/assets ou com JDEV_SONS=0, o jsom já
    vira silêncio; qualquer outro erro também não pode derrubar a abertura.
    """
    try:
        try:
            from jcore import jsom
        except ImportError:
            import jsom  # type: ignore[no-redef]
        return bool(jsom.tocar("intro"))
    except Exception:
        return False


def rodar(sem_ui: bool = False, abertura: bool = True) -> None:
    cena = Cena()

    def fazer_bando(t0: float):
        rng = random.Random()
        n = 7 if len(cena.areas) == 1 else 6
        aves = []
        for ar in cena.areas:
            for a in bando(rng, ar, n):
                a.periodo = 0.0            # uma travessia só
                aves.append((a, ar, t0))
        return aves

    cena.mostrar()
    cena.d.sync()                       # só avisa depois que o servidor X já pôs a cortina na tela
    tocar(CORTINA)
    t0 = time.monotonic()
    fase = "carrega"                    # carrega (pontinhos) → revela (bando passa)
    aves, t_revela = [], 0.0
    intro_pendente = False       # vira True no 1º quadro do voo; toca uma vez só, e só na abertura
    quadros, pior, anterior, travadas = 0, 0.0, time.monotonic(), 0
    cpu0 = time.process_time()
    ultimo_lift = 0.0
    total = 0
    try:
        while True:
            t = time.monotonic() - t0
            if t > ESPERA_MAX + REVELA_S + VOO_FINAL_S + LIMITE_SEGURANCA:
                break
            if cena.clicou():
                break
            extra = None
            if fase == "carrega":
                extra = cena.pontinhos(t)
                if cena.ajustar_tela() and cena.restantes is not None:
                    cena.restantes = None
                if os.path.exists(PRONTO) or t >= (6.0 if sem_ui else ESPERA_MAX):
                    fase, t_revela = "revela", t
                    cena.restantes = blocos(cena.W, cena.H)
                    total = len(cena.restantes)
                    aves = fazer_bando(t)            # o bando passa sobre o desktop já montado
                    intro_pendente = abertura        # som junto do voo, nunca antes dele
            if fase == "revela":
                alvo = int(total * min(1.0, (t - t_revela) / REVELA_S))
                feitos = total - len(cena.restantes)
                if cena.restantes and (cena.revelar_passo(max(0, alvo - feitos)) or t - t_revela >= REVELA_S):
                    cena.revelar_passo(total)
                if not cena.restantes and (passaram(aves, t) or t - t_revela >= VOO_FINAL_S + REVELA_S):
                    break
            cena.passaros(aves, t, extra)
            if t - ultimo_lift > 0.15:       # janelas novas do JDev nascem por cima: mantém tudo no topo
                cena.subir()
                ultimo_lift = t
            cena.d.flush()
            if intro_pendente:       # 1º quadro do bando já foi para a tela: agora o vuum
                intro_pendente = False
                _tocar_intro()
            agora = time.monotonic()
            travadas += (agora - anterior) > 0.15 and fase != "carrega"
            pior, anterior, quadros = max(pior, agora - anterior), agora, quadros + 1
            # carregando: poucos quadros (deixa a CPU para o JDev); voando: 30 fps
            time.sleep(0.12 if fase == "carrega" else FPS_MS / 1000)
    finally:
        cena.fechar()
        for caminho in (CORTINA,):
            try:
                os.remove(caminho)
            except OSError:
                pass
        dur = max(0.001, time.monotonic() - t0)
        print(f"jbirds: {quadros} quadros em {dur:.1f}s, pior intervalo {pior * 1000:.0f} ms, "
              f"{travadas} travadas, cpu do jbirds {time.process_time() - cpu0:.2f}s, load {os.getloadavg()[0]:.1f}",
              file=sys.stderr)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if os.environ.get("JBIRDS", "1").strip() == "0" or "--saida" in argv:
        return 0           # a saída agora é o jbye
    try:
        rodar(sem_ui="--sem-ui" in argv, abertura="--recarga" not in argv)
    except Exception:       # enfeite: nunca atrapalha a sessão
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
