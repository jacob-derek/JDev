#!/usr/bin/env python3
"""
jtheme - temas e medidas compartilhados pelo JDev (JWM, JBar, JTerm, JDesk, JCode, JRun).

Temas:  tokyonight (padrão) · void (preto) · ashes · hipopoto · gruvbox · carbon · acme (claro) · capa (claro rosado)

Escolha do tema, em ordem:
    1. variável de ambiente  JTHEME=gruvbox
    2. arquivo               ~/.config/jdev/theme   (uma palavra)
    3. padrão                tokyonight

Linha de comando:
    python3 jcore/jtheme.py              lista os temas (o ativo vem marcado)
    python3 jcore/jtheme.py set gruvbox  grava a escolha (vale na próxima sessão / próximo JDesk)
    python3 jcore/jtheme.py show [nome]  mostra as cores no terminal
    python3 jcore/jtheme.py check [nome] confere chaves, cores e contraste (aponta o valor errado)

Só constantes e funções leves: pode ser importado por qualquer programa sem custo.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# ══════════════════════════════════════════════════════════════════════════════
#  Os temas. Cada cor tem um PAPEL (não um nome de tema): trocar de tema é trocar o dicionário.
# ══════════════════════════════════════════════════════════════════════════════
THEMES: dict[str, dict] = {
    "tokyonight": dict(
        geometria=dict(borda=2, canto=14, gap=10, tela=12, barra=46, pilula=34, fonte=12, pad=14, modulo_gap=8, relogio="centro", direita="completa", wallpaper=True),
        label="Tokyo Night", light=False,
        bg_deep="#13141c", bg="#1a1b26", bg_alt="#1f2335", bg_hover="#2a2f45",
        line="#292e42", line2="#3b4261", select="#33467c",
        fg="#a9b1d6", fg_bright="#c0caf5", fg_soft="#9aa5ce", dim="#565f89", comment="#636da6", ln="#444b6a",
        secondary="#737aa2",
        on_bright="#16161e", on_accent="#fbe9ef", focus="#b04a67", border="#56566e",
        red="#f7768e", green="#9ece6a", yellow="#e0af68", orange="#ff9e64",
        blue="#7aa2f7", cyan="#7dcfff", cyan2="#89ddff", purple="#bb9af7",
        border_idle="#292e42", header_idle="#6b7394", header_focus="#16161e",
        ansi_black="#15161e", ansi_brightblack="#7b83a8", ansi_white="#a9b1d6", ansi_brightwhite="#c0caf5",
    ),
    # Preto de verdade (o "terminal escuro" que deixa o texto colorido saltar): fundo quase #000, cores vivas.
    "void": dict(
        geometria=dict(borda=1, canto=10, gap=14, tela=16, barra=48, pilula=32, fonte=12, pad=16, modulo_gap=12, relogio="centro", direita="minima", wallpaper=True),
        label="Void (preto)", light=False,
        bg_deep="#000000", bg="#0a0a0a", bg_alt="#141414", bg_hover="#212121",
        line="#1c1c1c", line2="#333333", select="#243049",
        fg="#cccccc", fg_bright="#f2f2f2", fg_soft="#a8a8a8", dim="#767676", comment="#808080", ln="#4a4a4a",
        secondary="#999999",
        on_bright="#0a0a0a", on_accent="#0a0a0a", focus="#8f7bff", border="#3d3d3d",
        red="#ff5f6d", green="#5fd38d", yellow="#f0c674", orange="#ff9e64",
        blue="#6aa9ff", cyan="#56d4dd", cyan2="#8be9fd", purple="#c792ea",
        border_idle="#1c1c1c", header_idle="#808080", header_focus="#0a0a0a",
        ansi_black="#000000", ansi_brightblack="#808080", ansi_white="#cccccc", ansi_brightwhite="#f2f2f2",
    ),
    "ashes": dict(
        geometria=dict(borda=2, canto=8, gap=8, tela=10, barra=44, pilula=34, fonte=12, pad=12, modulo_gap=8, relogio="centro", direita="completa", wallpaper=True),
        label="Ashes of the Wake", light=False,
        bg_deep="#101713", bg="#18231e", bg_alt="#22332b", bg_hover="#304338",
        line="#2c4035", line2="#49604c", select="#6a4932",
        fg="#d8c6a0", fg_bright="#f0dfb5", fg_soft="#b8b497", dim="#82907b", comment="#71806c", ln="#536252",
        secondary="#a79a73",
        on_bright="#151914", on_accent="#151914", focus="#d15b32", border="#59624c",
        red="#d94b2f", green="#a8a94e", yellow="#d7ad55", orange="#e77a36",
        blue="#638c79", cyan="#72a99a", cyan2="#9fc4b0", purple="#a17c79",
        border_idle="#2c4035", header_idle="#9a9a70", header_focus="#151914",
        ansi_black="#151914", ansi_brightblack="#71806c", ansi_white="#d8c6a0", ansi_brightwhite="#f0dfb5",
    ),

    # Capa escura de pintura e papel envelhecido: preto, vinho e vermelho queimado.
    "hipopoto": dict(
        geometria=dict(borda=3, canto=6, gap=6, tela=8, barra=46, pilula=36, fonte=13, pad=12, modulo_gap=6, relogio="centro", direita="completa", wallpaper=True),
        label="Hipopoto", light=False,
        bg_deep="#090808", bg="#141111", bg_alt="#211918", bg_hover="#302321",
        line="#382725", line2="#59403a", select="#63312d",
        fg="#c9b8a7", fg_bright="#ead9c6", fg_soft="#b9a698", dim="#806e67", comment="#78645e", ln="#594943",
        secondary="#a68b7c",
        on_bright="#100b0b", on_accent="#f2ded0", focus="#b63e35", border="#72514a",
        red="#d34b3f", green="#8e9a72", yellow="#c6a16a", orange="#d16a45",
        blue="#778a91", cyan="#8ba6a3", cyan2="#b0c2b8", purple="#a77b82",
        border_idle="#382725", header_idle="#a68b7c", header_focus="#100b0b",
        ansi_black="#100b0b", ansi_brightblack="#78645e", ansi_white="#c9b8a7", ansi_brightwhite="#ead9c6",
    ),
    "gruvbox": dict(
        geometria=dict(borda=2, canto=12, gap=10, tela=12, barra=46, pilula=34, fonte=12, pad=14, modulo_gap=10, relogio="centro", direita="completa", wallpaper=True),
        label="Gruvbox Dark", light=False,
        bg_deep="#1d2021", bg="#282828", bg_alt="#3c3836", bg_hover="#504945",
        line="#3c3836", line2="#504945", select="#504945",
        fg="#d5c4a1", fg_bright="#ebdbb2", fg_soft="#bdae93", dim="#928374", comment="#928374", ln="#665c54",
        secondary="#a89984",
        on_bright="#1d2021", on_accent="#1d2021", focus="#d3869b", border="#665c54",
        red="#fb4934", green="#b8bb26", yellow="#fabd2f", orange="#fe8019",
        blue="#83a598", cyan="#8ec07c", cyan2="#8ec07c", purple="#d3869b",
        border_idle="#3c3836", header_idle="#a89984", header_focus="#1d2021",
        ansi_black="#1d2021", ansi_brightblack="#928374", ansi_white="#a89984", ansi_brightwhite="#ebdbb2",
    ),
    # Cinza puro: apenas preto, cinza e branco.
    "carbon": dict(
        geometria=dict(borda=1, canto=0, gap=4, tela=4, barra=36, pilula=28, fonte=11, pad=10, modulo_gap=4, relogio="direita", direita="minima", wallpaper=False),
        label="Carbon", light=False,
        bg_deep="#0d0d0d", bg="#151515", bg_alt="#1f1f1f", bg_hover="#2a2a2a",
        line="#242424", line2="#3a3a3a", select="#333333",
        fg="#c8c8c8", fg_bright="#f0f0f0", fg_soft="#b0b0b0", dim="#7a7a7a", comment="#828282", ln="#565656",
        secondary="#9a9a9a",
        on_bright="#0d0d0d", on_accent="#0d0d0d", focus="#d0d0d0", border="#5a5a5a",
        red="#b0b0b0", green="#a8a8a8", yellow="#c0c0c0", orange="#b8b8b8",
        blue="#c8c8c8", cyan="#b8b8b8", cyan2="#d8d8d8", purple="#a8a8a8",
        border_idle="#242424", header_idle="#9a9a9a", header_focus="#0d0d0d",
        ansi_black="#101010", ansi_brightblack="#828282", ansi_white="#c8c8c8", ansi_brightwhite="#f0f0f0",
    ),
    # Plan 9 / acme lavado: papel amarelo pálido, tag azul pálida, tinta preta e quase nada.
    # Vermelho só para executar/foco; verde só para referência. A forma também muda (estilo papel):
    # sem pílula, sem sombra, sem canto arredondado, gap mínimo e barra como linha de tag.
    "acme": dict(
        geometria=dict(borda=1, canto=0, gap=4, tela=4, barra=40, pilula=30, fonte=12, pad=10, modulo_gap=4, relogio="direita", direita="completa", wallpaper=True),
        label="Acme (papel)", light=True, estilo="papel",
        bg_deep="#f4f1dc", bg="#ffffea", bg_alt="#eaffff", bg_hover="#eeee9e",
        line="#d8d8b8", line2="#99994c", select="#eeee9e",
        fg="#222222", fg_bright="#000000", fg_soft="#444444", dim="#77775f", comment="#88886f", ln="#aaa98a",
        secondary="#66664f",
        on_bright="#ffffea", on_accent="#ffffea", focus="#aa0000", border="#b8b894",
        red="#aa0000", green="#006600", yellow="#99994c", orange="#aa4400",
        blue="#444488", cyan="#006666", cyan2="#337777", purple="#660066",
        border_idle="#d8d8b8", header_idle="#66664f", header_focus="#000000",
        ansi_black="#000000", ansi_brightblack="#77775f", ansi_white="#e8e8d0", ansi_brightwhite="#000000",
    ),
    # Capa: creme rosado, rosa antigo, sálvia e cacau. Claro, fofo e colorido sem virar neon.
    "capa": dict(
        geometria=dict(borda=2, canto=16, gap=10, tela=12, barra=46, pilula=34, fonte=12, pad=14, modulo_gap=8, relogio="centro", direita="completa", wallpaper=True),
        label="Capa (rosinha)", light=True,
        bg_deep="#e9ccbc", bg="#f3e2d6", bg_alt="#efd8c9", bg_hover="#e2bfa9",
        line="#c0a59b", line2="#a98a7e", select="#bccbb6",
        fg="#4d3e39", fg_bright="#382b27", fg_soft="#66534c", dim="#7a6157", comment="#7d6a61", ln="#a98a7e",
        secondary="#7a6157",
        on_bright="#f3e2d6", on_accent="#fff4ec", focus="#c06671", border="#a98a7e",
        red="#a84e5b", green="#5f7d6e", yellow="#a96a2f", orange="#cd8d52",
        blue="#52766e", cyan="#6e9184", cyan2="#90a69c", purple="#9a5a68",
        border_idle="#c0a59b", header_idle="#7a6157", header_focus="#382b27",
        ansi_black="#4d3e39", ansi_brightblack="#7a6157", ansi_white="#e9ccbc", ansi_brightwhite="#382b27",
    ),
}

ALIASES = {
    "tokyo": "tokyonight", "tokyo-night": "tokyonight", "tn": "tokyonight",
    "gruvbox-dark": "gruvbox", "gruv": "gruvbox",
    "hipopot(o)": "hipopoto", "hipo": "hipopoto",
    "light": "acme", "claro": "acme", "plan9": "acme", "papel": "acme",
    "rosinha": "capa", "capa-rosinha": "capa", "peach": "capa",
}
ALIASES.update({"preto": "void", "black": "void", "void-black": "void"})
PADRAO = "tokyonight"


def _arquivo() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "jdev" / "theme"


WALLPAPER = ("wallpaper", "wall", "auto")   # tema gerado a partir do wallpaper (jwall.py)


def _resolver(nome: str | None) -> str | None:
    n = (nome or "").strip().lower()
    n = ALIASES.get(n, n)
    if n in WALLPAPER:
        return "wallpaper"
    return n if n in THEMES else None


def escolhido() -> str:
    nome = _resolver(os.environ.get("JTHEME"))
    if nome:
        return nome
    try:
        nome = _resolver(_arquivo().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        nome = None
    return nome or PADRAO


# ══════════════════════════════════════════════════════════════════════════════
#  Fonte (a mesma em JTerm, JBar e JRun)
# ══════════════════════════════════════════════════════════════════════════════
# Ordem: JFONT=nome · ~/.config/jdev/font (uma linha) · primeira instalada desta lista.
# As variantes "Nerd Font" trazem os ícones do JFiles/JShell; sem elas o JTerm cai no ASCII/emoji.
FONTES = ["JetBrainsMono Nerd Font Mono", "JetBrainsMono Nerd Font", "JetBrainsMono NFM", "JetBrains Mono",
          "Iosevka Nerd Font Mono", "Iosevka Term", "Iosevka", "CommitMono Nerd Font Mono", "Commit Mono",
          "DejaVu Sans Mono", "Liberation Mono"]


def fonte_pedida() -> str | None:
    nome = (os.environ.get("JFONT") or "").strip()
    if not nome:
        try:
            base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
            nome = (Path(base) / "jdev" / "font").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            nome = ""
    return nome or None


def escolher_fonte(instaladas) -> str | None:
    """Primeira fonte da preferência que existe em `instaladas` (nomes de família do Tk)."""
    achadas = {f.lower(): f for f in instaladas}
    pedida = fonte_pedida()
    for nome in ([pedida] if pedida else []) + FONTES:
        if nome.lower() in achadas:
            return achadas[nome.lower()]
    return None


def _tema_wallpaper() -> dict | None:
    """Tema derivado do wallpaper sobre uma base escura (JTHEME_BASE, padrão void); None se não der."""
    try:
        import jcore.jwall as jwall
        base = THEMES.get((os.environ.get("JTHEME_BASE") or "void").strip().lower()) or THEMES["void"]
        t = jwall.gerar(base)
        return {**t, "label": "Wallpaper"} if t else None
    except Exception:
        return None


NOME = escolhido()
if NOME == "wallpaper":
    _gerado = _tema_wallpaper()
    if _gerado:
        THEMES["wallpaper"] = _gerado
    else:                      # sem imagem/Pillow: segue com o tema padrão em vez de quebrar
        NOME = PADRAO
T = THEMES[NOME]
LIGHT = bool(T["light"])

# ══════════════════════════════════════════════════════════════════════════════
#  Constantes públicas (os nomes que o resto do JDev importa)
# ══════════════════════════════════════════════════════════════════════════════
# fundos
DESK_BG = T["bg_deep"]       # fundo do JDesk; também é o "vazio" entre as pílulas da barra
PANE_BG = T["bg"]            # fundo dos painéis/terminais
PILL_BG = T["bg_alt"]        # fundo de cada pílula da JBar
PILL_HOVER = T["bg_hover"]
LINE = T["line"]
SELECT_BG = T["select"]

# textos
FG = T["fg"]
DIM = T["dim"]
DARK = T["on_bright"]        # texto sobre pílulas de cor viva (modo, divisão)
ON_ACCENT = T["on_accent"]   # texto sobre a cor de foco

# destaque
FOCUS = T["focus"]           # borda da janela focada (JWM) e workspace ativo (JBar)
BORDER = T["border"]         # borda das janelas sem foco
FLOAT = T.get("float", T["yellow"])          # janela flutuante
MODE = T["green"]            # modo resize ligado
BLUE, GREEN, YELLOW, RED = T["blue"], T["green"], T["yellow"], T["red"]
CYAN, PURPLE = T["cyan"], T["purple"]

# painéis do JDesk
BORDER_IDLE = T["border_idle"]
HEADER_FG_IDLE = T["header_idle"]
HEADER_FG_FOCUS = T["header_focus"]
ACCENTS = {"jfiles": BLUE, "jshell": GREEN, "jcode": PURPLE, "jclass": YELLOW}

# paleta ANSI do JTerm (nomes do pyte)
ANSI_BLACK_BG = T["ansi_black"]
ANSI_BLACK_FG = T["ansi_brightblack"]
COLOR_NAMES = {
    "black": ANSI_BLACK_BG, "red": T["red"], "green": T["green"], "brown": T["yellow"],
    "blue": T["blue"], "magenta": T["purple"], "cyan": T["cyan"], "white": T["ansi_white"],
    "brightblack": T["ansi_brightblack"], "brightred": T["red"], "brightgreen": T["green"],
    "brightbrown": T["yellow"], "brightyellow": T["yellow"], "brightblue": T["blue"],
    "brightmagenta": T["purple"], "brightcyan": T["cyan2"], "brightwhite": T["ansi_brightwhite"],
}

# forma do tema: "pilula" é o JDev moderno; "papel" é o acme lavado, seco e retangular.
ESTILO = T.get("estilo", "pilula")
PAPEL = ESTILO == "papel"

# Geometria do tema: o tema não troca só a cor, troca o corpo do ambiente.
# JBAR_FONT continua vencendo a fonte do tema para quem precisa travar a legibilidade.
GEOMETRIA = dict(T.get("geometria") or {})
BORDER_W = int(GEOMETRIA.get("borda", 2))          # grossura da borda das janelas
CORNER_R = int(GEOMETRIA.get("canto", 14))         # raio dos cantos (JBar e TPC)
GAP = int(GEOMETRIA.get("gap", 8))                 # espaço entre janelas
OUTER_GAP = int(GEOMETRIA.get("tela", GAP))        # espaço entre o mosaico e a borda do monitor
BAR_H = int(GEOMETRIA.get("barra", 44))            # faixa reservada para a JBar
PILL_H = int(GEOMETRIA.get("pilula", 34))          # altura das cápsulas da JBar
BAR_PAD = int(GEOMETRIA.get("pad", 12))            # respiro dentro de cada cápsula
BAR_GAP = int(GEOMETRIA.get("modulo_gap", 8))      # espaço entre módulos da JBar
BAR_CLOCK = str(GEOMETRIA.get("relogio", "centro"))       # "centro" ou "direita"
BAR_RIGHT = str(GEOMETRIA.get("direita", "completa"))     # "completa" ou "minima"
THEME_WALLPAPER = bool(GEOMETRIA.get("wallpaper", True))  # carbon: False, só fundo cinza
try:
    BAR_FONT = max(8, int(os.environ.get("JBAR_FONT") or GEOMETRIA.get("fonte", 12)))
except (TypeError, ValueError):
    BAR_FONT = int(GEOMETRIA.get("fonte", 12))


# ══════════════════════════════════════════════════════════════════════════════
#  Estilos do JCode (prompt_toolkit) gerados a partir do tema
# ══════════════════════════════════════════════════════════════════════════════
def estilo_jcode() -> dict:
    t = T
    if PAPEL:
        # No acme o código é tinta sobre papel: sem arco-íris, só comentário apagado e seleção amarela.
        return {
            "": f"{t['fg_bright']} bg:{t['bg']}",
            "background": f"bg:{t['bg']}",
            "header": f"{t['fg_bright']} bg:{t['bg_alt']}",
            "status": f"{t['fg_bright']} bg:{t['bg_alt']}",
            "status.error": f"{t['red']} bg:{t['bg_alt']}",
            "line-number": t["ln"],
            "line-number.current": f"{t['red']}",
            "line-number.separator": t["line"],
            "indent-guide": t["line"],
            "pygments.keyword": t["fg_bright"],
            "pygments.string": t["fg_bright"],
            "pygments.comment": f"{t['comment']} italic",
            "pygments.number": t["fg_bright"],
            "pygments.name": t["fg_bright"],
            "pygments.name.function": t["fg_bright"],
            "pygments.name.namespace": t["fg_bright"],
            "pygments.operator": t["fg_bright"],
            "pygments.decorator": t["fg_bright"],
            "pygments.name.decorator": t["fg_bright"],
            "outline": f"bg:{t['bg']}",
            "outline.header": f"{t['fg_bright']}",
            "outline.selected": f"{t['fg_bright']} bg:{t['select']}",
            "outline.item": t["fg_bright"],
            "outline.empty": t["comment"],
            "completion-menu": f"bg:{t['bg_alt']} {t['fg_bright']}",
            "completion-menu.completion": f"bg:{t['bg_alt']} {t['fg_bright']}",
            "completion-menu.completion.current": f"bg:{t['select']} {t['fg_bright']}",
            "completion-menu.meta.completion": f"bg:{t['bg_alt']} {t['comment']}",
        }
    return {
        "": f"{t['fg_bright']} bg:{t['bg']}",
        "background": f"bg:{t['bg']}",
        "header": f"{t['fg_bright']} bold bg:{t['line']}",
        "status": f"{t['fg_bright']} bg:{t['line']}",
        "status.error": f"{t['red']} bold bg:{t['line']}",
        "line-number": t["ln"],
        "line-number.current": f"{t['blue']} bold",
        "line-number.separator": t["line2"],
        "indent-guide": t["line2"],
        "pygments.keyword": t["purple"],
        "pygments.string": t["green"],
        "pygments.comment": t["comment"],
        "pygments.number": t["orange"],
        "pygments.name": t["fg_soft"],
        "pygments.name.function": t["blue"],
        "pygments.name.namespace": t["cyan"],
        "pygments.operator": t["cyan2"],
        "pygments.decorator": t["yellow"],
        "pygments.name.decorator": t["yellow"],
        "outline": f"bg:{t['bg_deep']}",
        "outline.header": f"{t['blue']} bold",
        "outline.selected": f"{t['yellow']} bold bg:{t['line']}",
        "outline.item": t["fg_bright"],
        "outline.empty": t["comment"],
        "completion-menu": f"bg:{t['line']} {t['fg_bright']}",
        "completion-menu.completion": f"bg:{t['line']} {t['fg_bright']}",
        "completion-menu.completion.current": f"bg:{t['blue']} {t['bg']} bold",
        "completion-menu.meta.completion": f"bg:{t['line']} {t['comment']}",
    }


def estilo_jcode_idle() -> dict:
    t = T
    return {"": f"bg:{t['bg']} {t['fg_bright']}", "titulo": f"{t['blue']} bold",
            "texto": t["fg_bright"], "dim": t["comment"]}


def estilo_jfiles() -> dict:
    t = T
    if PAPEL:
        return {
            "": f"{t['fg_bright']} bg:{t['bg']}",
            "header": f"bg:{t['bg_alt']} fg:{t['fg_bright']}",
            "path": f"bg:{t['bg_alt']} fg:{t['fg_bright']}",
            "border": f"fg:{t['line2']} bg:{t['bg']}",
            "selected": f"bg:{t['select']} fg:{t['fg_bright']}",
            "item": f"fg:{t['fg_bright']} bg:{t['bg']}",
            "preview": f"fg:{t['fg_bright']} bg:{t['bg']}",
            "empty": f"fg:{t['comment']} bg:{t['bg']} italic",
            "footer": f"bg:{t['bg_alt']} fg:{t['fg_bright']}",
            "status": f"bg:{t['bg_alt']} fg:{t['green']}",
            "prompt": f"bg:{t['red']} fg:{t['on_bright']}",
            "outline": f"bg:{t['bg']}",
            "outline.header": f"fg:{t['fg_bright']} bg:{t['bg']}",
            "outline.help": f"fg:{t['comment']} bg:{t['bg']}",
            "outline.selected": f"bg:{t['select']} fg:{t['fg_bright']}",
            "outline.item": f"fg:{t['fg_bright']} bg:{t['bg']}",
            "line-number.separator": f"fg:{t['line']} bg:{t['bg']}",
        }
    return {
        "": f"{t['fg_bright']} bg:{t['bg']}",
        "header": f"bg:{t['blue']} fg:{t['on_bright']} bold",
        "path": f"bg:{t['line']} fg:{t['fg_bright']} bold",
        "border": f"fg:{t['line2']} bg:{t['bg']}",
        "selected": f"bg:{t['line']} fg:{t['yellow']} bold",
        "item": f"fg:{t['fg_bright']} bg:{t['bg']}",
        "preview": f"fg:{t['fg_bright']} bg:{t['bg']}",
        "empty": f"fg:{t['comment']} bg:{t['bg']} italic",
        "footer": f"bg:{t['bg_deep']} fg:{t['fg_soft']} bold",
        "status": f"bg:{t['line']} fg:{t['green']} bold",
        "prompt": f"bg:{t['red']} fg:{t['on_bright']} bold",
        "outline": f"bg:{t['bg_deep']}",
        "outline.header": f"fg:{t['blue']} bg:{t['bg_deep']} bold",
        "outline.help": f"fg:{t['comment']} bg:{t['bg_deep']}",
        "outline.selected": f"bg:{t['line']} fg:{t['yellow']} bold",
        "outline.item": f"fg:{t['fg_bright']} bg:{t['bg_deep']}",
        "line-number.separator": f"fg:{t['line2']} bg:{t['bg']}",
    }


def estilo_jshell() -> dict:
    t = T
    if PAPEL:
        # JShell no papel: prompt vermelho de execução, resto tinta; ls sem festa de cores.
        return {
            "prompt": f"{t['red']}",
            "error": f"{t['red']}",
            "success": f"{t['green']}",
            "info": t["fg_bright"],
            "secondary": t["secondary"],
            "command": f"{t['fg_bright']}",
            "arg": t["fg_bright"],
            "auto-suggestion": t["dim"],
            "pill.cwd": f"bg:{t['bg_alt']} {t['fg_bright']}",
            "pill.git": f"bg:{t['bg_alt']} {t['fg_bright']}",
            "pill.gitdirty": f"bg:{t['select']} {t['fg_bright']}",
            "pill.err": f"bg:{t['red']} {t['on_bright']}",
            "pill.root": f"bg:{t['red']} {t['on_bright']}",
            "combo.full": f"bg:{t['green']} {t['on_bright']}",
            "combo.mid": f"bg:{t['select']} {t['fg_bright']}",
            "combo.low": f"bg:{t['red']} {t['on_bright']}",
            "hp.full": t["green"],
            "hp.mid": t["yellow"],
            "hp.low": t["red"],
            "hp.empty": t["line"],
            "rprompt": t["dim"],
            "continuation": t["dim"],
            "cmd.ok": f"{t['fg_bright']}",
            "cmd.bad": t["red"],
            "kw": f"{t['fg_bright']}",
            "str": t["fg_bright"],
            "var": t["fg_bright"],
            "op": t["fg_bright"],
            "flag": t["fg_bright"],
            "path": "underline",
            "comment": f"{t['dim']} italic",
            "dir": f"{t['green']} underline",
            "ls.dir": f"{t['green']} underline",
            "ls.exec": f"{t['red']} underline",
            "ls.link": f"{t['fg_bright']} italic",
            "ls.broken": f"{t['red']}",
            "ls.archive": t["fg_bright"],
            "ls.image": t["fg_bright"],
            "ls.media": t["fg_bright"],
            "ls.code": t["fg_bright"],
            "ls.doc": t["fg_bright"],
            "ls.config": t["fg_soft"],
            "ls.hidden": t["dim"],
            "ls.file": t["fg"],
        }
    return {
        "prompt": f"{t['cyan']} bold",
        "error": f"{t['red']} bold",
        "success": f"{t['green']} bold",
        "info": t["blue"],
        "secondary": t["secondary"],
        "command": f"{t['purple']} bold",
        "arg": t["yellow"],
        "auto-suggestion": t["dim"],
        # prompt "HUD": pílulas (sem setas) + barra de vida no canto direito
        "pill.cwd": f"bg:{t['line']} {t['blue']} bold",
        "pill.git": f"bg:{t['bg_alt']} {t['purple']}",
        "pill.gitdirty": f"bg:{t['bg_alt']} {t['yellow']}",
        "pill.err": f"bg:{t['red']} {t['on_bright']} bold",
        "pill.root": f"bg:{t['red']} {t['on_bright']} bold",
        "combo.full": f"bg:{t['green']} {t['on_bright']} bold",
        "combo.mid": f"bg:{t['yellow']} {t['on_bright']} bold",
        "combo.low": f"bg:{t['red']} {t['on_bright']} bold",
        "hp.full": t["green"],
        "hp.mid": t["yellow"],
        "hp.low": t["red"],
        "hp.empty": t["line2"],
        "rprompt": t["dim"],
        "continuation": t["dim"],
        # realce enquanto digita
        "cmd.ok": f"{t['green']} bold",
        "cmd.bad": t["red"],
        "kw": f"{t['purple']} bold",
        "str": t["yellow"],
        "var": t["cyan"],
        "op": t["purple"],
        "flag": t["blue"],
        "path": "underline",
        "comment": f"{t['dim']} italic",
        "dir": f"{t['blue']} bold",
        # ls colorido estilo eza
        "ls.dir": f"{t['blue']} bold",
        "ls.exec": f"{t['green']} bold",
        "ls.link": f"{t['cyan']} italic",
        "ls.broken": f"{t['red']} bold",
        "ls.archive": f"{t['orange']} bold",
        "ls.image": t["purple"],
        "ls.media": t["purple"],
        "ls.code": t["yellow"],
        "ls.doc": t["cyan"],
        "ls.config": t["fg_soft"],
        "ls.hidden": t["dim"],
        "ls.file": t["fg"],
    }


# ══════════════════════════════════════════════════════════════════════════════
#  Linha de comando
# ══════════════════════════════════════════════════════════════════════════════
def misturar(a: str, b: str, t: float) -> str:
    """Cor entre `a` e `b` (#rrggbb); t=0 -> a, t=1 -> b. Usada nas animações de borda do JWM."""
    t = max(0.0, min(1.0, t))
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ca, cb, strict=True))


def _bloco(hexcor: str) -> str:
    r, g, b = int(hexcor[1:3], 16), int(hexcor[3:5], 16), int(hexcor[5:7], 16)
    return f"\x1b[48;2;{r};{g};{b}m  \x1b[0m"


def _mostrar(nome: str) -> None:
    t = THEMES[nome]
    print(f"{t['label']}  ({nome}{', claro' if t['light'] else ''})")
    chaves = ("bg_deep", "bg", "bg_alt", "fg", "dim", "focus", "red", "green", "yellow", "blue", "cyan", "purple")
    print("  " + "".join(_bloco(t[k]) for k in chaves))
    print("  " + " ".join(chaves))


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _luz(h: str) -> float:
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contraste(a: str, b: str) -> float:
    la, lb = sorted((_luz(a), _luz(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# (cor do texto, cor do fundo, minimo, o que mede)
_CONTRASTES_ERRO = (
    ("fg", "bg", 6.0, "texto sobre o fundo"),
    ("on_accent", "focus", 3.5, "texto sobre a cor de foco"),
    ("on_bright", "green", 3.5, "texto sobre o verde do modo"),
)
_CONTRASTES_AVISO = (
    ("dim", "bg_alt", 2.5, "texto apagado sobre a pilula"),
    ("comment", "bg", 3.0, "comentarios sobre o fundo"),
)


def validar(nome: str | None = None) -> list[tuple[str, str, str]]:
    """Confere os temas. Devolve (nivel, tema, mensagem); nivel = ERRO ou AVISO."""
    ref = THEMES["tokyonight"]
    saida: list[tuple[str, str, str]] = []
    for n, t in THEMES.items():
        if nome and n != nome:
            continue
        for k in sorted(set(ref) - set(t)):
            saida.append(("ERRO", n, f"falta a chave '{k}'"))
        for k in sorted(set(t) - set(ref) - {"float", "estilo", "geometria"}):
            saida.append(("ERRO", n, f"chave desconhecida '{k}' (erro de digitacao?)"))
        invalido = False
        for k, v in t.items():
            if k in ("label", "light", "estilo", "geometria") or k not in ref:
                continue
            if not isinstance(v, str) or not _HEX.match(v):
                invalido = True
                dica = ""
                if isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F]{6}", v):
                    dica = " (falta o # no comeco)"
                elif isinstance(v, str) and re.fullmatch(r"#?[0-9a-fA-F]{3}", v):
                    dica = " (3 digitos nao valem: usar 6, ex.: #aabbcc)"
                saida.append(("ERRO", n, f"{k} = {v!r} nao e uma cor valida{dica}"))
        geo = t.get("geometria")
        if not isinstance(geo, dict):
            saida.append(("ERRO", n, "falta a geometria do tema"))
        else:
            for k in ("borda", "canto", "gap", "tela", "barra", "pilula", "fonte", "pad", "modulo_gap"):
                if not isinstance(geo.get(k), int) or geo[k] < 0:
                    saida.append(("ERRO", n, f"geometria.{k} precisa ser inteiro >= 0"))
            if isinstance(geo.get("barra"), int) and isinstance(geo.get("pilula"), int) and geo["pilula"] > geo["barra"]:
                saida.append(("ERRO", n, "geometria.pilula não pode passar de geometria.barra"))
            if geo.get("relogio") not in ("centro", "direita"):
                saida.append(("ERRO", n, "geometria.relogio precisa ser 'centro' ou 'direita'"))
            if geo.get("direita") not in ("completa", "minima"):
                saida.append(("ERRO", n, "geometria.direita precisa ser 'completa' ou 'minima'"))
            if not isinstance(geo.get("wallpaper"), bool):
                saida.append(("ERRO", n, "geometria.wallpaper precisa ser True ou False"))
        if invalido:
            continue
        for a, b, minimo, rotulo in _CONTRASTES_ERRO:
            if a in t and b in t:
                c = _contraste(t[a], t[b])
                if c < minimo:
                    saida.append(("ERRO", n, f"{rotulo}: contraste {c:.1f} (minimo {minimo}); ajustar {a} ou {b}"))
        for a, b, minimo, rotulo in _CONTRASTES_AVISO:
            if a in t and b in t:
                c = _contraste(t[a], t[b])
                if c < minimo:
                    saida.append(("AVISO", n, f"{rotulo}: contraste {c:.1f} (ideal {minimo}+)"))
    return saida


def _main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "list"
    if cmd in ("-h", "--help"):
        print(__doc__)
        return 0
    if cmd in ("list", "ls"):
        for nome, t in THEMES.items():
            marca = "*" if nome == NOME else " "
            print(f" {marca} {nome:<11} {t['label']}")
        print(f"\nfonte: {'JTHEME' if _resolver(os.environ.get('JTHEME')) else _arquivo()}")
        return 0
    if cmd == "set" and len(argv) == 2:
        nome = _resolver(argv[1])
        if not nome:
            print(f"tema desconhecido: {argv[1]}. Opções: {', '.join(THEMES)}", file=sys.stderr)
            return 2
        arq = _arquivo()
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text(nome + "\n", encoding="utf-8")
        print(f"tema '{nome}' gravado em {arq}.")
        print("Vale na próxima vez que o JWM/JDesk subir (saia e entre na sessão; Super+Shift+Q).")
        if os.environ.get("JTHEME"):
            print("Aviso: a variável JTHEME está definida e tem prioridade sobre o arquivo.")
        return 0
    if cmd == "check":
        alvo = _resolver(argv[1]) if len(argv) > 1 else None
        if len(argv) > 1 and not alvo:
            print(f"tema desconhecido: {argv[1]}", file=sys.stderr)
            return 2
        problemas = validar(alvo)
        for nivel, n, msg in problemas:
            print(f"{nivel:<5} {n}: {msg}")
        erros = sum(1 for p in problemas if p[0] == "ERRO")
        print(f"{erros} erro(s), {len(problemas) - erros} aviso(s) em {1 if alvo else len(THEMES)} tema(s)")
        return 1 if erros else 0
    if cmd == "show":
        for nome in ([_resolver(argv[1])] if len(argv) > 1 and _resolver(argv[1]) else THEMES):
            _mostrar(nome)
            print()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
