#!/usr/bin/env python3
"""JWrite: treino de digitação do JDev. Tudo local."""

import json
import os
import random
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from datetime import datetime

USO = """uso: tools/JWrite.py [--dificil | --livre] [--minuto] [-h]
Treino de digitação em janela. Padrão: um parágrafo com as suas palavras difíceis.
  --dificil  só palavras difíceis
  --livre    frases soltas
  --minuto   rodada de 1 minuto em vez de um parágrafo
  --papel    usa o papel creme mesmo com um tema escuro
Esc sai, Enter recomeça, Backspace corrige."""

DIFICEIS = """você coração cabeça começo atenção depressa passar massa não então mão
irmão lições opiniões já só também até ônibus música página pra tá né amor vida
coisa jeito muito pouco agora depois porque quando onde como quero posso consigo
trabalho projeto programa janela teclado tela código arquivo pasta tema cor
fonte""".split()

FRASES = [
    "Você não precisa ir tão depressa, então respira e volta ao começo.",
    "Meu irmão me deu a mão quando eu estava com a cabeça cheia.",
    "O coração também aprende lições quando escuta outras opiniões.",
    "Já passou muito tempo, mas até hoje essa música me lembra você.",
    "No ônibus, só li uma página e guardei o resto pra depois.",
    "Tá tudo certo, né? Agora é sovar a massa com atenção.",
    "Onde você guardou o arquivo? Quero abrir a pasta do projeto.",
    "Quando a tela trava, eu olho o código com muito cuidado.",
    "Como posso passar pela lição? Um pouco de cada vez, do meu jeito.",
    "Amor, a vida é essa coisa bonita que acontece agora.",
    "Quero trocar a cor da fonte porque o tema ficou muito escuro.",
    "Pra mim, o programa de trabalho tá bom quando o teclado não atrapalha.",
]

ABERTURAS = [
    "Hoje eu quero", "Agora eu vou", "Depois eu posso", "Já sei como",
    "Você também pode", "Eu quase consigo", "Pra começar, quero",
    "Antes do trabalho, vou",
]
ACOES = [
    "abrir o programa", "fechar a janela", "salvar o arquivo", "trocar o tema",
    "rodar o teste", "corrigir o erro", "escrever melhor", "pensar com calma",
    "respirar fundo", "continuar amanhã", "mudar a cor da fonte",
    "arrumar a pasta do projeto", "olhar o código na tela",
]
FINAIS = [
    ", sem pressa.", " e não desistir.", " com atenção.", " do meu jeito.",
    ", nem que seja um pouco.", ", porque isso já é muito.",
    " e depois ouvir música.", " até o coração ficar leve.",
]

QUEM = ["A gata", "O passarinho", "A borboleta", "Meu amigo", "O vagalume"]
FAZ = ["descansa", "passeia", "espera", "canta", "brinca"]
LUGAR = ["perto da janela", "no quintal", "embaixo da mesa",
         "ao lado do teclado", "na varanda"]
QUANDO = ["enquanto a chuva cai.", "até o sol aparecer.",
          "quando a noite chega.", "sem pressa nenhuma.",
          "depois do almoço."]

# acento (NFD) -> teclas que precisam acender junto com a letra
ACENTOS = {"\u0301": "´", "\u0300": "´⇧", "\u0303": "~", "\u0302": "~⇧"}


def teclas_de(c):
    if c == " ":
        return {" "}
    if c == "ç":
        return {"ç"}
    if c == "?":
        return {"/", "⇧"}
    base = unicodedata.normalize("NFD", c)
    teclas = {base[0].lower()}
    for marca in base[1:]:
        teclas.update(ACENTOS.get(marca, ""))
    if c.isupper():
        teclas.add("⇧")
    return teclas


def limpa(palavra):
    return palavra.strip(".,?!;:").lower()


def gerar(modo):
    if modo == "dificil":
        return " ".join(random.sample(DIFICEIS, 24))
    if modo == "livre":
        return " ".join(
            " ".join(map(random.choice, (QUEM, FAZ, LUGAR, QUANDO)))
            for _ in range(3))
    frases = [random.choice(FRASES)]
    frases += [f"{random.choice(ABERTURAS)} {a}{random.choice(FINAIS)}"
               for a in random.sample(ACOES, 2)]
    random.shuffle(frases)
    return " ".join(frases)


def caminho_historico():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "jdev", "jwrite.json")


def caminho_historico_antigo():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "jdev", "agilefingers.json")


def ler_historico():
    """Lê o histórico novo ou, antes da primeira gravação, o nome antigo."""
    for caminho in (caminho_historico(), caminho_historico_antigo()):
        try:
            with open(caminho, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            continue
    return []


def salvar(registro):
    """Grava a rodada e devolve (histórico, aviso). Nunca apaga o que não leu."""
    caminho = caminho_historico()
    try:
        historico = ler_historico()
        if not isinstance(historico, list):
            raise ValueError("formato inesperado")
        historico = (historico + [registro])[-3000:]
        pasta = os.path.dirname(caminho)
        os.makedirs(pasta, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=pasta, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(historico, f, ensure_ascii=False)
            os.replace(tmp, caminho)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except (OSError, ValueError):
        return [registro], "Histórico não salvo (confira o arquivo)."
    return historico, ""


def por_dia(historico):
    dias = {}
    for r in historico:
        try:
            dia = str(r["data"])[:10]
            dias.setdefault(dia, []).append((float(r["ppm"]), float(r["precisao"])))
        except (KeyError, TypeError, ValueError):
            continue
    linhas = []
    for dia in sorted(dias)[-5:]:
        v = dias[dia]
        ppm = sum(p for p, _ in v) / len(v)
        prec = sum(p for _, p in v) / len(v)
        linhas.append(f"{dia[8:]}/{dia[5:7]}  {ppm:5.1f} PPM  {prec:5.1f}%  ({len(v)}x)")
    return linhas


def quebra(texto, largura):
    """Intervalos (início, fim) das linhas; o espaço fica no fim da linha."""
    linhas, ini = [], 0
    while len(texto) - ini > largura:
        fim = texto.rfind(" ", ini, ini + largura) + 1
        if fim <= ini:
            fim = ini + largura
        linhas.append((ini, fim))
        ini = fim
    linhas.append((ini, len(texto)))
    return linhas


PAPEL = dict(
    fundo="#f7f0dc", tecla="#fffaec", borda="#cbb78f", sombra="#d8c7a0",
    letra="#4a3320", texto="#4a3320", suave="#9a8560",
    alvo="#ffdc6b", bom="#c4e6ad", erro="#f7b4a8", sobre="#4a3320",
    feito="#4a8a36", errado="#bd3b2c")

# (identificador, rótulo, largura em teclas)
FILEIRAS = [
    [(c, c, 1) for c in "'1234567890-="] + [("back", "⌫", 2)],
    [("tab", "tab", 1.5)] + [(c, c.upper(), 1) for c in "qwertyuiop´["],
    [("caps", "caps", 1.75)] + [(c, c.upper(), 1) for c in "asdfghjklç~]"],
    [("⇧", "shift", 1.25)] + [(c, c.upper(), 1) for c in "\\zxcvbnm,.;/"]
    + [("⇧", "shift", 1.75)],
]


def _viva(cor):
    """True se a cor tem matiz suficiente para servir de aviso."""
    v = [int(cor[i:i + 2], 16) for i in (1, 3, 5)]
    return max(v) - min(v) >= 40


def paleta(forcar_papel):
    """Cores e módulo de tema. Tema claro, ou sem jtheme, usa o papel creme."""
    raiz = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    sys.path.append(raiz)
    try:
        from jcore import jtheme
    except Exception:  # tema quebrado não pode impedir o treino
        return dict(PAPEL), None
    if forcar_papel or jtheme.LIGHT:
        return dict(PAPEL), jtheme
    t = jtheme.T
    cores = dict(
        fundo=t["bg"], tecla=t["bg_alt"], borda=t["line2"], sombra=t["bg_deep"],
        letra=t["fg_bright"], texto=t["fg_bright"], suave=t["comment"],
        alvo=t["yellow"], bom=t["green"], erro=t["red"], sobre=t["on_bright"],
        feito=t["green"], errado=t["red"])
    if not (_viva(t["green"]) and _viva(t["red"])):  # carbon é todo cinza
        cores.update({k: PAPEL[k] for k in ("alvo", "bom", "erro", "sobre")},
                     feito="#8fce78", errado="#ee8172")
    return cores, jtheme


class App:
    LARGURA, ALTURA = 900, 580  # desenho base; a janela escala isto

    def __init__(self, tk, tkfont, raiz, modo, minuto, cores, tema):
        self.tk, self.raiz, self.cor = tk, raiz, cores
        self.modo, self.minuto = modo, minuto
        familias = tkfont.families(raiz)
        self.fonte = (tema and tema.escolher_fonte(familias)) or "TkFixedFont"
        self.medidor = tkfont.Font(root=raiz, family=self.fonte, size=-24)
        self.tela = tk.Canvas(raiz, bg=cores["fundo"], highlightthickness=0)
        self.tela.pack(fill="both", expand=True)
        raiz.bind("<Key>", self.tecla)
        self.tela.bind("<Button-1>", self.clique)
        self.nova()
        self.tique()

    def nova(self):
        self.texto = gerar(self.modo)
        self.digitado = []
        self.teclas_erradas, self.palavras_erradas = Counter(), Counter()
        self.total = self.certas = 0
        self.inicio = None
        self.flash = {}
        self.fim = None  # (registro, histórico, aviso)

    # ---------- entrada ----------
    def clique(self, ev):
        if self.fim and "botao" in self.tela.gettags("current"):
            self.nova()
            self.desenha()

    def tecla(self, ev):
        if ev.keysym == "Escape":
            self.raiz.destroy()
            return
        if ev.keysym in ("Return", "KP_Enter"):
            if not self.fim or time.monotonic() >= self.liberado:
                self.nova()
        elif not self.fim:
            if ev.keysym == "BackSpace":
                if self.digitado:
                    self.digitado.pop()
            elif ev.char and ev.char.isprintable() and not ev.state & 0x4:
                self.digita(unicodedata.normalize("NFC", ev.char[0]))
        self.desenha()

    def digita(self, c):
        agora = time.monotonic()
        self.inicio = self.inicio or agora
        pos = len(self.digitado)
        if pos >= len(self.texto):
            return
        esperado = self.texto[pos]
        self.digitado.append(c)
        self.total += 1
        if c == esperado:
            self.certas += 1
            for t in teclas_de(esperado):
                self.flash[t] = ("bom", agora + 0.25)
        else:
            self.teclas_erradas["espaço" if esperado == " " else esperado] += 1
            a = self.texto.rfind(" ", 0, pos) + 1
            b = self.texto.find(" ", pos)
            palavra = limpa(self.texto[a:len(self.texto) if b < 0 else b])
            if palavra and esperado != " ":
                self.palavras_erradas[palavra] += 1
            # fica vermelha a tecla apertada; a certa continua amarela
            for t in teclas_de(c):
                self.flash[t] = ("erro", agora + 0.4)
        if not self.minuto and len(self.digitado) >= len(self.texto):
            self.termina()

    def termina(self):
        passado = time.monotonic() - self.inicio
        tempo = 60.0 if self.minuto else max(0.1, passado)
        bons = sum(d == c for d, c in zip(self.digitado, self.texto))
        registro = {
            "data": datetime.now().isoformat(timespec="seconds"),
            "modo": self.modo,
            "rodada": "minuto" if self.minuto else "paragrafo",
            "ppm": round(bons / 5 * 60 / tempo, 1),
            "precisao": round(100 * self.certas / max(1, self.total), 1),
            "erros": self.total - self.certas,
            "tempo": round(tempo, 1),
            "teclas": dict(self.teclas_erradas.most_common(5)),
            "palavras": dict(self.palavras_erradas.most_common(5)),
        }
        self.fim = (registro, *salvar(registro))
        self.liberado = time.monotonic() + 0.8  # evita pular o resultado

    def tique(self):
        # Redesenha só quando algo muda de verdade: flash de tecla
        # expirando, relógio do modo minuto virando o segundo, ou fim
        # da rodada. Digitar e clicar já redesenham na hora.
        agora = time.monotonic()
        mudou = False
        if not self.fim and self.minuto:
            if self.inicio and agora - self.inicio >= 60:
                self.termina()
                mudou = True
            elif len(self.texto) - len(self.digitado) < 200:
                self.texto += " " + gerar(self.modo)
            if self.inicio:
                segundo = int(agora - self.inicio)
                if segundo != getattr(self, "_segundo", -1):
                    self._segundo = segundo
                    mudou = True
        vencidos = [t for t, (_, ate) in self.flash.items() if agora >= ate]
        if vencidos:
            for t in vencidos:
                del self.flash[t]
            mudou = True
        elif self.flash:
            mudou = True
        if mudou:
            self.desenha()
        self.raiz.after(50, self.tique)

    # ---------- desenho (coordenadas base) ----------
    def p(self, x, y):
        return self.dx + x * self.s, self.dy + y * self.s

    def letra(self, x, y, texto, tam, cor=None, **op):
        op.setdefault("anchor", "center")
        return self.tela.create_text(
            *self.p(x, y), text=texto, fill=cor or self.cor["texto"],
            font=(self.fonte, -max(1, round(tam * self.s))), **op)

    def caixa(self, x, y, w, h, r, cor, borda="", **op):
        pontos = (x + r, y, x + r, y, x + w - r, y, x + w - r, y, x + w, y,
                  x + w, y + r, x + w, y + r, x + w, y + h - r, x + w, y + h - r,
                  x + w, y + h, x + w - r, y + h, x + w - r, y + h, x + r, y + h,
                  x + r, y + h, x, y + h, x, y + h - r, x, y + h - r,
                  x, y + r, x, y + r, x, y)
        xy = [v for i in range(0, len(pontos), 2)
              for v in self.p(pontos[i], pontos[i + 1])]
        return self.tela.create_polygon(
            xy, smooth=False, fill=cor, outline=borda,
            width=max(1, 1.5 * self.s), **op)

    def keycap(self, x, y, w, h, ident, rotulo, alvo):
        # Cria os itens uma vez; depois só recolore e move.
        if not hasattr(self, "_teclas"):
            self._teclas = {}
        if ident not in self._teclas:
            sombra = self.caixa(x, y + 4, w, h, 9, self.cor["sombra"])
            topo = self.caixa(x, y, w, h, 9, self.cor["tecla"], self.cor["borda"])
            rot = self.letra(x + w / 2, y + h / 2, rotulo,
                             17 if len(rotulo) == 1 else 12, self.cor["letra"])
            self._teclas[ident] = (topo, rot, 0)
        topo, rot, sobe_atual = self._teclas[ident]
        cor, sobe, letra = self.cor["tecla"], 0, self.cor["letra"]
        if ident in alvo:
            cor, sobe, letra = self.cor["alvo"], 4, self.cor["sobre"]
        nome, ate = self.flash.get(ident, ("", 0))
        if time.monotonic() < ate:
            cor, letra = self.cor[nome], self.cor["sobre"]
        self.tela.itemconfig(topo, fill=cor)
        self.tela.itemconfig(rot, fill=letra)
        if sobe != sobe_atual:
            dy = (sobe_atual - sobe) * self.s
            self.tela.move(topo, 0, dy)
            self.tela.move(rot, 0, dy)
            self._teclas[ident] = (topo, rot, sobe)

    def teclado(self, alvo):
        u, x0, y0 = 54, 45, 270
        for f, fileira in enumerate(FILEIRAS):
            x = x0
            for ident, rotulo, largura in fileira:
                self.keycap(x, y0 + f * 54, largura * u - 6, 46, ident, rotulo, alvo)
                x += largura * u
        self.keycap(x0 + 13.75 * u, y0 + 54, 1.25 * u - 6, 100, "enter", "⏎", alvo)
        self.keycap(x0 + 4 * u, y0 + 4 * 54, 6.5 * u, 40, " ", "", alvo)

    def frase(self):
        # Recria os caracteres só quando o texto ou a janela muda;
        # no uso normal só recolore.
        assinatura = (self.texto, round(self.s, 3), len(self.digitado) // 40)
        if getattr(self, "_frase_sig", None) != assinatura:
            self.tela.delete("frase")
            self._cursor = None
            self._frase_itens = {}
            self._frase_sig = assinatura
            self._frase_criar()
        pos = len(self.digitado)
        for i, item in self._frase_itens.items():
            c = self.texto[i]
            if i < pos:
                cor = self.cor["feito"] if self.digitado[i] == c else self.cor["errado"]
                mostrar = "·" if c == " " and self.digitado[i] != c else c
            elif i == pos:
                cor, mostrar = self.cor["sobre"], c
            else:
                cor, mostrar = self.cor["texto"], c
            self.tela.itemconfig(item, fill=cor, text=mostrar)
        alvo = self._frase_itens.get(pos)
        if alvo:
            x0, y0, x1, y1 = self.tela.bbox(alvo)
            if getattr(self, "_cursor", None):
                self.tela.coords(self._cursor, x0 - 3, y0 - 4, x1 + 3, y1 + 4)
                self.tela.tag_raise(alvo, self._cursor)
            else:
                self._cursor = self.tela.create_rectangle(
                    x0 - 3, y0 - 4, x1 + 3, y1 + 4,
                    fill=self.cor["alvo"], outline="", tags="frase")
                self.tela.tag_raise(alvo, self._cursor)

    def _frase_criar(self):
        pos = len(self.digitado)
        passo = self.medidor.measure("m" * 10) / 10
        linhas = quebra(self.texto, int(780 / passo))
        atual = next((n for n, (a, b) in enumerate(linhas) if a <= pos < b), 0)
        primeira = max(0, atual - 1)
        for n, (a, b) in enumerate(linhas[primeira:primeira + 3]):
            esq = (self.LARGURA - (b - a) * passo) / 2
            y = 115 + n * 46
            for i in range(a, b):
                c, cor = self.texto[i], self.cor["texto"]
                x = esq + (i - a + 0.5) * passo
                if i < pos:
                    cor = self.cor["feito"]
                    if self.digitado[i] != c:
                        cor = self.cor["errado"]
                        c = "·" if c == " " else c
                        pass
                elif i == pos:
                    cor = self.cor["sobre"]
                self._frase_itens[i] = self.letra(x, y, c, 24, cor, tags="frase")

    def placar(self):
        r, historico, aviso = self.fim
        self.letra(450, 115, f"{r['ppm']:.1f} PPM   ·   precisão {r['precisao']:.1f}%"
                             f"   ·   erros {r['erros']}", 26)
        for i, (nome, chave) in enumerate((("Teclas", "teclas"), ("Palavras", "palavras"))):
            itens = "  ".join(f"{k} ({v})" for k, v in r[chave].items()) or "nenhuma"
            self.letra(450, 170 + i * 30, f"{nome}: {itens}", 15,
                       self.cor["errado"], width=820 * self.s)
        self.letra(450, 250, f"por dia · {r['modo']} · {r['rodada']}", 14, self.cor["suave"])
        iguais = [h for h in historico if isinstance(h, dict)
                  and h.get("modo") == r["modo"] and h.get("rodada") == r["rodada"]]
        for i, linha in enumerate(por_dia(iguais)):
            self.letra(450, 280 + i * 26, linha, 16)
        self.letra(450, 425, aviso, 13, self.cor["errado"])
        self.caixa(350, 454, 200, 48, 12, self.cor["sombra"], tags="botao")
        self.caixa(350, 450, 200, 48, 12, self.cor["alvo"], self.cor["borda"], tags="botao")
        self.letra(450, 474, "recomeçar ⏎", 17, self.cor["sobre"], tags="botao")

    def desenha(self):
        w, h = self.tela.winfo_width(), self.tela.winfo_height()
        self.s = max(0.1, min(w / self.LARGURA, h / self.ALTURA))
        self.dx = (w - self.LARGURA * self.s) / 2
        self.dy = (h - self.ALTURA * self.s) / 2
        assinatura = (w, h, bool(self.fim), self.texto if self.fim else "")
        if getattr(self, "_cena_sig", None) != assinatura:
            self._cena_sig = assinatura
            self.tela.delete("all")
            self._teclas = {}
            self._frase_sig = None
            self._cursor = None
            self._estatico = True
        else:
            self._estatico = False
        if self._estatico:
            self.letra(450, 32, "A G I L E   F I N G E R S", 15, self.cor["suave"])
            self.letra(450, 560, "esc sai  ·  enter recomeça", 12, self.cor["suave"])
        if self.fim:
            self.placar()
        else:
            passado = time.monotonic() - self.inicio if self.inicio else 0.0
            relogio = f"{max(0, 60 - passado):.0f}s" if self.minuto else f"{passado:.0f}s"
            if getattr(self, "_relogio_item", None) and not self._estatico:
                self.tela.itemconfig(self._relogio_item, text=f"{self.modo}  ·  {relogio}")
            else:
                self._relogio_item = self.letra(450, 60, f"{self.modo}  ·  {relogio}", 13, self.cor["suave"])
            self.frase()
            pos = len(self.digitado)
            self.teclado(teclas_de(self.texto[pos]) if pos < len(self.texto) else set())


def relatorio() -> int:
    caminho = caminho_historico()
    try:
        historico = ler_historico()
    except (OSError, ValueError):
        print("JWrite: nenhum treino salvo ainda.")
        return 0
    if not historico:
        print("JWrite: nenhum treino salvo ainda.")
        return 0
    print(f"Treinos salvos: {len(historico)}")
    for r in historico[-10:]:
        print(f"{r['data']}  {r['modo']}/{r['rodada']}  "
              f"{r['ppm']} ppm  precisao {r['precisao']}%  erros {r['erros']}")
        if r.get("teclas"):
            print("  teclas erradas:", ", ".join(f"{k} ({v})" for k, v in r["teclas"].items()))
        if r.get("palavras"):
            print("  palavras erradas:", ", ".join(f"{k} ({v})" for k, v in r["palavras"].items()))
    return 0


def _cli(args) -> int:
    if "-h" in args or "--help" in args:
        print(USO)
        return 0
    for a in args:
        if a not in ("--dificil", "--livre", "--minuto", "--papel", "--relatorio"):
            print(f"JWrite: opção desconhecida: {a} (veja --help)", file=sys.stderr)
            return 2
    if "--relatorio" in args:
        return relatorio()
    if "--dificil" in args and "--livre" in args:
        print("JWrite: escolha --dificil ou --livre, não os dois.", file=sys.stderr)
        return 2
    try:
        import tkinter as tk
        from tkinter import font as tkfont
    except ImportError:
        print("JWrite: falta o tkinter (no Void: python3-tkinter).", file=sys.stderr)
        return 3
    try:
        raiz = tk.Tk(className="JWrite")
    except tk.TclError:
        print("JWrite: precisa de uma sessão gráfica (confira o DISPLAY).",
              file=sys.stderr)
        return 3
    raiz.title("JWrite")
    raiz.geometry("900x580")
    raiz.minsize(640, 420)
    modo = "dificil" if "--dificil" in args else "livre" if "--livre" in args else "frases"
    cores, tema = paleta("--papel" in args)
    App(tk, tkfont, raiz, modo, "--minuto" in args, cores, tema)
    raiz.focus_force()
    try:
        raiz.mainloop()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
