"""jfanim - animações do JFiles (sem prompt_toolkit): seleção deslizando e cascata, leves.

JFILES_ANIM=0 desliga tudo. Parado, não agenda nenhum quadro.
"""
from __future__ import annotations

import os
import time

from jcore.janim import misturar, viva

QUADRO = 1 / 30        # o JTerm redesenha em Python: menos quadros, menos peso
SALTO_MAX = 3.0        # linhas: salto longo (PgDn, Home) não atravessa a tela inteira
RAPIDO = 0.09          # duas trocas mais próximas que isso = tecla segurada
CASCATA = 0.09         # a última linha nasce no máximo aqui
NASCENDO = 0.0         # cada linha é desenhada uma vez só

# por tema: deslize (s), curva, rastro (s), recuo ao nascer (colunas), cursor, cor do marcador
PERSONAS = {
    "tokyonight": (0.09, "suave", 0.14, 2, "▶", "blue"),
    "void":       (0.07, "suave", 0.22, 2, "◆", "purple"),
    "ashes":      (0.12, "suave", 0.28, 1, "▲", "orange"),
    "hipopoto":   (0.13, "suave", 0.20, 1, "●", "red"),
    "gruvbox":    (0.09, "degrau", 0.12, 2, "■", "yellow"),
    "carbon":     (0.07, "reta", 0.0, 0, "■", "fg_bright"),
    "acme":       (0.06, "reta", 0.0, 0, "", None),     # papel: seco, sem pixel
    "capa":       (0.12, "mola", 0.18, 2, "♥", "focus"),
}

# caixa vazia em pixel art (8x8): # contorno, o miolo
_CAIXA = ("..####..", ".#....#.", "########", "#oooooo#", "#oo##oo#", "#oooooo#", "#oooooo#", "########")


def curva(nome: str, t: float) -> float:
    t = max(0.0, min(1.0, t))
    if nome == "reta":
        return t
    if nome == "degrau":
        return round((1 - (1 - t) ** 2) * 4) / 4
    if nome == "mola":                      # passa um tiquinho e volta
        u = t - 1
        return 1 + 2.2 * u ** 3 + 1.2 * u ** 2
    return 1 - (1 - t) ** 3


class Anim:
    def __init__(self, jtheme=None, estilos=None, relogio=time.monotonic):
        self.ligado = os.environ.get("JFILES_ANIM", "1").strip() != "0"
        self.relogio = relogio
        t = getattr(jtheme, "T", None) or {}
        nome = getattr(jtheme, "NOME", "tokyonight")
        self.dur, self.curva, self.rastro_s, self.recuo, self.cursor, cor = PERSONAS.get(nome, PERSONAS["tokyonight"])
        self.bg = t.get("bg", "#1a1b26")
        self.select = t.get("select", "#33467c")
        self.dim = t.get("dim", "#565f89")
        self.cor = viva(t.get(cor, "#7aa2f7"), bool(t.get("light"))) if cor else None
        self.fg_classe = {}
        for classe, estilo in (estilos or {}).items():
            for parte in estilo.split():
                if parte.startswith(("#", "fg:#")):
                    self.fg_classe[classe] = parte[-7:]
        self.pasta = self.lista = self.indice = None
        self.de = self.alvo = 0.0
        self.t_sel = self.t_nasce = -9.0
        self.intervalo = 9.0
        self.passo_cascata = 0.0
        self.rastros = {}                   # índice -> quando o cursor saiu
        self.pendente = False

    # ── seleção e cascata: descobertas no desenho, as teclas não mudam ──
    def observar(self, pasta, lista, indice: int, visiveis: int):
        agora = self.relogio()
        if pasta != self.pasta:
            self.pasta, self.lista, self.indice = pasta, lista, indice
            self.de = self.alvo = float(indice)
            self.rastros.clear()
            self.t_sel = -9.0
            self.t_nasce = agora
            self.passo_cascata = CASCATA / max(1, visiveis)
        elif lista is not self.lista:       # filtro, ordem ou disco mudou: sem deslize
            self.lista, self.indice = lista, indice
            self.de = self.alvo = float(indice)
            self.rastros.clear()
            self.t_nasce = -9.0
        elif indice != self.indice:
            atual = self.posicao()
            self.intervalo, self.t_sel = agora - self.t_sel, agora
            self.rastros.clear()
            if self.intervalo < RAPIDO:     # tecla segurada: pula seco, um quadro por tecla
                self.de = float(indice)
            else:
                self.rastros[self.indice] = agora
                self.de = max(indice - SALTO_MAX, min(indice + SALTO_MAX, atual))
            self.alvo, self.indice = float(indice), indice
            self.t_nasce = -9.0             # mexeu: a cascata termina na hora

    def posicao(self) -> float:
        t = (self.relogio() - self.t_sel) / self.dur
        return self.alvo if t >= 1 else self.de + (self.alvo - self.de) * curva(self.curva, t)

    def fundo(self, i: int):
        """Cor de fundo animada da linha `i`, ou None para usar a do tema."""
        agora = self.relogio()
        if i == self.indice:
            return None
        saiu = self.rastros.get(i)
        if saiu is None:
            return None
        idade = agora - saiu
        if idade >= self.rastro_s:
            self.rastros.pop(i, None)
            return None
        return misturar(self.bg, self.select, 0.5)    # um tom só: não muda a cada quadro

    def marcador(self, i: int, fundo: str):
        """(estilo, glifo) do marcador na linha `i`, com precisão de 1/8 de linha; None fora dele."""
        if self.cor is None:
            return None
        pos = self.posicao()
        base = int(pos // 1)
        q = round((pos - base) * 8)
        if q == 8:
            base, q = base + 1, 0
        if i == base:
            return f"fg:{self.cor} bg:{fundo}", "█" if q == 0 else "▁▂▃▄▅▆▇"[7 - q]
        if q and i == base + 1:             # bloco invertido = preenchido por cima
            return f"fg:{fundo} bg:{self.cor}", "▁▂▃▄▅▆▇"[7 - q]
        return None

    def nascimento(self, linha: int):
        """None = ainda não nasceu; True = nascendo; False = pronta."""
        idade = self.relogio() - self.t_nasce - linha * self.passo_cascata
        if idade < 0:
            return None
        return idade < NASCENDO

    # ── prévia ──
    def segurando(self) -> bool:
        return self.intervalo < RAPIDO and self.relogio() - self.t_sel < RAPIDO

    def caixa_vazia(self):
        cores = {"#": self.cor, "o": self.dim, ".": self.bg}
        saida = [("class:jf.row", "\n")]
        for cima, baixo in zip(_CAIXA[::2], _CAIXA[1::2]):
            saida.append(("class:jf.row", "    "))
            saida += [(f"fg:{cores[c]} bg:{cores[b]}", "▀") for c, b in zip(cima, baixo)]
            saida.append(("class:jf.row", "\n"))
        return saida

    # ── relógio ──
    def vivo(self) -> bool:
        agora = self.relogio()
        return (agora - self.t_sel < (RAPIDO if self.intervalo < RAPIDO else self.dur) + QUADRO
                or agora - self.t_nasce < CASCATA + NASCENDO + QUADRO
                or bool(self.rastros))

    def limpar_rastros(self):
        agora = self.relogio()              # rastro de linha que saiu da tela também expira
        self.rastros = {i: t for i, t in self.rastros.items() if agora - t < self.rastro_s}

    def agendar(self, loop, invalidar):
        if not self.ligado or self.pendente:
            return
        self.limpar_rastros()
        if not self.vivo():
            return
        self.pendente = True

        def quadro():
            self.pendente = False
            invalidar()
        # segurando: nada se mexe, basta um quadro depois que soltar para atualizar a prévia
        loop.call_later(RAPIDO + 0.01 if self.segurando() and not self.rastros else QUADRO, quadro)
