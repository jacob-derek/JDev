#!/usr/bin/env python3
"""JRun — lançador leve de aplicativos e comandos para o JWM (X11)."""
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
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
except (ImportError, AttributeError, KeyError):
    BG, PANEL, FG, BLUE = "#1a1b26", "#24283b", "#c0caf5", "#7aa2f7"
    DIM, SELECT, MUTED = "#565f89", "#36415f", "#a9b1d6"
    PAPEL = False
    TAG, LINE, RED = PANEL, DIM, "#f7768e"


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

    cv = tk.Canvas(root, width=LARG, height=ALT, bg=BG, highlightthickness=0)
    cv.pack(fill="both", expand=True)

    # campo de busca
    if PAPEL:
        cv.create_rectangle(0, 0, LARG, 30, fill=TAG, width=0)
        cv.create_text(12, 15, anchor="w", text="□ JRun Del Snarf Undo | Look |", fill=FG, font=f_desc)
        cv.create_text(20, 62, text="%", fill=RED, font=f_letra)
        campo = BG
    else:
        _ret(cv, 16, 16, LARG-16, 76, 18, fill=BLUE)
        _ret(cv, 18, 18, LARG-18, 74, 16, fill=PANEL)
        cv.create_oval(36, 37, 51, 52, outline=BLUE, width=2)
        cv.create_line(49, 50, 56, 57, fill=BLUE, width=2, capstyle="round")
        campo = PANEL
    texto_busca = tk.StringVar(root)
    search = tk.Entry(cv, textvariable=texto_busca, bg=campo, fg=FG, insertbackground=BLUE,
                      insertwidth=2, relief="flat", bd=0, highlightthickness=0, font=(fam, -19))
    cv.create_window(40 if PAPEL else 70, 46 if not PAPEL else 62, anchor="w", window=search,
                     width=LARG-70-36, height=34)
    # texto de ajuda dentro do próprio campo (o Entry cobriria um texto desenhado no canvas)
    dica = tk.Label(search, text="Buscar app, !comando ou =conta", bg=campo, fg=DIM, font=f_desc, bd=0)
    dica.bind("<Button-1>", lambda _e: search.focus_set())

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

    def desenhar():
        nonlocal topo
        cv.delete("lista")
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
            cv.create_text(LARG/2, 220, text=_cortar(titulo, f_letra, LARG-60), fill=FG, font=f_letra, tags="lista")
            cv.create_text(LARG/2, 248, text=sub, fill=DIM, font=f_desc, tags="lista")
            return
        cores = (BLUE, RED, FG, MUTED)
        for linha, app in enumerate(shown_apps[topo:topo + VISIVEIS]):
            i, y = topo + linha, TOPO - 12 + linha * LINHA
            sel = i == atual
            if sel:
                _ret(cv, 12, y+1, LARG-16, y+LINHA-1, 14, fill=SELECT, tags="lista")
                if not PAPEL:
                    _ret(cv, 16, y+13, 20, y+LINHA-13, 2, fill=BLUE, tags="lista")
                cv.create_text(LARG-32, y+LINHA/2, text="↵", fill=FG if PAPEL else BLUE, font=f_letra, tags="lista")
            nome = app["name"]
            _ret(cv, 30, y+7, 64, y+41, 11, fill=TAG if PAPEL else (BG if sel else PANEL), tags="lista")
            cv.create_text(47, y+24, text=nome[:1].upper(), fill=cores[sum(map(ord, nome)) % 4],
                           font=f_letra, tags="lista")
            desc = " ".join((app.get("comment") or "").split())
            cv.create_text(78, y+(16 if desc else 24), anchor="w", text=_cortar(nome, f_nome, LARG-140),
                           fill=FG, font=f_nome, tags="lista")
            if desc:
                cv.create_text(78, y+34, anchor="w", text=_cortar(desc, f_desc, LARG-140),
                               fill=MUTED if sel else DIM, font=f_desc, tags="lista")
        if len(shown_apps) > VISIVEIS:
            area = VISIVEIS * LINHA
            tam = max(24, area * VISIVEIS / len(shown_apps))
            y = TOPO - 12 + (area - tam) * topo / (len(shown_apps) - VISIVEIS)
            _ret(cv, LARG-9, y, LARG-5, y+tam, 2, fill=LINE if PAPEL else DIM, tags="lista")

    def refresh_list(_event=None):
        nonlocal shown_apps, atual, topo
        texto = search.get()
        comando = texto.strip()
        especial = comando[:1] in ("!", ">", "=")
        shown_apps = [] if especial else jrcore.buscar(all_apps, texto, uso)
        atual = topo = 0
        if texto:
            dica.place_forget()
        else:
            dica.place(x=8, rely=0.5, anchor="w")
        cv.itemconfigure(status, text=f"{len(shown_apps)} de {len(all_apps)} apps" if all_apps else "Carregando…")
        desenhar()
        return "break"

    def mover(delta):
        nonlocal atual, topo
        if not shown_apps:
            return "break"
        atual = max(0, min(len(shown_apps) - 1, atual + delta))
        topo = max(atual - VISIVEIS + 1, min(topo, atual))
        desenhar()
        return "break"

    def item_em(y):
        i = topo + int((y - (TOPO - 12)) // LINHA)
        return i if topo <= i < min(len(shown_apps), topo + VISIVEIS) else None

    def passar_mouse(e):
        nonlocal atual
        i = item_em(e.y)
        if i is not None and i != atual:
            atual = i
            desenhar()

    def clicar(e):
        if item_em(e.y) is not None:
            passar_mouse(e)
            launch_selected()

    def rolar(delta):
        nonlocal topo, atual
        topo = max(0, min(topo + delta, len(shown_apps) - VISIVEIS))
        atual = max(topo, min(atual, topo + VISIVEIS - 1, len(shown_apps) - 1))
        desenhar()

    def launch_selected(_event=None):
        if not shown_apps:
            return "break"
        app = shown_apps[atual]
        try:
            launch_app(app)
            jrcore.uso_registrar(app["id"])
            root.destroy()
        except (OSError, ValueError) as exc:
            messagebox.showerror("JRun", str(exc), parent=root)
            search.focus_set()
        return "break"

    def run_command(_event=None):
        argv = jrcore.argv_do_comando(search.get())
        if not argv:
            return "break"
        if argv[0] != "sh" and shutil.which(argv[0]) is None and not os.path.isabs(argv[0]):
            messagebox.showerror("JRun", f"Comando não encontrado: {argv[0]}", parent=root)
            search.focus_set()
            return "break"
        try:
            subprocess.Popen(argv, cwd=os.path.expanduser("~"), start_new_session=True,
                             stdin=subprocess.DEVNULL)
            root.destroy()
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
    root.bind("<Button-4>", lambda _e: rolar(-1))
    root.bind("<Button-5>", lambda _e: rolar(1))
    texto_busca.trace_add("write", lambda *_: refresh_list())   # atualiza antes do Enter, mesmo digitando rápido
    for tecla in ("<Return>", "<KP_Enter>"):
        search.bind(tecla, search_enter)
    search.bind("<Control-Return>", run_command)
    search.bind("<Control-KP_Enter>", run_command)
    root.bind("<Escape>", lambda _event: root.destroy())
    search.bind("<Down>", lambda _e: mover(1))
    search.bind("<Up>", lambda _e: mover(-1))
    search.bind("<Control-n>", lambda _e: mover(1))
    search.bind("<Control-p>", lambda _e: mover(-1))
    search.bind("<Next>", lambda _e: mover(VISIVEIS))
    search.bind("<Prior>", lambda _e: mover(-VISIVEIS))
    root.bind("<Control-a>", lambda _event: (search.select_range(0, "end"), "break"))
    root.bind("<Control-l>", lambda _event: (search.focus_set(), search.select_range(0, "end"), "break"))

    refresh_list()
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
