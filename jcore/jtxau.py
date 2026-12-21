#!/usr/bin/env python3
"""jtxau — a despedida no tty quando a sessão JWM acaba.

O start-jwm chama isto depois que o Xorg fecha: limpa a poluição do tty e
mostra, nas cores do jtheme, o txauzinho e o que de importante rolou na
sessão (quedas do JDesk/JBar, erros do JWM, picom/JToast que não subiram,
erros do Xorg, arquivos do JDev sem commit, processos que sobraram).

Uso (o start-jwm monta os argumentos sozinho):
    jcore/jtxau.py --duracao 7540 --codigo 0 \
             --desde-jwm 12345 --desde-sessao 678 --desde-xorg 90
Os --desde-* são os tamanhos dos logs antes da sessão começar: só o que foi
escrito durante ESTA sessão entra no resumo.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
LOG_JWM = CACHE / "jwm.log"
LOG_SESSAO = CACHE / "jwm-session.log"
LOG_XORG = CACHE / "jdev" / "xorg-sessao.log"

# Tema embutido (Tokyo Night) pra quando não há jtheme.py ao lado.
T = dict(bg_deep="#13141c", bg="#1a1b26", bg_alt="#1f2335", line="#292e42",
         fg="#a9b1d6", fg_bright="#c0caf5", secondary="#737aa2", dim="#565f89",
         focus="#b04a67", on_accent="#fbe9ef", red="#f7768e", green="#9ece6a",
         yellow="#e0af68", cyan="#7dcfff", purple="#bb9af7", label="Tokyo Night")
TEMA_NOME = "tokyonight"
_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")
try:
    sys.path.insert(0, str(AQUI))
    import jcore.jtheme as jtheme
    # só aceita cor no formato #rrggbb: um jtheme quebrado não derruba a despedida
    T = {**T, **{k: v for k, v in jtheme.T.items()
                 if k in T and ((k == "label" and isinstance(v, str))
                                or (isinstance(v, str) and _HEX_RE.fullmatch(v)))}}
    if isinstance(jtheme.NOME, str):
        TEMA_NOME = jtheme.NOME
except Exception:
    pass

SEM_COR = os.environ.get("TERM") == "dumb" or not sys.stdout.isatty()
LOG_MAX = 1 << 20          # lê no máximo 1 MiB do rabo de cada log


def _ansi(hexcor: str, fundo=False) -> str:
    if SEM_COR:
        return ""
    r, g, b = (int(hexcor[i:i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[{48 if fundo else 38};2;{r};{g};{b}m"


def txt(texto, fg=None, bg=None, bold=False, dim=False) -> str:
    if SEM_COR:
        return texto
    codigos = ("\x1b[1m" if bold else "") + ("\x1b[2m" if dim else "")
    if fg:
        codigos += _ansi(T[fg])
    codigos += _ansi(T[bg or "bg_deep"], fundo=True)
    return codigos + texto + "\x1b[0m"


def limpar(texto: str) -> str:
    """Texto vindo de log nunca leva escape/CR/controle pro tty (um \\x1b[2J apagaria o painel)."""
    return "".join(c if (c >= " " and not "\x7f" <= c <= "\x9f") else "?" for c in str(texto))


def _cortar_visivel(conteudo: str, n: int) -> str:
    """Corta uma string com códigos ANSI em `n` caracteres visíveis (sem quebrar os códigos)."""
    out, vis, i = [], 0, 0
    while i < len(conteudo) and vis < n:
        m = re.compile(r"\x1b\[[0-9;]*m").match(conteudo, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        out.append(conteudo[i])
        vis += 1
        i += 1
    if i < len(conteudo) and "\x1b" in conteudo:
        out.append("\x1b[0m")
    return "".join(out)


def cortar(texto: str, n: int) -> str:
    return texto if len(texto) <= n else texto[:max(0, n - 1)] + "…"


def ler_desde(caminho: Path, desde: int, ino: int = 0) -> str:
    """Só o que foi escrito no log depois do byte `desde` (a sessão de agora).

    Só lê arquivo comum (FIFO/dispositivo/pasta travariam ou enganariam), no máximo
    LOG_MAX bytes do final, e recomeça do zero se o log girou (inode diferente
    do que o start-jwm anotou, ou arquivo menor que o offset)."""
    fd = None
    try:
        fd = os.open(caminho, os.O_RDONLY | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return ""
        if (ino and info.st_ino != ino) or desde > info.st_size or desde < 0:
            desde = 0                       # log girou: o arquivo atual é todo desta sessão
        desde = max(desde, info.st_size - LOG_MAX)
        os.lseek(fd, desde, os.SEEK_SET)
        pedacos, falta = [], info.st_size - desde
        while falta > 0:
            b = os.read(fd, min(falta, 1 << 16))
            if not b:
                break
            pedacos.append(b)
            falta -= len(b)
        return b"".join(pedacos).decode("utf-8", "replace")
    except OSError:
        return ""
    finally:
        if fd is not None:
            os.close(fd)


# ---------------------------------------------------------- o que rolou --

def eventos_jwm(log: str) -> list:
    """[(gravidade, texto)] do log do JWM: 2 = erro, 1 = aviso, 0 = fato."""
    ev = []
    quedas = log.count("JDesk encerrou")
    if "JDesk caiu demais" in log:
        ev.append((2, "JDesk caiu demais e o JWM desistiu de reiniciar"))
    elif quedas:
        ev.append((1, f"JDesk caiu {quedas}x e foi reiniciado"))
    if "JBar encerrou" in log:
        ev.append((1, "JBar encerrou durante a sessão"))
    if "Não foi possível iniciar o JDesk" in log:
        ev.append((2, "JDesk não conseguiu iniciar"))
    if "Não foi possível iniciar a JBar" in log:
        ev.append((2, "JBar não conseguiu iniciar"))
    if "JWM terminou com erro" in log:
        ev.append((2, "JWM terminou com erro (veja o traceback no log)"))
    if "Erro durante encerramento" in log:
        ev.append((1, "erro durante o encerramento do JWM"))
    n = log.count("Erro de protocolo X11")
    if n:
        ev.append((1, f"{n} erro(s) de protocolo X11 (janela que sumiu no meio)"))
    n = log.count("workspace") and len(re.findall(r"workspace \d+ cheio", log))
    if n:
        ev.append((0, f"workspace cheio recusou janela {n}x"))
    n = log.count("Monitores mudaram")
    if n:
        ev.append((0, f"monitores mudaram {n}x (layout reaplicado)"))
    for m in re.finditer(r"Cores recarregadas \(tema ([^)\n]{1,60})\)", log):
        ev.append((0, f"tema trocado para {m[1]} durante a sessão"))
    if "Não consegui recarregar o tema" in log or "Falha ao recarregar o jtheme" in log:
        ev.append((1, "troca de tema falhou uma vez"))
    for m in re.finditer(r"Atalho ocupado: Super\+(\S+)", log):
        ev.append((1, f"atalho Super+{m[1]} já estava ocupado"))
    # avisos/erros genéricos que os padrões acima não pegaram
    conhecidos = ("JDesk", "JBar", "protocolo X11", "workspace", "Monitores",
                  "Cores recarregadas", "jtheme", "Atalho ocupado",
                  "terminou com erro", "durante encerramento")
    vistos = set()
    for m in re.finditer(r"\d{4}-\d\d-\d\d (\d\d:\d\d):\d\d (WARNING|ERROR) (.{1,300})", log):
        hora, nivel, msg = m.groups()
        if any(k in msg for k in conhecidos) or msg in vistos:
            continue
        vistos.add(msg)
        ev.append((2 if nivel == "ERROR" else 1, f"{hora} {msg.strip()}"))
    return ev


def eventos_sessao(log: str) -> list:
    ev = []
    if "picom não instalado" in log:
        ev.append((1, "picom não instalado: sessão sem compositor"))
    elif "picom não iniciado" in log:
        ev.append((1, "picom não iniciado (sem arquivo de configuração)"))
    if "picom (glx) falhou" in log:
        ev.append((1, "picom falhou no glx e caiu pro xrender"))
    if "jwm-layout falhou" in log:
        ev.append((1, "jwm-layout falhou (monitores/wallpaper podem ter ficado errados)"))
    if "JToast não iniciado" in log:
        ev.append((0, "JToast não subiu (sem D-Bus ou sem jeepney): sem notificações"))
    return ev


def eventos_xorg(log: str) -> list:
    erros = []
    for linha in log.splitlines():
        if "(EE)" in linha:
            msg = linha.split("(EE)", 1)[1].strip()
            if msg and msg not in erros:
                erros.append(msg)
    if not erros:
        return []
    ev = [(1, f"Xorg reclamou: {erros[0]}")]
    if len(erros) > 1:
        ev.append((0, f"e mais {len(erros) - 1} erro(s) do Xorg no log"))
    return ev


def git_jdev() -> list:
    """Arquivos do JDev sem commit: o Jacob às vezes esquece de subir o trabalho."""
    try:
        branch = subprocess.run(["git", "-C", str(AQUI), "branch", "--show-current"],
                                capture_output=True, text=True, timeout=2).stdout.strip()
        proc = subprocess.run(["git", "-C", str(AQUI), "status", "--porcelain"],
                              capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:            # fora de um repo / git quebrado: não afirma nada
        return []
    status = proc.stdout
    n = len([l for l in status.splitlines() if l.strip()])
    if not n:
        return [(0, "JDev limpo no git" + (f" (branch {branch})" if branch else ""))]
    return [(1, f"{n} arquivo(s) do JDev sem commit"
                + (f" na branch {branch}" if branch else "") + " — não esquece de subir")]


def _ppid(pid: str):
    try:
        resto = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return int(resto[1])
    except (OSError, IndexError, ValueError):
        return None


def processos_sobrando() -> list:
    """Processos da sessão que continuaram vivos depois que o X fechou.

    Scripts do JDev: só conta quem foi lançado por um python rodando o arquivo
    de dentro desta pasta (um vim editando JDesk.py não conta). O picom não tem
    caminho do JDev na linha de comando: conta se é seu e ficou órfão (pai = 1)."""
    scripts = ("JDesk.py", "JBar.py", "JToast.py", "jdoodles.py", "jhello.py")
    meu_uid = os.getuid()
    achados = []
    try:
        for proc in Path("/proc").iterdir():
            if not proc.name.isdigit() or int(proc.name) == os.getpid():
                continue
            try:
                if proc.stat().st_uid != meu_uid:
                    continue
                args = (proc / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
                cwd = os.readlink(proc / "cwd")
            except OSError:
                continue
            if not args or not args[0]:
                continue
            exe = os.path.basename(args[0])
            if exe == "picom":
                if _ppid(proc.name) == 1:
                    achados.append(f"picom (pid {proc.name})")
            elif exe.startswith("python"):
                for a in args[1:]:
                    if os.path.basename(a) in scripts:
                        alvo = os.path.normpath(a if os.path.isabs(a) else os.path.join(cwd, a))
                        if os.path.dirname(alvo) == str(AQUI) or os.path.dirname(alvo).startswith(str(AQUI) + os.sep):
                            achados.append(f"{os.path.basename(a)} (pid {proc.name})")
                        break
    except OSError:
        pass
    if not achados:
        return []
    return [(1, "sobrou processo da sessão: " + ", ".join(sorted(set(achados))))]


# ------------------------------------------------------------- desenho --

def duracao_txt(segundos: int) -> str:
    h, resto = divmod(max(0, segundos), 3600)
    m, s = divmod(resto, 60)
    return f"{h}h{m:02d}" if h else (f"{m}min" if m else f"{s}s")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="jtxau", description="Despedida da sessão JWM no tty")
    ap.add_argument("--duracao", type=int, default=0)
    ap.add_argument("--codigo", type=int, default=0)
    ap.add_argument("--desde-jwm", type=int, default=0)
    ap.add_argument("--desde-sessao", type=int, default=0)
    ap.add_argument("--desde-xorg", type=int, default=0)
    ap.add_argument("--ino-jwm", type=int, default=0, help="inode do jwm.log no começo")
    ap.add_argument("--ino-sessao", type=int, default=0)
    ap.add_argument("--ino-xorg", type=int, default=0)
    ap.add_argument("--log-xorg", default="", help="caminho do log do Xorg desta sessão")
    ap.add_argument("--largura", type=int, default=0, help="força a largura (teste)")
    args = ap.parse_args(argv)

    log_xorg = Path(args.log_xorg) if args.log_xorg else LOG_XORG
    log_jwm = ler_desde(LOG_JWM, args.desde_jwm, args.ino_jwm)
    eventos = (eventos_jwm(log_jwm)
               + eventos_sessao(ler_desde(LOG_SESSAO, args.desde_sessao, args.ino_sessao))
               + eventos_xorg(ler_desde(log_xorg, args.desde_xorg, args.ino_xorg))
               + git_jdev() + processos_sobrando())
    if args.codigo:
        eventos.insert(0, (2, f"a sessão fechou com código {args.codigo}"))
    eventos = [(g, limpar(t)) for g, t in eventos]
    eventos.sort(key=lambda e: -e[0])

    cols = args.largura or shutil.get_terminal_size((80, 24)).columns
    cols = max(20, min(cols, 200))      # largura absurda (COLUMNS=100000) não vira só margem
    w = max(20, min(74, cols - 4))
    margem = " " * max(0, (cols - w) // 2)
    dentro = w - 4

    def linha(conteudo=""):
        """Uma linha do painel, com fundo do tema de ponta a ponta."""
        conteudo = _cortar_visivel(conteudo, dentro)
        visivel = len(re.sub(r"\x1b\[[0-9;]*m", "", conteudo))
        return (margem + txt("  ", bg="bg") + conteudo
                + txt(" " * max(0, dentro - visivel) + "  ", bg="bg"))

    def campo(rotulo, valor, cor_valor="fg_bright"):
        return linha(txt(rotulo.ljust(10), "secondary", bg="bg")
                     + txt(cortar(valor, dentro - 10), cor_valor, bg="bg", bold=True))

    hora = time.localtime().tm_hour
    frase = ("descansa bem" if hora < 6 or hora >= 22 else
             "bom dia pra ti" if hora < 12 else
             "boa tarde pra ti" if hora < 18 else "boa noite pra ti")
    m = re.search(r"JWM iniciado em (\d{1,5}x\d{1,5})", log_jwm)
    janelas = log_jwm.count("Gerenciada:")

    saida = [margem + txt(" " * w, bg="bg_deep")]
    cabecalho = (txt(" ◆ JDev ", "on_accent", bg="focus", bold=True)
                 + txt("  sessão encerrada", "fg_bright", bg="bg", bold=True))
    relogio = time.strftime("%H:%M")
    largura_cab = len(" ◆ JDev ") + len("  sessão encerrada")
    if dentro >= largura_cab + len(relogio) + 1:
        cabecalho += txt(" " * (dentro - largura_cab - len(relogio)), bg="bg") + txt(relogio, "dim", bg="bg")
    saida.append(linha(cabecalho))
    saida.append(linha(txt("─" * dentro, "line", bg="bg")))
    saida.append(linha(txt(r"  /\_/\   z", "focus", bg="bg")
                       + txt(f"   até logo · {frase}", "fg_bright", bg="bg", bold=True)))
    saida.append(linha(txt(" ( -.- ) z", "focus", bg="bg")))
    saida.append(linha(txt("  > ^ <", "focus", bg="bg")))
    saida.append(linha())
    saida.append(campo("duração", duracao_txt(args.duracao)))
    saida.append(campo("tema", f"{TEMA_NOME} ({T.get('label', TEMA_NOME)})"))
    if m:
        saida.append(campo("tela", m[1] + (f" · {janelas} janela(s) gerenciada(s)" if janelas else "")))
    saida.append(linha())
    saida.append(linha(txt("o que rolou", "cyan", bg="bg", bold=True)))
    if not eventos:
        saida.append(linha(txt("✓ ", "green", bg="bg", bold=True)
                           + txt("sessão limpa, nada de importante rolou", "fg", bg="bg")))
    for gravidade, texto in eventos[:7]:
        icone, cor = (("✗", "red") if gravidade == 2 else
                      ("!", "yellow") if gravidade == 1 else ("·", "secondary"))
        saida.append(linha(txt(icone + " ", cor, bg="bg", bold=True)
                           + txt(cortar(texto, dentro - 2), "fg", bg="bg")))
    if len(eventos) > 7:
        saida.append(linha(txt(f"  e mais {len(eventos) - 7} coisa(s) nos logs", "dim", bg="bg")))
    saida.append(linha())
    saida.append(linha(txt("jwm", "green", bg="bg", bold=True)
                       + txt(" pra voltar · logs em ~/.cache/jwm.log", "dim", bg="bg")))
    saida.append(margem + txt(" " * w, bg="bg_deep"))
    print("\n".join(saida))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
