#!/usr/bin/env python3
"""JRun — lançador leve de aplicativos e comandos para o JWM (X11)."""
import colorsys
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import unicodedata
from tkinter import font as tkfont
from tkinter import messagebox

import jcore.jrcore as jrcore

try:  # cores do tema (jtheme.py); sem ele ao lado vale o Tokyo Night embutido
    import jcore.jtheme as jtheme
    _t = jtheme.T
    BG, PANEL, FG, BLUE = _t["bg"], _t["bg_hover"], _t["fg_bright"], _t["blue"]
    DIM, SELECT, MUTED = _t["dim"], _t["select"], _t["fg"]
    PAPEL = bool(getattr(jtheme, "PAPEL", False))
    TAG, LINE, RED = _t["bg_alt"], _t["line"], _t["red"]
    DARK = _t["on_bright"]
    ACENTOS = tuple(_t[k] for k in ("blue", "red", "green", "yellow", "orange", "cyan", "purple"))
except (ImportError, AttributeError, KeyError):
    BG, PANEL, FG, BLUE = "#1a1b26", "#24283b", "#c0caf5", "#7aa2f7"
    DIM, SELECT, MUTED = "#565f89", "#36415f", "#a9b1d6"
    PAPEL = False
    TAG, LINE, RED = PANEL, DIM, "#f7768e"
    DARK = "#16161e"
    ACENTOS = (BLUE, RED, "#9ece6a", "#e0af68", "#ff9e64", "#7dcfff", "#bb9af7")


def monitor_sob_ponteiro(root):
    """(x, y, largura, altura) do monitor onde esta o mouse; None se nao der para saber."""
    try:
        px, py = root.winfo_pointerxy()
        saida = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=0.6).stdout
    except (OSError, subprocess.SubprocessError, tk.TclError):
        return None
    for linha in saida.splitlines():
        m = re.search(r"(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", linha)
        if not m:
            continue
        w, h, x, y = (int(v) for v in m.groups())
        if x <= px < x + w and y <= py < y + h:
            return (x, y, w, h)
    return None


def launch_app(app):
    argv = list(app["argv"])
    if app["terminal"]:
        argv = jrcore.argv_terminal(argv)
        if argv is None:
            raise OSError("Este aplicativo precisa de um terminal, mas nenhum terminal conhecido foi encontrado.")
    cwd = app.get("cwd") if app.get("cwd") and os.path.isdir(app["cwd"]) else os.path.expanduser("~")
    subprocess.Popen(argv, cwd=cwd, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _lockfile():
    """Caminho do lockfile para impedir multiplas instancias."""
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "jrun.lock")


def _ja_rodando():
    """True se ja existe uma instancia do JRun viva (e mesmo do JRun). Foca ela se houver xdotool."""
    if not jrcore.instancia_viva(_lockfile()):
        return False
    if shutil.which("xdotool"):
        try:
            subprocess.run(["xdotool", "search", "--name", "^JRun$", "windowactivate"],
                           capture_output=True, timeout=1)
        except (OSError, subprocess.SubprocessError):
            pass
    return True


def _escrever_lock():
    try:
        with open(_lockfile(), "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass


def _apagar_lock():
    try:
        if open(_lockfile()).read().strip() == str(os.getpid()):   # só apaga a SUA trava
            os.unlink(_lockfile())
    except (OSError, ValueError):
        pass


def main():
    if _ja_rodando():
        return
    _escrever_lock()
    try:
        _main_ui()
    finally:
        _apagar_lock()


def _fonte(root):
    """Mesma fonte do resto do JDev (jtheme); sem ela, a monospace do Tk."""
    try:
        return jtheme.escolher_fonte(tkfont.families(root)) or "monospace"
    except Exception:
        return "monospace"


def _ret(cv, x1, y1, x2, y2, r, **kw):
    """Retângulo de cantos arredondados (no tema PAPEL os cantos são retos)."""
    if PAPEL:
        return cv.create_rectangle(x1, y1, x2, y2, width=0, **kw)
    p = (x1+r, y1, x2-r, y1, x2, y1, x2, y1+r, x2, y2-r, x2, y2, x2-r, y2,
         x1+r, y2, x1, y2, x1, y2-r, x1, y1+r, x1, y1)
    return cv.create_polygon(p, smooth=True, width=0, **kw)


def _cortar(texto, fonte, largura):
    if fonte.measure(texto) <= largura:
        return texto
    while texto and fonte.measure(texto + "…") > largura:
        texto = texto[:-1]
    return texto + "…"


LARG, ALT = 640, 480
TOPO, LINHA, VISIVEIS = 100, 48, 7
QUADRO = 16                                  # ms; o relógio só roda enquanto há animação
CAMPO_X, CAMPO_W = 70, LARG - 70 - 36

# ── pixel art ───────────────────────────────────────────────────────────────
# Fonte 5x7: cada número é uma linha de 5 bits (bit 4 = coluna da esquerda).
_GLIFOS = {
    "A": (14, 17, 17, 31, 17, 17, 17), "B": (30, 17, 17, 30, 17, 17, 30), "C": (14, 17, 16, 16, 16, 17, 14),
    "D": (30, 17, 17, 17, 17, 17, 30), "E": (31, 16, 16, 30, 16, 16, 31), "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15), "H": (17, 17, 17, 31, 17, 17, 17), "I": (14, 4, 4, 4, 4, 4, 14),
    "J": (7, 2, 2, 2, 2, 18, 12), "K": (17, 18, 20, 24, 20, 18, 17), "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17), "N": (17, 25, 21, 19, 17, 17, 17), "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16), "Q": (14, 17, 17, 17, 21, 18, 13), "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30), "T": (31, 4, 4, 4, 4, 4, 4), "U": (17, 17, 17, 17, 17, 17, 14),
    "V": (17, 17, 17, 17, 17, 10, 4), "W": (17, 17, 17, 21, 21, 27, 17), "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4), "Z": (31, 1, 2, 4, 8, 16, 31), "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14), "2": (14, 17, 1, 2, 4, 8, 31), "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2), "5": (31, 16, 30, 1, 1, 17, 14), "6": (6, 8, 16, 30, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8), "8": (14, 17, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 2, 12),
    "?": (14, 17, 1, 2, 4, 0, 4),
}
_LUPA = ("..###...", ".#...#..", "#.....#.", "#.....#.", "#.....#.", ".#...#..", "..####..", "......##")


def _rgb(cor):
    return tuple(int(cor[i:i + 2], 16) for i in (1, 3, 5))


def _misturar(a, b, t):
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(_rgb(a), _rgb(b)))


def _viva(cor):
    """Puxa a cor do tema para o lado do NES (mais saturada). Cinza continua cinza; papel não muda."""
    r, g, b = (v / 255 for v in _rgb(cor))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if PAPEL or s < 0.12:
        return cor
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, s * 1.3), min(1.0, v * 1.04))
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def _sobre(fundo):
    """Cor de texto do tema que mais contrasta com `fundo`."""
    def luz(c):
        r, g, b = _rgb(c)
        return 0.299 * r + 0.587 * g + 0.114 * b
    return max((DARK, FG), key=lambda c: abs(luz(c) - luz(fundo)))


def _pix(cv, x1, y1, x2, y2, p=4, **kw):
    """Caixa com cantos em degrau de um 'pixel'."""
    return cv.create_polygon(x1+p, y1, x2-p, y1, x2-p, y1+p, x2, y1+p, x2, y2-p, x2-p, y2-p, x2-p, y2,
                             x1+p, y2, x1+p, y2-p, x1, y2-p, x1, y1+p, x1+p, y1+p, **kw)


def _bitmap(root, linhas, cor, escala):
    img = tk.PhotoImage(master=root, width=len(linhas[0]) * escala, height=len(linhas) * escala)
    for j, linha in enumerate(linhas):
        for i, c in enumerate(linha):
            if c == "#":
                img.put(cor, to=(i*escala, j*escala, (i+1)*escala, (j+1)*escala))
    return img


def _bloco(root, letra, cor):
    """Bloco 34x34 com relevo e a inicial em pixel art."""
    img = tk.PhotoImage(master=root, width=34, height=34)
    claro, escuro = _misturar(cor, _sobre(cor), 0.45), _misturar(cor, BG, 0.45)
    img.put(cor, to=(2, 0, 32, 34))
    img.put(cor, to=(0, 2, 34, 32))
    if not PAPEL:
        img.put(claro, to=(2, 0, 32, 3))
        img.put(claro, to=(0, 2, 3, 32))
        img.put(escuro, to=(2, 31, 32, 34))
        img.put(escuro, to=(31, 2, 34, 32))
    tinta = _sobre(cor)
    for j, bits in enumerate(_GLIFOS[letra]):
        for i in range(5):
            if bits & (16 >> i):
                img.put(tinta, to=(10 + i*3, 7 + j*3, 13 + i*3, 10 + j*3))
    return img


def _inicial(nome):
    c = unicodedata.normalize("NFKD", nome[:1])[:1].upper()
    return c if c in _GLIFOS else "?"


class Animador:
    """Transições curtas com um único `after`; parado, não gasta nada."""

    def __init__(self, root):
        self.root, self.ativas, self.id = root, {}, None

    def ir(self, chave, ms, passo, atraso=0, fim=None):
        """passo(t), t de 0 a 1 já suavizado. Mesma chave substitui a animação anterior."""
        self.ativas[chave] = (time.monotonic() + atraso / 1000, ms / 1000, passo, fim)
        passo(0.0)
        if self.id is None:
            self.id = self.root.after(QUADRO, self._quadro)

    def _quadro(self):
        agora = time.monotonic()
        for chave, item in list(self.ativas.items()):
            if self.ativas.get(chave) is not item:
                continue
            ini, dur, passo, fim = item
            t = min(1.0, max(0.0, (agora - ini) / dur))
            passo(1 - (1 - t) ** 3)
            if t >= 1 and self.ativas.get(chave) is item:
                del self.ativas[chave]
                if fim:
                    fim()
        self.id = self.root.after(QUADRO, self._quadro) if self.ativas else None

    def parar(self):
        self.ativas.clear()
        if self.id is not None:
            self.root.after_cancel(self.id)
            self.id = None


def _main_ui():
    root = tk.Tk()
    fam = _fonte(root)
    root.title("JRun")
    root.configure(bg=BG)
    root.resizable(False, False)
    root.attributes("-topmost", True)

    root.geometry(f"{LARG}x{ALT}")
    root.update_idletasks()
    # Centraliza no monitor onde esta o mouse (com varios monitores, a tela X inteira nao serve de base).
    mx, my, mw, mh = monitor_sob_ponteiro(root) or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
    x = mx + max(0, (mw - LARG) // 2)
    y = my + max(0, (mh - ALT) // 3)
    root.geometry(f"{LARG}x{ALT}+{x}+{y}")

    # tamanhos negativos = pixels: o desenho não estoura com DPI alto
    f_nome = tkfont.Font(family=fam, size=-15)
    f_desc = tkfont.Font(family=fam, size=-12)
    f_mini = tkfont.Font(family=fam, size=-11)
    f_letra = tkfont.Font(family=fam, size=-16, weight="bold")
    f_busca = tkfont.Font(family=fam, size=-19)

    cores = tuple(_viva(c) for c in ACENTOS)
    destaque = cores[0]
    cv = tk.Canvas(root, width=LARG, height=ALT, bg=BG, highlightthickness=0)
    cv.pack(fill="both", expand=True)

    anim = Animador(root)

    # campo de busca: o Entry só recebe o teclado (fora da tela); quem desenha é o canvas
    if PAPEL:
        cv.create_rectangle(0, 0, LARG, 30, fill=TAG, width=0)
        cv.create_text(12, 15, anchor="w", text="□ JRun Del Snarf Undo | Look |", fill=FG, font=f_desc)
        cv.create_text(20 + 22, 62, text="%", fill=cores[1], font=f_letra)
        campo, meio = BG, 62
    else:
        _pix(cv, 16, 16, LARG-16, 76, 6, fill=destaque)
        _pix(cv, 20, 20, LARG-20, 72, 4, fill=PANEL)
        for i, cor in enumerate(cores):                     # faixa de cores do tema
            cv.create_rectangle(32 + i*10, 76, 42 + i*10, 80, fill=cor, width=0)
        lupa = _bitmap(root, _LUPA, destaque, 3)
        cv.create_image(44, 46, image=lupa)
        campo, meio = PANEL, 46
    texto_busca = tk.StringVar(root)
    search = tk.Entry(root, textvariable=texto_busca)
    search.place(x=-1000, y=-1000, width=10)
    marca = cv.create_rectangle(0, 0, 0, 0, fill=SELECT, width=0, state="hidden")
    dica = cv.create_text(CAMPO_X+10, meio, anchor="w", text="Buscar app, !comando ou =conta", fill=DIM, font=f_desc)
    escrito = cv.create_text(CAMPO_X, meio, anchor="w", text="", fill=FG, font=f_busca)
    nova = cv.create_text(CAMPO_X, meio, anchor="w", text="", fill=destaque, font=f_busca)
    cursor = cv.create_rectangle(CAMPO_X, meio-11, CAMPO_X+3, meio+11, fill=destaque, width=0)
    cur_x, inicio, anterior, visivel = float(CAMPO_X), 0, "", ""

    def por_cursor(x):
        nonlocal cur_x
        cur_x = x
        cv.coords(cursor, x, meio-11, x+3, meio+11)

    def desenhar_campo(*_):
        nonlocal inicio, anterior, visivel
        texto, pos = search.get(), search.index("insert")
        inicio = min(inicio, pos)
        while f_busca.measure(texto[inicio:pos]) > CAMPO_W - 4:
            inicio += 1
        fim = len(texto)
        while fim > pos and f_busca.measure(texto[inicio:fim]) > CAMPO_W:
            fim -= 1
        visivel = texto[inicio:fim]
        cv.itemconfigure(dica, state="hidden" if texto else "normal")
        if search.selection_present():
            a, b = (max(inicio, min(fim, search.index(i))) for i in ("sel.first", "sel.last"))
            cv.coords(marca, CAMPO_X + f_busca.measure(texto[inicio:a]), meio-13,
                      CAMPO_X + f_busca.measure(texto[inicio:b]), meio+13)
            cv.itemconfigure(marca, state="normal")
        else:
            cv.itemconfigure(marca, state="hidden")
        alvo = CAMPO_X + f_busca.measure(texto[inicio:pos])
        de = cur_x
        cv.itemconfigure(cursor, state="normal")
        anim.ir("cursor", 90, lambda t: por_cursor(de + (alvo - de) * t))

        if texto != anterior:                       # letra nova no fim "cai" no lugar
            caiu = len(texto) == len(anterior) + 1 and texto.startswith(anterior) and pos == len(texto) == fim
            anterior = texto
            anim.ativas.pop("letra", None)
            if caiu:
                cv.itemconfigure(escrito, text=visivel[:-1])
                cv.itemconfigure(nova, text=visivel[-1:])
                x = CAMPO_X + f_busca.measure(visivel[:-1])

                def cair(t):
                    cv.coords(nova, x, meio - 8 * (1 - t))
                    cv.itemconfigure(nova, fill=_misturar(destaque, FG, t))

                anim.ir("letra", 110, cair, fim=assentar)
            else:
                assentar()

    def assentar():
        cv.itemconfigure(escrito, text=visivel)
        cv.itemconfigure(nova, text="")

    def clicar_campo(x):
        texto, i = search.get(), inicio
        while i < len(texto) and CAMPO_X + f_busca.measure(texto[inicio:i+1]) - 4 < x:
            i += 1
        search.icursor(i)
        search.selection_clear()
        search.focus_set()
        desenhar_campo()

    def colar_primaria(_event=None):
        try:
            search.insert("insert", root.selection_get(selection="PRIMARY").replace("\n", " "))
        except tk.TclError:
            pass
        desenhar_campo()

    # rodapé
    cv.create_line(0, ALT-36, LARG, ALT-36, fill=LINE if PAPEL else PANEL)
    status = cv.create_text(20, ALT-18, anchor="w", text="Carregando…", fill=DIM, font=f_mini)
    dir_x = LARG - 16
    for tecla, acao in (("Esc", "sair"), ("↑↓", "escolher"), ("↵", "abrir")):
        dir_x -= f_mini.measure(acao)
        cv.create_text(dir_x, ALT-18, anchor="w", text=acao, fill=DIM, font=f_mini)
        larg = max(20, f_mini.measure(tecla) + 12)
        dir_x -= larg + 6
        _ret(cv, dir_x, ALT-28, dir_x+larg, ALT-8, 7, fill=TAG if PAPEL else PANEL)
        cv.create_text(dir_x + larg/2, ALT-18, text=tecla, fill=MUTED, font=f_mini)
        dir_x -= 14

    uso = jrcore.uso_ler()
    all_apps = jrcore.cache_ler()          # abre na hora com o cache; a leitura de verdade roda em segundo plano
    shown_apps = []
    fila = queue.Queue()

    def carregar():
        try:
            fila.put(jrcore.ler_aplicativos())
        except Exception:                  # nunca deixa a thread morrer calada sem avisar a janela
            fila.put(None)

    threading.Thread(target=carregar, daemon=True).start()

    def verificar_carga():
        nonlocal all_apps
        try:
            novos = fila.get_nowait()
        except queue.Empty:
            root.after(80, verificar_carga)
            return
        if novos is not None:
            if novos != all_apps:
                marcado = shown_apps[atual]["id"] if shown_apps else None
                all_apps = novos
                refresh_list()
                ids = [a["id"] for a in shown_apps]
                if marcado in ids:          # a releitura não tira a seleção do lugar
                    mover(ids.index(marcado))
            jrcore.cache_gravar(novos)
        elif not all_apps:
            cv.itemconfigure(status, text="Não consegui ler os aplicativos (use Ctrl+Enter para comandos).")

    atual = 0      # item selecionado
    topo = 0       # primeiro item visível
    saindo = False
    quadro2 = False                      # animação de 2 quadros, estilo NES
    Y0 = TOPO - 12
    blocos = {}                          # (inicial, cor) -> PhotoImage

    # Itens criados uma vez só; depois só mudam de texto, cor e posição.
    base_sel = float(Y0)
    sel_y = base_sel
    _pix(cv, 14, Y0+1, LARG-16, Y0+LINHA-1, 4, fill=SELECT, outline=destaque, width=0 if PAPEL else 2, tags="sel")
    seta_img = _bitmap(root, ("#...", "##..", "###.", "####", "###.", "##..", "#..."), destaque, 2)
    seta = cv.create_image(22, Y0+LINHA/2, image=seta_img, tags="sel")
    cv.create_text(LARG-32, Y0+LINHA/2, text="↵", fill=FG, font=f_letra, tags="sel")

    linhas = []
    for k in range(VISIVEIS):
        y = Y0 + k * LINHA
        linhas.append({
            "icone": cv.create_image(47, y+24, state="hidden"),
            "nome": cv.create_text(78, y+16, anchor="w", fill=FG, font=f_nome, state="hidden"),
            "desc": cv.create_text(78, y+34, anchor="w", fill=DIM, font=f_desc, state="hidden"),
            "app": None, "dx": 0.0,
        })
    vazio1 = cv.create_text(LARG/2, 220, fill=FG, font=f_letra, state="hidden")
    vazio2 = cv.create_text(LARG/2, 248, fill=DIM, font=f_desc, state="hidden")
    barra = cv.create_rectangle(0, 0, 0, 0, fill=LINE if PAPEL else destaque, width=0, state="hidden")

    def por_linha(k, dx):
        ln, y = linhas[k], Y0 + k * LINHA
        ln["dx"] = dx
        pulo = 2 if quadro2 and topo + k == atual else 0
        cv.coords(ln["icone"], 47 + dx, y + 24 - pulo)
        cv.coords(ln["nome"], 78 + dx, y + (16 if cv.itemcget(ln["desc"], "text") else 24))
        cv.coords(ln["desc"], 78 + dx, y + 34)

    def entrar(k, dist, ms, atraso=0):
        anim.ir(("linha", k), ms, lambda t: por_linha(k, dist * (1 - t)), atraso)

    def por_sel(y):
        nonlocal sel_y
        cv.move("sel", 0, y - sel_y)
        sel_y = y

    def desenhar(deslizar=True):
        nonlocal topo
        topo = max(0, min(topo, len(shown_apps) - VISIVEIS))
        comando = search.get().strip()
        if not shown_apps:
            if jrcore.calcular(comando) is not None:
                titulo, sub = f"= {jrcore.calcular(comando)}", "resultado"
            elif comando[:1] in ("!", ">"):
                titulo, sub = comando[1:].strip() or "…", "Enter roda no shell"
            elif not all_apps:
                titulo, sub = "Carregando…", ""
            elif comando.startswith("="):
                titulo, sub = "…", "conta incompleta"
            else:
                titulo, sub = "Nenhum aplicativo", "Enter roda como comando"
            cv.itemconfigure(vazio1, text=_cortar(titulo, f_letra, LARG-60), state="normal")
            cv.itemconfigure(vazio2, text=sub, state="normal")
        else:
            cv.itemconfigure(vazio1, state="hidden")
            cv.itemconfigure(vazio2, state="hidden")
        cv.itemconfigure("sel", state="normal" if shown_apps else "hidden")

        for k, ln in enumerate(linhas):
            i = topo + k
            app = shown_apps[i] if i < len(shown_apps) else None
            if app is None:
                for parte in ("icone", "nome", "desc"):
                    cv.itemconfigure(ln[parte], state="hidden")
                ln["app"] = None
                continue
            nome = app["name"]
            novo = ln["app"] != app.get("id", nome)
            ln["app"] = app.get("id", nome)
            chave = (_inicial(nome), cores[sum(map(ord, nome)) % len(cores)])
            if chave not in blocos:
                blocos[chave] = _bloco(root, *chave)
            desc = " ".join((app.get("comment") or "").split())
            cv.itemconfigure(ln["icone"], image=blocos[chave], state="normal")
            cv.itemconfigure(ln["nome"], text=_cortar(nome, f_nome, LARG-140), state="normal")
            cv.itemconfigure(ln["desc"], text=_cortar(desc, f_desc, LARG-140) if desc else "",
                             fill=MUTED if i == atual else DIM, state="normal")
            if novo and deslizar:
                entrar(k, 14, 100)
            else:
                por_linha(k, ln["dx"])

        if shown_apps:
            de, alvo = sel_y, float(Y0 + (atual - topo) * LINHA)
            anim.ir("sel", 90, lambda t: por_sel(de + (alvo - de) * t))
        if len(shown_apps) > VISIVEIS:
            area = VISIVEIS * LINHA
            tam = max(24, area * VISIVEIS / len(shown_apps))
            y = Y0 + (area - tam) * topo / (len(shown_apps) - VISIVEIS)
            cv.coords(barra, LARG-9, y, LARG-5, y+tam)
            cv.itemconfigure(barra, state="normal")
        else:
            cv.itemconfigure(barra, state="hidden")

    def pulsar():
        nonlocal quadro2
        quadro2 = not quadro2
        if not saindo:
            cv.coords(seta, 22 + (3 if quadro2 else 0), sel_y + LINHA/2)
            if shown_apps and 0 <= atual - topo < VISIVEIS:
                por_linha(atual - topo, linhas[atual - topo]["dx"])
            cv.itemconfigure(cursor, state="hidden" if quadro2 and "cursor" not in anim.ativas else "normal")
        root.after(420, pulsar)

    # ── abrir e fechar: cortina em faixas (funciona sem compositor) + fade (só com compositor) ──
    def cortina(abrindo, ms, fim=None):
        cv.delete("cortina")
        alt = ALT / 8
        faixas = [cv.create_rectangle(0, 0, 0, 0, fill=BG, width=0, tags="cortina") for _ in range(8)]

        def passo(t):
            resto = 1 - t if abrindo else t
            for n, item in enumerate(faixas):
                y, larg = n * alt, LARG * resto
                x = 0 if n % 2 else LARG - larg
                cv.coords(item, x, y, x + larg, y + alt)
            try:
                root.attributes("-alpha", t if abrindo else 1 - t)
            except tk.TclError:
                pass

        def acabar():
            cv.delete("cortina")
            if fim:
                fim()

        anim.ir("cortina", ms, passo, fim=acabar if abrindo else fim)

    def sair():
        nonlocal saindo
        if saindo:
            return "break"
        saindo = True
        anim.parar()
        cortina(False, 90, fim=root.destroy)
        return "break"

    def refresh_list(_event=None):
        nonlocal shown_apps, atual, topo
        texto = search.get()
        comando = texto.strip()
        especial = comando[:1] in ("!", ">", "=")
        shown_apps = [] if especial else jrcore.buscar(all_apps, texto, uso)
        atual = topo = 0
        cv.itemconfigure(status, text=f"{len(shown_apps)} de {len(all_apps)} apps" if all_apps else "Carregando…")
        desenhar()
        return "break"

    def mover(delta):
        nonlocal atual, topo
        if not shown_apps:
            return "break"
        atual = max(0, min(len(shown_apps) - 1, atual + delta))
        topo = max(atual - VISIVEIS + 1, min(topo, atual))
        desenhar(deslizar=False)          # rolando com o teclado, só a seleção se mexe
        return "break"

    def item_em(y):
        i = topo + int((y - (TOPO - 12)) // LINHA)
        return i if topo <= i < min(len(shown_apps), topo + VISIVEIS) else None

    def passar_mouse(e):
        nonlocal atual
        i = item_em(e.y)
        if i is not None and i != atual:
            atual = i
            desenhar(deslizar=False)

    def clicar(e):
        if abs(e.y - meio) <= 20:
            clicar_campo(e.x)
        elif item_em(e.y) is not None:
            passar_mouse(e)
            launch_selected()

    def rolar(delta):
        nonlocal topo, atual
        topo = max(0, min(topo + delta, len(shown_apps) - VISIVEIS))
        atual = max(topo, min(atual, topo + VISIVEIS - 1, len(shown_apps) - 1))
        desenhar(deslizar=False)

    def launch_selected(_event=None):
        if saindo or not shown_apps:
            return "break"
        app = shown_apps[atual]
        try:
            launch_app(app)
            jrcore.uso_registrar(app["id"])       # o app já subiu; a animação não atrasa nada
            cv.itemconfigure("sel", state="normal")
            cv.itemconfigure(linhas[atual - topo]["nome"], fill=destaque)
            sair()
        except (OSError, ValueError) as exc:
            messagebox.showerror("JRun", str(exc), parent=root)
            search.focus_set()
        return "break"

    def run_command(_event=None):
        argv = jrcore.argv_do_comando(search.get())
        if saindo or not argv:
            return "break"
        if argv[0] != "sh" and shutil.which(argv[0]) is None and not os.path.isabs(argv[0]):
            messagebox.showerror("JRun", f"Comando não encontrado: {argv[0]}", parent=root)
            search.focus_set()
            return "break"
        try:
            subprocess.Popen(argv, cwd=os.path.expanduser("~"), start_new_session=True,
                             stdin=subprocess.DEVNULL)
            sair()
        except (OSError, ValueError) as exc:
            messagebox.showerror("JRun", str(exc), parent=root)
            search.focus_set()
        return "break"

    def search_enter(_event=None):
        query = search.get().strip()
        if query[:1] in ("!", ">"):
            return run_command()
        if jrcore.calcular(query) is not None:
            return "break"
        if query and all_apps and not shown_apps:
            return run_command()
        return launch_selected()

    cv.bind("<Motion>", passar_mouse)
    cv.bind("<Button-1>", clicar)          # um clique abre
    cv.bind("<Button-2>", colar_primaria)
    root.bind("<Button-4>", lambda _e: rolar(-1))
    root.bind("<Button-5>", lambda _e: rolar(1))
    texto_busca.trace_add("write", lambda *_: refresh_list())   # atualiza antes do Enter, mesmo digitando rápido
    for tecla in ("<Return>", "<KP_Enter>"):
        search.bind(tecla, search_enter)
    search.bind("<Control-Return>", run_command)
    search.bind("<Control-KP_Enter>", run_command)
    root.bind("<Escape>", lambda _event: sair())
    search.bind("<Down>", lambda _e: mover(1))
    search.bind("<Up>", lambda _e: mover(-1))
    search.bind("<Control-n>", lambda _e: mover(1))
    search.bind("<Control-p>", lambda _e: mover(-1))
    search.bind("<Next>", lambda _e: mover(VISIVEIS))
    search.bind("<Prior>", lambda _e: mover(-VISIVEIS))
    root.bind("<Control-a>", lambda _event: (search.select_range(0, "end"), "break"))
    root.bind("<Control-l>", lambda _event: (search.focus_set(), search.select_range(0, "end"), "break"))

    # roda depois do próprio Entry: pega setas, Home/End e seleção
    search.bindtags(search.bindtags() + ("JRunCampo",))
    search.bind_class("JRunCampo", "<KeyPress>", desenhar_campo)
    texto_busca.trace_add("write", desenhar_campo)

    refresh_list()
    desenhar_campo()
    for k in range(VISIVEIS):                         # entrada escalonada
        entrar(k, 36, 150, atraso=40 + k * 18)
    cortina(True, 150)
    root.after(420, pulsar)
    search.focus_set()
    root.after(80, verificar_carga)
    root.mainloop()


def _cli(args) -> int:
    if "-h" in args or "--help" in args:
        print('uso: jcore/JRun.py [-h]\nLançador de aplicativos e comandos.')
        return 0
    flags = [a for a in args if a.startswith("-") and a != "-"]
    if flags:
        print(f"JRun: opção desconhecida: {flags[0]} (veja --help)", file=sys.stderr)
        return 2
    try:
        main()
    except tk.TclError as exc:
        if not str(exc).startswith(("no display name", "couldn't connect to display")):
            raise
        print("JRun: sem interface gráfica (DISPLAY ausente ou inacessível).", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
