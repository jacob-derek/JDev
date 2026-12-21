#!/usr/bin/env python3
"""JSprites — editor de sprites no terminal, com prévia ao vivo.

Desenhe numa grade colorida, escolha cores de uma paleta (pico8 por padrão)
e exporte como matriz de cores hex em JSON ou Python. Sem dependências:
só a biblioteca padrão e um terminal com cor verdadeira e mouse (SGR).

Uso:
    JSprites.py [arquivo.json|arquivo.py] [-s 16x16] [--paleta pico8|gameboy] [--tema nome]

Teclas (também funciona com o mouse: esquerdo pinta, direito apaga,
do meio pega a cor, roda troca de cor, clique na paleta escolhe):
    setas mover · espaço/enter pintar · x apagar · f balde · i conta-gotas
    [ ] trocar cor · h cor em hex · p trocar paleta · r tamanho
    u desfazer · c limpar · T trocar tema do JDev · s salvar · e exportar · q sair

Segurança do trabalho: salva de forma atômica (nunca deixa arquivo pela
metade), pergunta antes de sobrescrever outro arquivo e, se o terminal
fechar ou o programa for derrubado com alterações, grava uma cópia em
<nome>.recuperado.json.
"""
from __future__ import annotations

import argparse
import codecs
import json
import os
import re
import select
import shutil
import stat
import sys
import tempfile
import traceback
from pathlib import Path

TAM_MAX = 64
TAM_PADRAO = (16, 16)
PALETA_MAX = 48
PAL_POR_LINHA = 17              # transparente + as 16 cores do pico8 cabem numa linha
LARGURA_SWATCH = 4
HISTORICO_MAX = 100
TAM_ARQUIVO_MAX = 5_000_000
PROMPT_MAX = 255
OX, OY = 2, 3                   # canto da grade na tela (coluna, linha), base 1


# A interface segue o jtheme.py do JDev (mesma escolha de tema do resto do
# ambiente: JTHEME, ~/.config/jdev/theme, ou --tema). Sem jtheme por perto,
# cai neste tema embutido, pra ferramenta continuar funcionando sozinha.
_TEMA_EMBUTIDO = {
    "fundo": "#1d2021", "painel": "#282828", "painel2": "#32302f",
    "borda": "#504945", "texto": "#ebdbb2", "suave": "#a89984",
    "fraco": "#7c6f64", "acento": "#fb4934", "vermelho": "#fb4934",
    "amarelo": "#fabd2f", "verde": "#b8bb26", "aqua": "#8ec07c",
    "sobre_acento": "#1d2021", "sobre_claro": "#1d2021",
    "xadrez1": "#32302f", "xadrez2": "#3c3836",
}
TEMA = dict(_TEMA_EMBUTIDO)
TEMA_NOME = "embutido"
_JTHEME = None
_JTHEME_TENTOU = False


def _importar_jtheme():
    """Acha o jtheme.py: ao lado do JSprites, na pasta pai, em $JDEV_DIR ou ~/JDev."""
    global _JTHEME, _JTHEME_TENTOU
    if _JTHEME_TENTOU:
        return _JTHEME
    _JTHEME_TENTOU = True
    aqui = Path(__file__).resolve().parent
    candidatos = [aqui / "jcore", aqui.parent / "jcore", Path.home() / "JDev" / "jcore"]
    if os.environ.get("JDEV_DIR"):
        candidatos.insert(0, Path(os.environ["JDEV_DIR"]).expanduser() / "jcore")
    for pasta in candidatos:
        if (pasta / "jtheme.py").is_file():
            if str(pasta) not in sys.path:
                sys.path.insert(0, str(pasta.parent))
            try:
                import jcore.jtheme as jtheme
                _JTHEME = jtheme
            except Exception:
                _JTHEME = None
            break
    return _JTHEME


def _mapear_tema(t: dict) -> dict:
    """Papéis de cor do jtheme -> papéis da interface do JSprites."""
    return {
        "fundo": t["bg_deep"], "painel": t["bg"], "painel2": t["bg_alt"],
        "borda": t["border_idle"], "texto": t["fg_bright"],
        "suave": t["secondary"], "fraco": t["dim"], "acento": t["focus"],
        "vermelho": t["red"], "amarelo": t["yellow"], "verde": t["green"],
        "aqua": t["cyan"], "sobre_acento": t["on_accent"],
        "sobre_claro": t["on_bright"],
        "xadrez1": t["bg_alt"], "xadrez2": t["bg_hover"],
    }


def aplicar_tema(nome: str | None = None) -> str:
    """Segue o tema do JDev (ou força `nome`). Devolve o nome aplicado.
    Levanta ValueError se pedirem um tema e o jtheme não estiver por perto."""
    global TEMA, TEMA_NOME
    jt = _importar_jtheme()
    if jt is None:
        if nome:
            raise ValueError("jtheme.py não encontrado (ponha o JSprites no JDev "
                             "ou defina JDEV_DIR)")
        return TEMA_NOME
    if nome:
        resolvido = jt.ALIASES.get(nome.strip().lower(), nome.strip().lower())
        if resolvido not in jt.THEMES:
            raise ValueError(f"tema desconhecido: {nome} "
                             f"(opções: {', '.join(jt.THEMES)})")
        TEMA, TEMA_NOME = _mapear_tema(jt.THEMES[resolvido]), resolvido
    else:
        TEMA, TEMA_NOME = _mapear_tema(jt.T), jt.NOME
    return TEMA_NOME


try:
    aplicar_tema()
except Exception:
    pass                                    # tema nunca pode impedir de desenhar

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _fg(cor: str) -> str:
    return "\x1b[38;2;%d;%d;%dm" % rgb(cor)


def _bg(cor: str) -> str:
    return "\x1b[48;2;%d;%d;%dm" % rgb(cor)


def _txt(texto, fg=None, bg=None, bold=False, dim=False) -> str:
    codigos = ("\x1b[1m" if bold else "") + ("\x1b[2m" if dim else "")
    if fg:
        codigos += _fg(fg)
    codigos += _bg(bg or TEMA["fundo"])
    return codigos + texto + "\x1b[0m" if codigos else texto


def _largura(txt: str) -> int:
    """Largura visível de um trecho já colorido."""
    return len(_ANSI_RE.sub("", txt))


def _cortar(txt: str, n: int) -> str:
    return txt if len(txt) <= n else txt[:max(0, n - 1)] + "…"

PALETAS = {
    "pico8": [
        "#000000", "#1d2b53", "#7e2553", "#008751",
        "#ab5236", "#5f574f", "#c2c3c7", "#fff1e8",
        "#ff004d", "#ffa300", "#ffec27", "#00e436",
        "#29adff", "#83769c", "#ff77a8", "#ffccaa",
    ],
    "gameboy": ["#0f380f", "#306230", "#8bac0f", "#9bbc0f"],
}

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def normalizar_hex(txt) -> str:
    """'#FFF', 'ff004d' → '#ffffff', '#ff004d'. Levanta ValueError se inválido."""
    if not isinstance(txt, str):
        raise ValueError(f"cor inválida: {txt!r} (use texto #rrggbb)")
    m = HEX_RE.match(txt.strip())
    if not m:
        raise ValueError(f"cor inválida: {txt!r} (use #rrggbb)")
    h = m.group(1).lower()
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return "#" + h


def rgb(cor: str):
    return int(cor[1:3], 16), int(cor[3:5], 16), int(cor[5:7], 16)


def contraste(bg):
    """Branco ou preto, o que ler melhor em cima de `bg`."""
    r, g, b = bg
    return (0, 0, 0) if (r * 299 + g * 587 + b * 114) / 1000 > 140 else (255, 255, 255)


def registrar_erro(texto: str):
    """Anota erros internos em ~/.cache/jsprites-erro.log (nunca levanta)."""
    try:
        log = Path(os.environ.get("JSPRITES_LOG") or Path.home() / ".cache" / "jsprites-erro.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > 500_000:
            log.unlink()
        with open(log, "a", encoding="utf-8") as f:
            f.write(texto.rstrip() + "\n---\n")
    except Exception:
        pass


def gravar_atomico(caminho: Path, texto: str):
    """Escreve num temporário e troca de nome: ou fica o arquivo novo inteiro,
    ou fica o antigo intacto. O temporário tem nome aleatório e é criado com
    O_EXCL (mkstemp), então um symlink plantado não é seguido; a permissão do
    arquivo antigo é mantida."""
    destino = Path(os.path.realpath(caminho))
    try:
        modo = stat.S_IMODE(destino.stat().st_mode)
    except OSError:
        mascara = os.umask(0)
        os.umask(mascara)
        modo = 0o666 & ~mascara
    fd, nome = tempfile.mkstemp(dir=destino.parent, prefix=f".{destino.name}.", suffix=".tmp")
    tmp = Path(nome)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        try:
            os.chmod(tmp, modo)
        except OSError:
            pass
        os.replace(tmp, destino)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


# ----------------------------------------------------------------- modelo --

class Sprite:
    """Grade de pixels: cada célula é None (transparente) ou '#rrggbb'."""

    def __init__(self, largura=16, altura=16, paleta=None):
        self._checar_tamanho(largura, altura)
        self.largura, self.altura = largura, altura
        self.pixels = [[None] * largura for _ in range(altura)]
        self.paleta = list(paleta if paleta is not None else PALETAS["pico8"])

    @staticmethod
    def _checar_tamanho(largura, altura):
        if not (1 <= largura <= TAM_MAX and 1 <= altura <= TAM_MAX):
            raise ValueError(f"tamanho deve ficar entre 1x1 e {TAM_MAX}x{TAM_MAX}")

    def dentro(self, x, y) -> bool:
        return 0 <= x < self.largura and 0 <= y < self.altura

    def cor_em(self, x, y):
        return self.pixels[y][x] if self.dentro(x, y) else None

    def pintar(self, x, y, cor) -> bool:
        """Pinta um quadradinho. Devolve True se algo mudou."""
        if not self.dentro(x, y):
            return False
        cor = None if cor is None else normalizar_hex(cor)
        mudou = self.pixels[y][x] != cor
        self.pixels[y][x] = cor
        return mudou

    def preencher(self, x, y, cor) -> int:
        """Balde de tinta (4 vizinhos). Devolve quantos quadradinhos mudaram."""
        if not self.dentro(x, y):
            return 0
        cor = None if cor is None else normalizar_hex(cor)
        alvo = self.pixels[y][x]
        if alvo == cor:
            return 0
        n, pilha = 0, [(x, y)]
        while pilha:
            px, py = pilha.pop()
            if not self.dentro(px, py) or self.pixels[py][px] != alvo:
                continue
            self.pixels[py][px] = cor
            n += 1
            pilha.extend(((px + 1, py), (px - 1, py), (px, py + 1), (px, py - 1)))
        return n

    def redimensionar(self, largura, altura):
        """Muda o tamanho mantendo o desenho a partir do canto de cima à esquerda."""
        self._checar_tamanho(largura, altura)
        novos = [[None] * largura for _ in range(altura)]
        for y in range(min(altura, self.altura)):
            for x in range(min(largura, self.largura)):
                novos[y][x] = self.pixels[y][x]
        self.pixels, self.largura, self.altura = novos, largura, altura

    def limpar(self):
        self.pixels = [[None] * self.largura for _ in range(self.altura)]

    def copiar_pixels(self):
        return [linha[:] for linha in self.pixels]

    def restaurar(self, pixels):
        if not pixels or not pixels[0]:
            raise ValueError("snapshot vazio")
        self.pixels = [linha[:] for linha in pixels]
        self.altura, self.largura = len(pixels), len(pixels[0])

    # -- (de)serialização --
    def para_dict(self) -> dict:
        return {"largura": self.largura, "altura": self.altura,
                "paleta": list(self.paleta), "pixels": self.copiar_pixels()}

    @classmethod
    def de_dict(cls, d) -> "Sprite":
        if not isinstance(d, dict) or not isinstance(d.get("pixels"), list) or not d["pixels"]:
            raise ValueError("arquivo sem a matriz 'pixels'")
        linhas = d["pixels"]
        largura = len(linhas[0]) if isinstance(linhas[0], list) else 0
        if largura == 0 or any(not isinstance(l, list) or len(l) != largura for l in linhas):
            raise ValueError("as linhas de 'pixels' precisam ter o mesmo tamanho")
        paleta = d.get("paleta")
        if paleta is not None and not isinstance(paleta, list):
            raise ValueError("'paleta' precisa ser uma lista de cores")
        unicas = list(dict.fromkeys(normalizar_hex(c) for c in (paleta or [])))[:PALETA_MAX]
        spr = cls(largura, len(linhas), unicas or None)
        for y, linha in enumerate(linhas):
            for x, cor in enumerate(linha):
                spr.pixels[y][x] = None if cor is None else normalizar_hex(cor)
        return spr

    def exportar_json(self) -> str:
        linhas = ",\n".join("    " + json.dumps(l) for l in self.pixels)
        return ('{\n  "largura": %d,\n  "altura": %d,\n  "paleta": %s,\n'
                '  "pixels": [\n%s\n  ]\n}\n'
                % (self.largura, self.altura, json.dumps(self.paleta), linhas))

    def exportar_python(self) -> str:
        linhas = "\n".join("    %r," % (l,) for l in self.pixels)
        return ("# Gerado pelo JSprites. None = transparente.\n"
                "LARGURA = %d\nALTURA = %d\nPALETA = %r\nPIXELS = [\n%s\n]\n"
                % (self.largura, self.altura, self.paleta, linhas))


def carregar(caminho: Path) -> Sprite:
    """Lê um .json (ou um .py gerado pelo JSprites). Qualquer problema vira ValueError/OSError."""
    caminho = Path(caminho)
    if caminho.stat().st_size > TAM_ARQUIVO_MAX:
        raise ValueError("arquivo grande demais para ser um sprite")
    texto = caminho.read_text(encoding="utf-8")
    try:
        if caminho.suffix.lower() == ".py":
            import ast
            ns: dict = {}
            # só atribuições de literais; ast.literal_eval nunca executa código
            for no in ast.parse(texto).body:
                if isinstance(no, ast.Assign) and isinstance(no.targets[0], ast.Name):
                    try:
                        ns[no.targets[0].id] = ast.literal_eval(no.value)
                    except ValueError:
                        pass
            dados = {"pixels": ns.get("PIXELS"), "paleta": ns.get("PALETA")}
        else:
            dados = json.loads(texto)
        return Sprite.de_dict(dados)
    except (SyntaxError, RecursionError, MemoryError, TypeError) as erro:
        raise ValueError(f"arquivo ilegível ({type(erro).__name__})") from erro


# ---------------------------------------------------------------- entrada --

MOUSE_RE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
MOUSE_PARCIAL_RE = re.compile(r"\x1b\[<[0-9;]*")
CSI_RE = re.compile(r"\x1b\[([0-9;:?<=>]*)([ -/]*)([@-~])")
CSI_PARCIAL_RE = re.compile(r"\x1b\[[0-9;:?<=>]*[ -/]*")
SETAS = {"A": "cima", "B": "baixo", "C": "dir", "D": "esq"}
INI_COLA, FIM_COLA = "\x1b[200~", "\x1b[201~"
COLA_MAX = 10_000
BUF_MAX = 4096
ESC_ESPERA = 0.05        # s até um ESC solto contar como a tecla Esc
SEQ_ESPERA = 1.0         # s até desistir de uma sequência cortada


class Decodificador:
    """Bytes do terminal → eventos ('tecla', nome), ('mouse', botao, x, y, acao)
    ou ('colar', texto). Guarda sequências cortadas entre duas leituras e
    ignora o que não conhece (Home, F5, Delete, foco...) em vez de virar tecla."""

    def __init__(self):
        self._dec = codecs.getincrementaldecoder("utf-8")(errors="ignore")
        self._buf = ""
        self._colando = False
        self._colado: list = []
        self._colado_n = 0

    @property
    def pendente(self) -> bool:
        return bool(self._buf)

    def feed(self, dados: bytes) -> list:
        self._buf += self._dec.decode(dados)
        ev = self._consumir()                   # primeiro processa o lote inteiro...
        if len(self._buf) > BUF_MAX and not self._colando:
            self._buf = ""                      # ...e só descarta o resto sem fim
        return ev

    def vazar(self, ocioso: float = float("inf")) -> list:
        """`ocioso` = segundos sem chegar byte nenhum. Um ESC solto vira a tecla Esc
        depois de ESC_ESPERA; sequência cortada só é descartada depois de SEQ_ESPERA
        (conexões lentas podem demorar entre os pedaços)."""
        if self._buf == "\x1b" and ocioso >= ESC_ESPERA:
            self._buf = ""
            return [("tecla", "esc")]
        if self._buf and ocioso >= SEQ_ESPERA:
            self._buf = ""
        return []

    def _guardar_cola(self, texto: str):
        """Guarda no máximo COLA_MAX caracteres de uma colagem; o resto é jogado fora."""
        sobra = COLA_MAX - self._colado_n
        if sobra > 0 and texto:
            parte = texto[:sobra]
            self._colado.append(parte)
            self._colado_n += len(parte)

    def _consumir(self) -> list:
        t, i, ev = self._buf, 0, []
        while i < len(t):
            if self._colando:
                fim = t.find(FIM_COLA, i)
                if fim < 0:
                    corte = max(i, len(t) - (len(FIM_COLA) - 1))
                    self._guardar_cola(t[i:corte])
                    i = corte
                    break
                self._guardar_cola(t[i:fim])
                ev.append(("colar", "".join(self._colado)))
                self._colado, self._colando, self._colado_n = [], False, 0
                i = fim + len(FIM_COLA)
                continue
            c = t[i]
            if c == "\x1b":
                resto = t[i:]
                if resto == "\x1b":
                    break                                   # talvez venha mais
                if resto[1] == "\x1b":                      # Esc seguido de Esc
                    ev.append(("tecla", "esc"))
                    i += 1
                    continue
                m = MOUSE_RE.match(t, i)
                if m:
                    ev.extend(self._mouse(int(m[1]), int(m[2]), int(m[3]), m[4]))
                    i = m.end()
                    continue
                if MOUSE_PARCIAL_RE.fullmatch(resto):
                    break
                if resto.startswith("\x1b[M"):              # mouse antigo (X10): 3 bytes
                    if len(resto) < 6:
                        break
                    i += 6
                    continue
                if resto.startswith("\x1b["):
                    m = CSI_RE.match(t, i)
                    if m:
                        if m[0] == INI_COLA:
                            self._colando = True
                        elif m[3] in SETAS and not m[2]:
                            ev.append(("tecla", SETAS[m[3]]))
                        i = m.end()
                        continue
                    if CSI_PARCIAL_RE.fullmatch(resto):
                        break
                    i += 2                                  # lixo
                    continue
                if resto[1] == "O":                         # SS3: setas em alguns terminais
                    if len(resto) < 3:
                        break
                    if resto[2] in SETAS:
                        ev.append(("tecla", SETAS[resto[2]]))
                    i += 3
                    continue
                i += 2                                      # Alt+tecla: ignora
                continue
            if c in "\r\n":
                ev.append(("tecla", "enter"))
            elif c in "\x7f\x08":
                ev.append(("tecla", "backspace"))
            elif c == "\t":
                ev.append(("tecla", "tab"))
            elif c == "\x03":
                ev.append(("tecla", "ctrl-c"))
            elif c >= " ":
                ev.append(("tecla", c))
            i += 1
        self._buf = t[i:]
        return ev

    @staticmethod
    def _mouse(b, x, y, fim):
        if b & 64:
            return [("mouse", "roda_cima" if b & 3 == 0 else "roda_baixo", x, y, "press")]
        if b & 3 == 3:                                      # movimento sem botão
            return []
        botao = ("esq", "meio", "dir")[b & 3]
        acao = "release" if fim == "m" else ("drag" if b & 32 else "press")
        return [("mouse", botao, x, y, acao)]


def interpretar(dados: bytes) -> list:
    """Atalho sem estado: decodifica um bloco completo de bytes."""
    d = Decodificador()
    return d.feed(dados) + d.vazar()


# ----------------------------------------------------------------- editor --

AJUDA_LINHAS = (
    (("setas", "mover"), ("espaço", "pinta"), ("x", "apaga"), ("f", "balde"),
     ("i", "conta-gotas"), ("[ ]", "cor")),
    (("h", "hex"), ("p", "paleta"), ("r", "tam"), ("u", "desfaz"),
     ("c", "limpa"), ("s", "salva"), ("e", "exporta"), ("q", "sai")),
)
AJUDA_CURTA = (
    (("setas", "move"), ("␣", "pinta"), ("x", "apaga"), ("f", "balde"),
     ("i", "pega"), ("[]", "cor"), ("h", "hex")),
    (("p", "paleta"), ("r", "tam"), ("c", "limpa"), ("u", "desfaz"),
     ("s", "salva"), ("e", "exporta"), ("q", "sai")),
)


def _linha(x0, y0, x1, y1):
    """Células de (x0,y0) até (x1,y1) (Bresenham), inclusive as duas pontas."""
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    erro = dx + dy
    while True:
        yield x0, y0
        if (x0, y0) == (x1, y1):
            return
        e2 = 2 * erro
        if e2 >= dy:
            erro += dy
            x0 += sx
        if e2 <= dx:
            erro += dx
            y0 += sy


class Editor:
    """Estado e comportamento do editor, separados do terminal para dar pra testar."""

    def __init__(self, sprite: Sprite, caminho=None, tela=(80, 24)):
        self.sprite = sprite
        self.caminho = Path(caminho) if caminho else None
        self.tela = tela
        self.cx = self.cy = 0
        self.sel = min(8, len(self.entradas()) - 1)
        self.modo = "lapis"
        self.preset = "pico8"
        self.tema = TEMA_NOME
        self.msg = "pronto — desenhe!"
        self.sujo = False
        self.historia: list = []
        self.prompt = None
        self.sair = False
        self._aviso_saida = False
        self._arrastando = None
        self._ult = None
        self._grade_anterior = None

    # -- paleta --
    def entradas(self):
        """Índice 0 é sempre 'transparente'."""
        return [None] + self.sprite.paleta

    def cor_atual(self):
        return self.entradas()[self.sel]

    def _trocar_cor(self, passo):
        self.sel = (self.sel + passo) % len(self.entradas())
        self.msg = "cor: " + (self.cor_atual() or "transparente")

    def _layout(self):
        """Posições na tela (base 1): bloco centralizado, canvas emoldurado,
        paleta embaixo e painéis laterais quando sobra largura."""
        cols, _linhas = self.tela
        n = len(self.entradas())
        linhas_pal = -(-n // PAL_POR_LINHA)
        canvas_w = 2 * self.sprite.largura + 2
        pal_w = LARGURA_SWATCH * min(n, PAL_POR_LINHA)
        minimo = max(canvas_w, pal_w)
        bloco = min(max(minimo, cols - 2), max(minimo, 104))
        bx = max(1, (cols - bloco) // 2 + 1)
        canvas_x = bx + (bloco - canvas_w) // 2
        return {
            "bloco": bloco, "bx": bx,
            "canvas_x": canvas_x, "canvas_w": canvas_w,
            "grid_x": canvas_x + 1, "grid_y": 3,
            "pal_x": bx + (bloco - pal_w) // 2, "pal_w": pal_w,
            "pal_y": 3 + self.sprite.altura + 1, "linhas_pal": linhas_pal,
            "paineis": canvas_x - 19 >= bx
                       and canvas_x + canvas_w + 19 <= bx + bloco,
        }

    def espaco_necessario(self, largura=None, altura=None):
        """(colunas, linhas) mínimas da tela para mostrar tudo."""
        larg = largura or self.sprite.largura
        alt = altura or self.sprite.altura
        n = len(self.entradas())
        linhas_pal = -(-n // PAL_POR_LINHA)
        cols = max(2 * larg + 2, LARGURA_SWATCH * min(n, PAL_POR_LINHA)) + 2
        return cols, alt + 2 * linhas_pal + 6

    def _geometria_paleta(self):
        lay = self._layout()
        return lay["pal_y"], lay["linhas_pal"]

    def _paleta_em(self, mx, my):
        lay = self._layout()
        r = my - lay["pal_y"]
        if r < 0 or r >= lay["linhas_pal"] * 2:
            return None
        if mx < lay["pal_x"] or mx >= lay["pal_x"] + lay["pal_w"]:
            return None
        col = (mx - lay["pal_x"]) // LARGURA_SWATCH
        k = (r // 2) * PAL_POR_LINHA + col
        return k if k < len(self.entradas()) else None

    def _grade_em(self, mx, my):
        lay = self._layout()
        x = (mx - lay["grid_x"]) // 2
        y = my - lay["grid_y"]
        if mx < lay["grid_x"]:
            return None
        return (x, y) if self.sprite.dentro(x, y) else None

    # -- edição --
    def _snapshot(self):
        self.historia.append(self.sprite.copiar_pixels())
        del self.historia[:-HISTORICO_MAX]

    def desfazer(self):
        if not self.historia:
            self.msg = "nada pra desfazer"
            return
        self.sprite.restaurar(self.historia.pop())
        self.cx = min(self.cx, self.sprite.largura - 1)
        self.cy = min(self.cy, self.sprite.altura - 1)
        self.sujo = True
        self.msg = "desfeito"

    def _pintar(self, x, y, cor):
        if self.sprite.pintar(x, y, cor):
            self.sujo = True

    def _balde(self, x, y):
        n = self.sprite.preencher(x, y, self.cor_atual())
        if n:
            self.sujo = True
        self.msg = f"balde: {n} quadradinhos"

    def _pegar_cor(self, x, y):
        cor = self.sprite.cor_em(x, y)
        if cor is not None and cor not in self.sprite.paleta:
            if len(self.sprite.paleta) >= PALETA_MAX:
                self.msg = "paleta cheia"
                return
            self.sprite.paleta.append(cor)
        self.sel = 0 if cor is None else self.entradas().index(cor)
        self.msg = "pegou " + (cor or "transparente")

    def _acao_celula(self, x, y):
        """Espaço/enter/clique esquerdo na célula, conforme o modo."""
        self._snapshot()
        if self.modo == "balde":
            self._balde(x, y)
        else:
            self._pintar(x, y, self.cor_atual())

    # -- arquivos --
    @staticmethod
    def _com_extensao(caminho: Path) -> Path:
        if caminho.suffix.lower() in (".json", ".py"):
            return caminho
        return caminho.with_name(caminho.name + ".json")

    def salvar(self, caminho=None):
        """Salva o arquivo de trabalho (pergunta o nome se ainda não tem)."""
        if caminho is None and self.caminho is None:
            self._pedir("salvar como", "sprite.json", self.salvar)
            return
        self._escrever(Path(caminho).expanduser() if caminho else self.caminho, trabalho=True)

    def _exportar(self, nome):
        self._escrever(Path(nome).expanduser(), trabalho=False)

    def _escrever(self, caminho: Path, trabalho: bool):
        if not str(caminho).strip():
            self.msg = "nome vazio"
            return
        if caminho.is_dir():
            self.msg = f"{caminho} é uma pasta — digite um nome de arquivo"
            return
        caminho = self._com_extensao(caminho)
        if caminho.is_dir():
            self.msg = f"{caminho} é uma pasta"
            return
        if caminho == self.caminho:
            trabalho = True
        elif caminho.exists():
            self._pedir(f"{caminho.name} já existe. sobrescrever? (s/n)", "n",
                        lambda t: self._gravar(caminho, trabalho)
                        if t.strip().lower().startswith("s") else self._cancelar())
            return
        self._gravar(caminho, trabalho)

    def _cancelar(self):
        self.msg = "não sobrescrevi nada"

    def _gravar(self, caminho: Path, trabalho: bool):
        try:
            texto = (self.sprite.exportar_python() if caminho.suffix.lower() == ".py"
                     else self.sprite.exportar_json())
            gravar_atomico(caminho, texto)
        except OSError as erro:
            self.msg = f"erro ao salvar: {erro.strerror or erro}"
            return
        if trabalho:
            self.caminho, self.sujo = caminho, False
            self.msg = f"salvo em {caminho}"
        else:
            self.msg = f"exportado para {caminho}"

    @staticmethod
    def _nome_livre(c: Path) -> Path:
        """Nunca sobrescreve uma recuperação anterior: x.recuperado-2.json, -3..."""
        if not c.exists():
            return c
        base = c.name[:-len(c.suffix)] if c.suffix else c.name
        for n in range(2, 1000):
            novo = c.with_name(f"{base}-{n}{c.suffix}")
            if not novo.exists():
                return novo
        return c

    def salvar_emergencia(self):
        """Cópia de segurança quando o programa vai morrer com alterações. Devolve o caminho."""
        if not self.sujo:
            return None
        candidatos = []
        if self.caminho:
            candidatos.append(self.caminho.with_name(self.caminho.stem + ".recuperado.json"))
        candidatos += [Path.home() / "jsprites-recuperado.json",
                       Path(tempfile.gettempdir()) / "jsprites-recuperado.json"]
        for c in candidatos:
            try:
                c = self._nome_livre(c)
                gravar_atomico(c, self.sprite.exportar_json())
                return c
            except OSError:
                continue
        return None

    # -- prompts de uma linha --
    def _pedir(self, rotulo, texto, ao_confirmar):
        self.prompt = {"rotulo": rotulo, "texto": texto, "ao_confirmar": ao_confirmar,
                       "novo": True}   # 1ª tecla digitada substitui o texto sugerido

    def _tamanho(self, txt):
        partes = [p for p in re.split(r"[x×,\s]+", txt.strip().lower()) if p]
        try:
            largura, altura = (int(p) for p in partes)
            Sprite._checar_tamanho(largura, altura)
        except ValueError:
            self.msg = f"use LxA entre 1x1 e {TAM_MAX}x{TAM_MAX} (ex: 16x16)"
            return
        cols, linhas = self.tela
        precisa_c, precisa_l = self.espaco_necessario(largura, altura)
        if precisa_c > cols or precisa_l > linhas:
            self.msg = f"{largura}x{altura} não cabe nesta tela ({cols}x{linhas})"
            return
        self._snapshot()
        self.sprite.redimensionar(largura, altura)
        self.cx, self.cy = min(self.cx, largura - 1), min(self.cy, altura - 1)
        self.sujo = True
        self.msg = f"tamanho: {largura}x{altura}"

    def _hex(self, txt):
        try:
            cor = normalizar_hex(txt)
        except ValueError as erro:
            self.msg = str(erro)
            return
        if cor not in self.sprite.paleta:
            if len(self.sprite.paleta) >= PALETA_MAX:
                self.msg = "paleta cheia"
                return
            self.sprite.paleta.append(cor)
        self.sel = self.entradas().index(cor)
        self.msg = "cor: " + cor

    def _proximo_tema(self):
        """T: cicla os temas do jtheme sem sair do editor."""
        jt = _importar_jtheme()
        if jt is None:
            self.msg = "jtheme.py não encontrado"
            return
        nomes = list(jt.THEMES)
        atual = nomes.index(TEMA_NOME) if TEMA_NOME in nomes else -1
        proximo = nomes[(atual + 1) % len(nomes)]
        aplicar_tema(proximo)
        self.tema = proximo
        self.msg = f"tema: {proximo} ({jt.THEMES[proximo]['label']})"

    def _proxima_paleta(self):
        """Troca o preset mantendo as cores extras que você adicionou."""
        antes = self.cor_atual()
        nomes = list(PALETAS)
        todas = {c for p in PALETAS.values() for c in p}
        extras = [c for c in self.sprite.paleta if c not in todas]
        self.preset = nomes[(nomes.index(self.preset) + 1) % len(nomes)]
        self.sprite.paleta = (list(PALETAS[self.preset]) + extras)[:PALETA_MAX]
        ent = self.entradas()
        self.sel = ent.index(antes) if antes in ent else min(self.sel, len(ent) - 1)
        self.msg = f"paleta: {self.preset}" + (f" (+{len(extras)} suas)" if extras else "")

    def _tratar_prompt(self, ev):
        p = self.prompt
        if ev[0] == "colar":
            limpo = "".join(ch for ch in ev[1] if ch >= " " and ch != "\x7f")
            base = "" if p.get("novo") else p["texto"]
            p["novo"] = False
            p["texto"] = (base + limpo)[:PROMPT_MAX]
            return
        if ev[0] != "tecla":
            return
        nome = ev[1]
        if nome == "enter":
            self.prompt = None
            p["ao_confirmar"](p["texto"])
        elif nome in ("esc", "ctrl-c"):
            self.prompt = None
            self.msg = "cancelado"
        elif nome == "backspace":
            p["novo"] = False
            p["texto"] = p["texto"][:-1]
        elif len(nome) == 1:
            if p.get("novo"):
                p["texto"], p["novo"] = "", False
            if len(p["texto"]) < PROMPT_MAX:
                p["texto"] += nome

    # -- eventos --
    def tratar(self, ev):
        if self.prompt is not None:
            self._tratar_prompt(ev)
        elif ev[0] == "tecla":
            self._tecla(ev[1])
        elif ev[0] == "mouse":
            self._mouse(*ev[1:])
        # ("colar", ...) fora de um prompt é ignorado: texto colado nunca vira atalho

    def tratar_seguro(self, ev):
        """Um bug num atalho não pode derrubar a sessão nem perder o desenho."""
        try:
            self.tratar(ev)
        except Exception:
            registrar_erro(traceback.format_exc())
            self.prompt, self._arrastando = None, None
            self.msg = "erro interno (o desenho está salvo na memória) — veja jsprites-erro.log"

    def _tecla(self, nome):
        s = self.sprite
        if len(nome) == 1 and nome.isalpha() and nome != "T":
            nome = nome.lower()             # Shift/CapsLock: Q, S, X... valem como q, s, x...
        if nome not in ("q", "esc", "ctrl-c"):
            self._aviso_saida = False
        if nome in ("cima", "baixo", "esq", "dir"):
            dx, dy = {"cima": (0, -1), "baixo": (0, 1), "esq": (-1, 0), "dir": (1, 0)}[nome]
            self.cx = max(0, min(s.largura - 1, self.cx + dx))
            self.cy = max(0, min(s.altura - 1, self.cy + dy))
        elif nome in (" ", "enter"):
            self._acao_celula(self.cx, self.cy)
        elif nome == "x":
            self._snapshot()
            self._pintar(self.cx, self.cy, None)
        elif nome == "]" or nome == "tab":
            self._trocar_cor(1)
        elif nome == "[":
            self._trocar_cor(-1)
        elif nome == "i":
            self._pegar_cor(self.cx, self.cy)
        elif nome == "f":
            self.modo = "lapis" if self.modo == "balde" else "balde"
            self.msg = f"modo: {self.modo}"
        elif nome == "u":
            self.desfazer()
        elif nome == "c":
            self._snapshot()
            s.limpar()
            self.sujo = True
            self.msg = "tudo limpo (u desfaz)"
        elif nome == "r":
            self._pedir("tamanho LxA", f"{s.largura}x{s.altura}", self._tamanho)
        elif nome == "h":
            self._pedir("cor hex", "#", self._hex)
        elif nome == "p":
            self._proxima_paleta()
        elif nome == "T":
            self._proximo_tema()
        elif nome == "s":
            self.salvar()
        elif nome == "e":
            self._pedir("exportar para (.json ou .py)",
                        str(self.caminho or "sprite.json"), self._exportar)
        elif nome in ("q", "esc", "ctrl-c"):
            if self.sujo and not self._aviso_saida:
                self._aviso_saida = True
                self.msg = "tem alteração sem salvar — q de novo sai mesmo, s salva"
            else:
                self.sair = True

    def _mouse(self, botao, mx, my, acao):
        if botao.startswith("roda"):
            self._trocar_cor(-1 if botao == "roda_cima" else 1)
            return
        if acao == "release":
            self._arrastando = self._ult = None
            return
        if acao == "press":
            self._arrastando = None             # um release perdido não deixa pincel preso
            k = self._paleta_em(mx, my)
            if k is not None and botao == "esq":
                self.sel = k
                self.msg = "cor: " + (self.cor_atual() or "transparente")
                return
        celula = self._grade_em(mx, my)
        if celula is None:
            return
        x, y = celula
        self.cx, self.cy = x, y
        if acao == "press":
            if botao == "meio":
                self._pegar_cor(x, y)
            elif botao == "esq":
                self._acao_celula(x, y)
                self._arrastando = "esq" if self.modo == "lapis" else None
                self._ult = (x, y)
            elif botao == "dir":
                self._snapshot()
                self._pintar(x, y, None)
                self._arrastando = "dir"
                self._ult = (x, y)
        elif acao == "drag" and self._arrastando == botao:
            cor = self.cor_atual() if botao == "esq" else None
            x0, y0 = self._ult or (x, y)
            for px, py in _linha(x0, y0, x, y):      # arrasto rápido não deixa buracos
                self._pintar(px, py, cor)
            self._ult = (x, y)

    # -- desenho --
    def desenhar(self) -> str:
        s = self.sprite
        cols, linhas = self.tela
        t = TEMA
        segmentos: dict = {}

        def put(y, x, txt):
            if 1 <= y <= linhas and 1 <= x <= cols and txt:
                segmentos.setdefault(y, []).append((x, txt))

        def compor():
            # grade de células (caractere, códigos): o último segmento vence,
            # então fundo de painel/cabeçalho pode ser pintado antes do texto
            fundo = rgb(t["fundo"])
            grade = [[(" ", (None, fundo, False, False))] * cols
                     for _ in range(linhas)]
            for y, segs in segmentos.items():
                for x, txt in segs:
                    fg = bg = None
                    bold = dim = False
                    i, cx = 0, x
                    while i < len(txt):
                        m = _ANSI_RE.match(txt, i)
                        if m:
                            nums = [int(n) if n else 0 for n in
                                    m.group()[2:-1].split(";")] or [0]
                            j = 0
                            while j < len(nums):
                                n = nums[j]
                                if n == 0:
                                    fg = bg = None
                                    bold = dim = False
                                elif n == 1:
                                    bold = True
                                elif n == 2:
                                    dim = True
                                elif n == 22:
                                    bold = dim = False
                                elif n == 39:
                                    fg = None
                                elif n == 49:
                                    bg = None
                                elif n in (38, 48) and nums[j + 1:j + 2] == [2]:
                                    cor = tuple(nums[j + 2:j + 5])
                                    if n == 38:
                                        fg = cor
                                    else:
                                        bg = cor
                                    j += 4
                                j += 1
                            i = m.end()
                            continue
                        if 1 <= cx <= cols:
                            grade[y - 1][cx - 1] = (txt[i], (fg, bg or fundo,
                                                             bold, dim))
                        cx += 1
                        i += 1
            # só redesenha as linhas que mudaram desde o quadro anterior
            anterior = self._grade_anterior
            self._grade_anterior = [linha[:] for linha in grade]
            if anterior is not None and (len(anterior) != linhas
                                         or len(anterior[0]) != cols):
                anterior = None
            out = ["\x1b[?25l"]
            for y in range(linhas):
                if anterior is not None and anterior[y] == grade[y]:
                    continue
                linha = ""
                atual = (None, None, False, False)
                for char, estilo in grade[y]:
                    if estilo != atual:
                        fg, bg, bold, dim = estilo
                        if (bold, dim) != atual[2:]:
                            linha += "\x1b[22m"
                            if bold:
                                linha += "\x1b[1m"
                            if dim:
                                linha += "\x1b[2m"
                        if fg != atual[0]:
                            linha += ("\x1b[38;2;%d;%d;%dm" % fg) if fg else "\x1b[39m"
                        if bg != atual[1]:
                            linha += "\x1b[48;2;%d;%d;%dm" % bg
                        atual = estilo
                    linha += char
                out.append(f"\x1b[{y + 1};1H\x1b[0m{linha}\x1b[0m")
            return "".join(out)

        def caixa(x, y, w, h, titulo="", fundo=None):
            if w < 2 or h < 2:
                return
            if titulo:
                rotulo = f" {titulo} "
                topo = (_txt("╭─", t["borda"]) + _txt(rotulo, t["suave"], bold=True)
                        + _txt("─" * max(0, w - 3 - len(rotulo)) + "╮", t["borda"]))
            else:
                topo = _txt("╭" + "─" * (w - 2) + "╮", t["borda"])
            put(y, x, topo)
            if fundo:
                for yy in range(y + 1, y + h - 1):
                    put(yy, x + 1, _txt(" " * (w - 2), bg=fundo))
            for yy in range(y + 1, y + h - 1):
                put(yy, x, _txt("│", t["borda"]))
                put(yy, x + w - 1, _txt("│", t["borda"]))
            put(y + h - 1, x, _txt("╰" + "─" * (w - 2) + "╯", t["borda"]))

        precisa_c, precisa_l = self.espaco_necessario()
        if cols < precisa_c or linhas < precisa_l:
            w = min(cols - 2, 46)
            x = max(1, (cols - w) // 2 + 1)
            y = max(1, (linhas - 5) // 2 + 1)
            caixa(x, y, w, 5, "JSprites")
            put(y + 1, x + 2, _txt(_cortar("terminal pequeno demais", w - 4),
                                   t["texto"], bold=True))
            put(y + 2, x + 2, _txt(_cortar(
                f"precisa de {precisa_c}x{precisa_l}, tem {cols}x{linhas}", w - 4),
                t["suave"]))
            put(y + 3, x + 2, _txt(_cortar("aumente a janela (ou r → tamanho menor)",
                                           w - 4), t["fraco"]))
            return compor()

        lay = self._layout()
        bx, bloco = lay["bx"], lay["bloco"]
        nome = self.caminho.name if self.caminho else "(sem nome)"
        nome = "".join(ch if ch.isprintable() else "?" for ch in nome)

        # cabeçalho
        put(1, bx, _txt(" " * bloco, bg=t["painel2"]))
        put(1, bx, _txt(" ◆ JSprites ", t["sobre_acento"], bg=t["acento"], bold=True))
        direita = f"{self.tema} · {s.largura}x{s.altura} "
        espaco_nome = bloco - 13 - len(direita) - 2
        put(1, bx + 13, _txt(_cortar(nome, espaco_nome), t["texto"], bg=t["painel2"], bold=True))
        if self.sujo:
            put(1, bx + 13 + min(len(nome), espaco_nome) + 1,
                _txt("●", t["amarelo"], bg=t["painel2"], bold=True))
        put(1, bx + bloco - len(direita), _txt(direita, t["suave"], bg=t["painel2"]))

        # canvas emoldurado
        titulo = "desenho" + (" · balde" if self.modo == "balde" else "")
        caixa(lay["canvas_x"], 2, lay["canvas_w"], s.altura + 2, titulo)
        for y in range(s.altura):
            partes, ultimo = [], None
            for x in range(s.largura):
                cor = s.pixels[y][x]
                if cor is None:
                    bg = rgb(t["xadrez1"] if (x + y) % 2 == 0 else t["xadrez2"])
                else:
                    bg = rgb(cor)
                cursor = (x, y) == (self.cx, self.cy)
                fg = contraste(bg) if cursor else None
                if (bg, fg) != ultimo:          # só troca de cor quando muda
                    esc = "\x1b[48;2;%d;%d;%dm" % bg
                    if fg:
                        esc += "\x1b[38;2;%d;%d;%dm\x1b[1m" % fg
                    elif ultimo and ultimo[1]:
                        esc += "\x1b[39m\x1b[22m"
                    partes.append(esc)
                    ultimo = (bg, fg)
                partes.append("[]" if cursor else "  ")
            put(lay["grid_y"] + y, lay["grid_x"], "".join(partes) + "\x1b[0m")

        # painéis laterais: prévia à esquerda, ferramentas/cor à direita
        if lay["paineis"]:
            alt_painel = s.altura + 2
            fundo_painel = rgb(t["painel"])
            # prévia com meio-bloco: cada caractere são 2 pixels verticais
            px = lay["canvas_x"] - 19
            caixa(px, 2, 18, alt_painel, "prévia", fundo=t["painel"])
            passo = max(1, _teto(s.largura, 16))
            prev_w = _teto(s.largura, passo)
            prev_h = _teto(_teto(s.altura, passo), 2)
            info = 3 if alt_painel >= 14 else 0
            area = alt_painel - 2 - info
            prev_y = 3 + max(0, (area - prev_h) // 2)
            prev_x = px + (18 - prev_w) // 2
            for py in range(prev_h):
                partes, ultimo = [], None
                for pxx in range(prev_w):
                    cima = s.cor_em(pxx * passo, py * 2 * passo)
                    baixo = s.cor_em(pxx * passo, (py * 2 + 1) * passo)
                    fg = rgb(cima) if cima else fundo_painel
                    bg = rgb(baixo) if baixo else fundo_painel
                    if (fg, bg) != ultimo:
                        partes.append("\x1b[38;2;%d;%d;%dm\x1b[48;2;%d;%d;%dm"
                                      % (fg + bg))
                        ultimo = (fg, bg)
                    partes.append("▀")
                put(prev_y + py, prev_x, "".join(partes) + "\x1b[0m")
            if info:
                base = 2 + alt_painel - 4
                put(base, px, _txt("├" + "─" * 16 + "┤", t["borda"], bg=t["painel"]))
                estado = (_txt("● alterado", t["amarelo"], bg=t["painel"]) if self.sujo
                          else _txt("✓ salvo", t["verde"], bg=t["painel"]))
                put(base + 1, px + 2, estado)
                put(base + 2, px + 2, _txt(_cortar(f"paleta {self.preset}", 14),
                                           t["suave"], bg=t["painel"]))

            # ferramentas e cor atual
            fx = lay["canvas_x"] + lay["canvas_w"] + 1
            caixa(fx, 2, 18, alt_painel, "ferramentas", fundo=t["painel"])
            ix = fx + 2
            limite = 2 + alt_painel - 2

            def linha_painel(y, txt):
                if y <= limite:
                    put(y, ix, txt)
                return y + 1

            y = 4
            for rotulo, ativo in (("✎ lápis", self.modo == "lapis"),
                                  ("▦ balde", self.modo == "balde")):
                if ativo:
                    y = linha_painel(y, _txt(f" {rotulo}".ljust(14), t["sobre_claro"],
                                             bg=t["verde"], bold=True))
                else:
                    y = linha_painel(y, _txt(f" {rotulo}", t["texto"], bg=t["painel"]))
            y = linha_painel(y, _txt(" ◎ conta-gotas", t["suave"], bg=t["painel"]))
            y = linha_painel(y, _txt("─" * 14, t["borda"], bg=t["painel"]))
            y = linha_painel(y, _txt("COR ATUAL", t["suave"], bg=t["painel"], bold=True))
            cor = self.cor_atual()
            for _ in range(3):
                if cor is None:
                    y = linha_painel(y, _txt("░▒" * 7, t["suave"], bg=t["painel2"]))
                else:
                    y = linha_painel(y, _txt(" " * 14, bg=cor))
            rotulo_cor = cor or "transparente"
            y = linha_painel(y, _txt(rotulo_cor.center(14), t["texto"], bg=t["painel"], bold=True))
            y = linha_painel(y, _txt("─" * 14, t["borda"], bg=t["painel"]))
            y = linha_painel(y, _txt(f"cursor  {self.cx},{self.cy}", t["suave"], bg=t["painel"]))
            y = linha_painel(y, _txt(f"tamanho {s.largura}x{s.altura}", t["suave"], bg=t["painel"]))
            y = linha_painel(y, _txt("mouse: pinta", t["fraco"], bg=t["painel"]))
            y = linha_painel(y, _txt("T troca tema", t["fraco"], bg=t["painel"]))

        # paleta: ladrilhos com respiro, marcador na cor escolhida
        entradas = self.entradas()
        for r in range(lay["linhas_pal"]):
            for k in range(r * PAL_POR_LINHA,
                           min(len(entradas), (r + 1) * PAL_POR_LINHA)):
                x = lay["pal_x"] + (k % PAL_POR_LINHA) * LARGURA_SWATCH
                cor = entradas[k]
                if cor is None:
                    put(lay["pal_y"] + 2 * r, x,
                        _txt("░∅░", t["suave"], bg=t["painel2"]))
                else:
                    put(lay["pal_y"] + 2 * r, x, _txt("   ", bg=cor))
                if k == self.sel:
                    put(lay["pal_y"] + 2 * r + 1, x,
                        _txt("▔▔▔", t["vermelho"], bold=True))

        # barra de status / prompt
        y_status = lay["pal_y"] + 2 * lay["linhas_pal"]
        put(y_status, bx, _txt(" " * bloco, bg=t["painel"]))
        if self.prompt is not None:
            rotulo = f" {self.prompt['rotulo']} "
            put(y_status, bx, _txt(rotulo, t["sobre_claro"], bg=t["amarelo"], bold=True))
            texto = self.prompt["texto"] + "▌"
            put(y_status, bx + len(rotulo) + 1,
                _txt(_cortar(texto, bloco - len(rotulo) - 24), t["texto"], bg=t["painel"]))
            dica = "enter ok · esc cancela "
            put(y_status, bx + bloco - len(dica), _txt(dica, t["fraco"], bg=t["painel"]))
        else:
            cor = self.cor_atual()
            direita_txt = cor or "transparente"
            put(y_status, bx + bloco - len(direita_txt) - 4,
                _txt("  ", bg=cor) if cor else _txt("∅ ", t["suave"], bg=t["painel"]))
            put(y_status, bx + bloco - len(direita_txt) - 1,
                _txt(direita_txt, t["texto"], bg=t["painel"], bold=True))
            put(y_status, bx + 1,
                _txt(_cortar(self.msg, bloco - len(direita_txt) - 7), t["texto"], bg=t["painel"]))

        # ajuda com as teclas destacadas
        ajuda = AJUDA_LINHAS if cols >= 80 else AJUDA_CURTA
        for i, pares in enumerate(ajuda):
            partes, puro = [], ""
            for tecla, acao in pares:
                if puro:
                    partes.append(_txt(" · ", t["fraco"]))
                    puro += " · "
                partes.append(_txt(tecla, t["vermelho"], bold=True))
                partes.append(_txt(f" {acao}", t["suave"]))
                puro += f"{tecla} {acao}"
            put(y_status + 1 + i, max(1, (cols - len(puro)) // 2 + 1),
                "".join(partes))

        return compor()

# --------------------------------------------------------------- terminal --

INICIO = "\x1b[?1049h\x1b[?1002h\x1b[?1006h\x1b[?2004h\x1b[?7l\x1b[?25l"
FIM = "\x1b[0m\x1b[?7h\x1b[?2004l\x1b[?1006l\x1b[?1002l\x1b[?25h\x1b[?1049l"


def rodar(editor: Editor):
    """Laço principal. O terminal é SEMPRE restaurado, e trabalho não salvo vai
    para um arquivo .recuperado se o programa for derrubado."""
    import signal
    import termios
    import time
    import tty

    fd = sys.stdin.fileno()
    antigo = termios.tcgetattr(fd)
    saida = sys.stdout.buffer

    def escrever(txt):
        saida.write(txt.encode("utf-8", "replace"))
        saida.flush()

    def ao_sinal(num, _frame):
        raise SystemExit(128 + num)

    sinais = {}
    dec = Decodificador()
    falhas, pulos = 0, 0
    ultimo_dado = time.monotonic()
    try:
        for nome in ("SIGTERM", "SIGHUP"):
            if hasattr(signal, nome):
                sinais[getattr(signal, nome)] = signal.signal(getattr(signal, nome), ao_sinal)
        tty.setraw(fd)
        escrever(INICIO)
        editor.tela = tuple(shutil.get_terminal_size((80, 24)))
        escrever(editor.desenhar())
        while not editor.sair:
            espera = 0.05 if dec.pendente else 0.3
            pronto = select.select([fd], [], [], espera)[0]
            if pronto:
                try:
                    dados = os.read(fd, 65536)
                except OSError:
                    dados = b""
                if not dados:
                    raise EOFError("terminal fechou")
                ultimo_dado = time.monotonic()
                eventos = dec.feed(dados)
            else:
                eventos = dec.vazar(time.monotonic() - ultimo_dado) if dec.pendente else []
            for ev in eventos:
                editor.tratar_seguro(ev)
            # se ainda tem entrada chegando (arrastar rápido), desenha só no fim
            if pronto and pulos < 20 and select.select([fd], [], [], 0)[0]:
                pulos += 1
                continue
            pulos = 0
            tam = tuple(shutil.get_terminal_size((80, 24)))
            if pronto or eventos or tam != editor.tela:
                editor.tela = tam
                try:
                    quadro = editor.desenhar()
                    falhas = 0
                except Exception:
                    registrar_erro(traceback.format_exc())
                    falhas += 1
                    if falhas >= 3:
                        raise
                    quadro = "\x1b[2J\x1b[H erro ao desenhar — veja jsprites-erro.log"
                escrever(quadro)
    except (EOFError, BrokenPipeError, OSError):
        pass                                    # terminal sumiu: cai no salvamento de emergência
    finally:
        try:
            escrever(FIM)
        except (OSError, ValueError):
            pass
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, antigo)
        except (OSError, termios.error):
            pass
        for num, anterior in sinais.items():
            try:
                signal.signal(num, anterior)
            except (OSError, ValueError):
                pass
        if not editor.sair:
            caminho = editor.salvar_emergencia()
            if caminho:
                try:
                    print(f"JSprites: trabalho não salvo guardado em {caminho}", file=sys.stderr)
                except OSError:
                    pass


def _teto(a, b):
    """Divisão com arredondamento pra cima (inteiros)."""
    return -(-a // b)


def _tamanho_arg(txt):
    try:
        largura, altura = (int(p) for p in re.split(r"[x×]", txt.lower()))
        Sprite._checar_tamanho(largura, altura)
    except ValueError:
        raise argparse.ArgumentTypeError(f"use LxA entre 1x1 e {TAM_MAX}x{TAM_MAX} (ex: 16x16)")
    return largura, altura


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="JSprites", description="Editor de sprites no terminal")
    ap.add_argument("arquivo", nargs="?", help="sprite .json/.py (criado ao salvar se não existir)")
    ap.add_argument("-s", "--tamanho", type=_tamanho_arg, help="LxA, ex: 16x16")
    ap.add_argument("--paleta", choices=list(PALETAS), default="pico8")
    ap.add_argument("--tema", help="tema do jtheme (ex: gruvbox, dawn, glitch)")
    args = ap.parse_args(argv)
    try:
        aplicar_tema(args.tema)
    except ValueError as erro:
        print(f"JSprites: {erro}", file=sys.stderr)
        return 2

    if not (sys.stdin.isatty() and sys.stdout.isatty()) or os.environ.get("TERM") == "dumb":
        print("JSprites precisa de um terminal interativo (com cor e mouse).", file=sys.stderr)
        return 1
    caminho = Path(args.arquivo).expanduser() if args.arquivo else None
    existe = bool(caminho and caminho.exists())
    mudou = False
    try:
        if existe:
            sprite = carregar(caminho)
            antes = (sprite.largura, sprite.altura)
            if args.tamanho:
                sprite.redimensionar(*args.tamanho)
                mudou = (sprite.largura, sprite.altura) != antes
        else:
            sprite = Sprite(*(args.tamanho or TAM_PADRAO), paleta=PALETAS[args.paleta])
    except (OSError, ValueError) as erro:
        print(f"JSprites: não consegui abrir {caminho}: {erro}", file=sys.stderr)
        return 1
    editor = Editor(sprite, caminho)
    if mudou:
        editor.sujo = True          # redimensionou um arquivo existente: q avisa antes de sair
    if not existe:
        editor.preset = args.paleta
    rodar(editor)
    return 0


if __name__ == "__main__":
    sys.exit(main())
