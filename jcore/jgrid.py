#!/usr/bin/env python3
"""
jgrid - superfície de células do JDev, sem tkinter.

Só o que o JTerm precisa: uma janela X11 com uma grade de células (texto + cores),
teclado e mouse no formato do Tk (keysym, char, state, x, y, num), timers,
CLIPBOARD e PRIMARY.

Dependências:  pip install python-xlib pillow     (fontes via fontconfig: fc-match / fc-list)

    python3 jgrid.py            janela de demonstração (Ctrl+Q fecha)
    python3 jgrid.py --help     esta ajuda
Códigos de saída da demonstração: 0 ok, 2 argumento desconhecido, 3 sem display (ou python-xlib ausente).

Uso resumido:
    g = Grade("JShell", colunas=100, linhas=30, fonte_pt=12, fg="#a9b1d6", bg="#1a1b26", pad=8)
    g.ligar("tecla", fn)               # fn(evento) -> verdadeiro = consumiu
    g.desenhar_linha(y, runs)          # runs = [((fg, bg, negrito, italico, sublinhado, riscado), texto), ...]
    g.cursor(x, y, "bar" | "underline" | None)
    g.selecao({y: (c0, c1)})           # células selecionadas por linha (inclusive)
    g.depois(ms, fn, *args) / g.cancelar(id)
    g.dono("PRIMARY", fn_texto) / g.colar("CLIPBOARD")
    g.executar()
    icones_padrao()                    # "nerd" se há fonte com ícones Nerd Font instalada, senão "ascii"

Eventos que dá para ligar (nomes como no Tk, mesmos campos do evento):
    tecla  press1 duplo1 triplo1 arrasto1 solta1  press2 arrasto2 solta2  press3 arrasto3 solta3
    mov  roda  tamanho(linhas, colunas)  foco  fechar  selecao_perdida(nome)

Desenho:
  - só as células que mudaram são repintadas (diff por linha) e só elas vão para o X;
  - tudo é composto num pixmap no servidor e vai para a janela com UM copy_area por ciclo
    (o compositor vê uma atualização atômica; Expose não reenvia imagem);
  - glifos são cacheados; caractere que a fonte principal não tem (ícones Nerd Font, símbolos,
    emoji) é buscado via fontconfig, fonte por fonte, como um terminal de verdade faz.

Limites conscientes: uma janela por Grade; cola até ~250 KB (sem INCR); assume tela TrueColor
24/32 bits. Sem nenhuma fonte instalada que tenha o glifo, aparece o "quadrado" da fonte.
"""
import os
import select
import subprocess
import sys
import time
import traceback
import unicodedata

from PIL import Image, ImageDraw, ImageFont

class JGridErro(Exception):
    """Falha do jgrid com mensagem pronta para o usuário (sem display, sem python-xlib)."""


PT_PARA_PX = 96 / 72
EMOJI_PX = 109      # as fontes de emoji coloridas (bitmap) só abrem neste tamanho


def _caminho_fonte(familia, negrito, italico):
    padrao = familia + (":bold" if negrito else "") + (":italic" if italico else "")
    try:
        r = subprocess.run(["fc-match", "-f", "%{file}", padrao], capture_output=True, text=True, timeout=3)
        return r.stdout.strip() or None
    except Exception:
        return None


def icones_padrao():
    """"nerd" se alguma fonte instalada cobre os ícones Nerd Font (U+F115); senão "ascii"."""
    try:
        r = subprocess.run(["fc-list", "-f", "%{file}\n", ":charset=f115"],
                           capture_output=True, text=True, timeout=3)
        return "nerd" if r.stdout.strip() else "ascii"
    except Exception:
        return "ascii"


def celulas(texto):
    """Texto -> células de terminal. Caractere largo ocupa 2 (a segunda é ""); combinantes grudam na anterior."""
    cel = []
    for c in texto:
        if cel and (unicodedata.combining(c) or c in "\u200d\ufe0f"):
            cel[-1] += c
        elif unicodedata.east_asian_width(c) in ("W", "F"):
            cel.append(c)
            cel.append("")
        else:
            cel.append(c)
    return cel


def _tem(fonte, ch):
    """A fonte tem o glifo? (um glifo ausente sai igual ao de um código que nunca existe)"""
    try:
        m, ref = fonte.getmask(ch), fonte.getmask("\uffff")
        return m.getbbox() is not None and not (m.size == ref.size and m.tobytes() == ref.tobytes())
    except Exception:
        return False


class Pintor:
    """Desenha linhas de células numa imagem. Não conhece o X11 (dá para testar sozinho)."""

    def __init__(self, colunas, linhas, fonte_pt, fg, bg, pad, familia=None):
        self.fg, self.bg, self.pad = fg, bg, pad
        self.sel_bg, self.sel_fg = "#33467c", fg
        self.cor_cursor = None    # None = fg
        self.faixa = ()           # cores da tirinha pixel no respiro de cima
        self.barra = None         # (início, tamanho) em fração: posição no histórico
        self.extras = []          # retângulos sujos fora da grade de células
        self.familia = familia or os.environ.get("JFONTE", "monospace")
        self.branco = ((fg, bg, False, False, False, False), " ", None)
        self.runs = {}            # y -> runs atuais (para repintar sem o cliente)
        self.selecao = {}         # y -> (c0, c1)
        self.cursor_pos = None    # (x, y, forma)
        self.sujas = {}           # y -> [c0, c1] células alteradas desde o último envio
        self.tudo = True
        self._cel = {}            # y -> células já desenhadas (para o diff)
        self._caminhos, self._abertas = {}, {}
        self._fontes_fb, self._escolhas, self._glifos = [], {}, {}
        self.ladrilhos = {}       # caractere (plano 16) -> pedaço RGBA de imagem (Sixel)
        self.mudar_fonte(fonte_pt)
        self.ajustar(colunas * self.cw + 2 * pad, linhas * self.ch + 2 * pad)

    # ── fontes ──
    def mudar_fonte(self, pt):
        self.px = max(6, round(pt * PT_PARA_PX))
        fontes = {}
        for neg in (False, True):
            for ita in (False, True):
                if (neg, ita) not in self._caminhos:
                    self._caminhos[(neg, ita)] = _caminho_fonte(self.familia, neg, ita)
                fontes[(neg, ita)] = self._abre(self._caminhos[(neg, ita)], self.px)
        base = fontes[(False, False)] or ImageFont.load_default(size=self.px)
        self.fontes = {k: (v or base) for k, v in fontes.items()}
        self.fontes[(False, False)] = base
        self.cw = max(1, round(base.getlength("M")))
        asc, desc = base.getmetrics()
        self.asc, self.ch = asc, max(1, asc + desc)
        self._fontes_fb, self._escolhas, self._glifos, self._cel = [], {}, {}, {}

    def _abre(self, caminho, tam):
        if not caminho:
            return None
        k = (caminho, tam)
        if k not in self._abertas:
            try:
                self._abertas[k] = ImageFont.truetype(caminho, tam)
            except Exception:
                self._abertas[k] = None
        return self._abertas[k]

    def _fc(self, consulta):
        try:
            r = subprocess.run(["fc-match", "-s", "-f", "%{file}\n", consulta],
                               capture_output=True, text=True, timeout=3)
        except Exception:
            return []
        vistos = []
        for l in r.stdout.splitlines():
            if l and l not in vistos:
                vistos.append(l)
        return vistos[:12]

    def _fonte_para(self, ch, neg, ita):
        """(fonte, é_colorida) que tem o glifo de ch: a principal, uma de fallback já aberta, ou uma achada no fontconfig."""
        k = (ch, neg, ita)
        r = self._escolhas.get(k)
        if r is None:
            r = self._escolhas[k] = self._escolhe(ch, neg, ita)
        return r

    def _escolhe(self, ch, neg, ita):
        base = self.fontes[(neg, ita)]
        cp = ord(ch)
        if cp < 0x80 or _tem(base, ch):
            return base, False
        for f in self._fontes_fb:
            if _tem(f, ch):
                return f, False
        emoji = cp >= 0x1F000 or 0x2600 <= cp <= 0x27BF or 0x2B00 <= cp <= 0x2BFF
        consultas = [f"monospace:charset={cp:x}", f":charset={cp:x}"]
        if emoji:
            consultas.insert(0, f":charset={cp:x}:color=true")
        for consulta in consultas:
            for caminho in self._fc(consulta):
                baixo = caminho.lower()
                if "emoji" in baixo and "color" in baixo:      # bitmap colorido: o cmap não dá para testar aqui
                    f = self._abre(caminho, EMOJI_PX)
                    if f and emoji:
                        return f, True
                    continue
                f = self._abre(caminho, self.px)
                if f and _tem(f, ch):
                    self._fontes_fb.append(f)
                    return f, False
        return base, False      # ninguém tem: fica o "quadrado" da fonte principal

    def _render(self, c, neg, ita, w):
        """Glifo de c em w células: ("m", máscara L) ou ("c", rgb, alfa) para emoji colorido."""
        W, ch = self.cw * w, self.ch
        fonte, cor = self._fonte_para(c[0], neg, ita)
        if cor:
            tmp = Image.new("RGBA", (200, 180), (0, 0, 0, 0))
            try:
                ImageDraw.Draw(tmp).text((0, 0), c[0], font=fonte, embedded_color=True)
            except Exception:
                return None
            bb = tmp.getbbox()
            if not bb:
                return None
            tmp = tmp.crop(bb)
            s = min(W / tmp.width, ch / tmp.height)
            tmp = tmp.resize((max(1, int(tmp.width * s)), max(1, int(tmp.height * s))), Image.LANCZOS)
            img = Image.new("RGBA", (W, ch), (0, 0, 0, 0))
            img.paste(tmp, ((W - tmp.width) // 2, (ch - tmp.height) // 2))
            return ("c", img.convert("RGB"), img.getchannel("A"))
        tmp = Image.new("L", (W * 3, ch * 2), 0)
        try:   # âncora na linha de base: fontes de tamanhos diferentes alinham no mesmo chão
            ImageDraw.Draw(tmp).text((0, self.asc), c, font=fonte, fill=255, anchor="ls")
        except Exception:
            return None
        if fonte is not self.fontes[(neg, ita)]:     # ícone de fallback mais largo que a célula: encolhe
            bb = tmp.getbbox()
            if bb and bb[2] > W:
                f = W / bb[2]
                esc = tmp.resize((max(1, int(tmp.width * f)), max(1, int(tmp.height * f))), Image.LANCZOS)
                tmp = Image.new("L", (W * 3, ch * 2), 0)
                tmp.paste(esc, (0, int(self.asc - self.asc * f)))
        return ("m", tmp.crop((0, 0, W, ch)))

    def _cola(self, c, fg, neg, ita, w, x, top):
        k = (c, neg, ita, w)
        g = self._glifos.get(k, 0)
        if g == 0:
            if len(self._glifos) > 6000:
                self._glifos.clear()
            g = self._glifos[k] = self._render(c, neg, ita, w)
        if g is None:
            return
        if g[0] == "m":
            self.fb.paste(fg, (x, top), g[1])
        else:
            self.fb.paste(g[1], (x, top), g[2])

    def _cola_ladrilho(self, c, x, top, y, col):
        img = self.ladrilhos[c]
        if img.size != (self.cw, self.ch):      # zoom depois de desenhada: acompanha a célula
            img = img.resize((self.cw, self.ch), Image.LANCZOS)
        self.fb.paste(img, (x, top), img)
        sel = self.selecao.get(y)
        if sel and sel[0] <= col <= sel[1]:
            self.fb.paste(self.sel_bg, (x, top, x + self.cw, top + self.ch), Image.new("L", img.size, 110))

    # ── área ──
    def ajustar(self, w, h):
        """Nova área em pixels -> (linhas, colunas) que cabem."""
        self.larg, self.alt = max(1, w), max(1, h)
        self.colunas = max(1, (self.larg - 2 * self.pad) // self.cw)
        self.linhas = max(1, (self.alt - 2 * self.pad) // self.ch)
        self.fb = Image.new("RGB", (self.larg, self.alt), self.bg)
        self.draw = ImageDraw.Draw(self.fb)
        self._cel = {}
        for y in range(self.linhas):
            self._pinta(y)
        self.sujas.clear()
        self.tudo = True
        self.extras = []
        if self.faixa or self.barra:
            self.enfeitar()
        return self.linhas, self.colunas

    # ── enfeites no respiro (nunca cobrem texto) ──
    def enfeitar(self):
        if self.pad < 6:
            return
        d, pad = self.draw, self.pad
        for i, cor in enumerate(self.faixa):
            d.rectangle([pad + i * 10, 2, pad + i * 10 + 9, 4], fill=cor)
        x, h = self.larg - 5, max(1, self.alt - 2 * pad)
        d.rectangle([x, pad, x + 3, pad + h - 1], fill=self.bg)
        if self.barra:
            ini, tam = self.barra
            y = pad + int(h * ini)
            d.rectangle([x, y, x + 3, y + max(6, int(h * tam)) - 1], fill=self.cor_cursor or self.fg)
        self.extras = [(x, pad, 4, h)]
        if self.faixa:
            self.extras.append((pad, 2, len(self.faixa) * 10, 3))

    def definir_barra(self, pos):
        if pos != self.barra:
            self.barra = pos
            self.enfeitar()

    def celula(self, x, y, cor=None, dy=0, forma=None):
        """Imagem de uma célula já pintada, para as animações. forma="block": desenha o cursor."""
        linha = self._cel[y]
        (fg, bg, neg, ita, _s, _r), c, _ = linha[x]
        w = 2 if x + 1 < len(linha) and linha[x + 1][1] == "" else 1
        if forma == "block":
            fg, bg = bg, self.cor_cursor or self.fg
        img = Image.new("RGB", (self.cw * w, self.ch), bg)
        g = self._glifos.get((c, neg, ita, w)) if c and c != " " else None
        if g and g[0] == "m":
            img.paste(cor or fg, (0, dy), g[1])
        elif g:
            img.paste(g[1], (0, dy), g[2])
        return img

    def desenhar_linha(self, y, runs):
        self.runs[y] = runs
        self._pinta(y)

    def definir_selecao(self, faixas):
        antigas = set(self.selecao)
        self.selecao = dict(faixas)
        for y in antigas | set(self.selecao):
            self._pinta(y)

    def definir_cursor(self, x, y, forma):
        antigo = self.cursor_pos
        self.cursor_pos = (x, y, forma) if forma else None
        for pos in (antigo, self.cursor_pos):
            if pos:
                self._pinta(pos[1])

    def retangulos(self):
        """Dano acumulado -> retângulos (x, y, w, h) em pixels; linhas vizinhas viram um bloco só."""
        res, ys, i = [], sorted(self.sujas), 0
        while i < len(ys):
            j = i
            while j + 1 < len(ys) and ys[j + 1] == ys[j] + 1:
                j += 1
            c0 = min(self.sujas[y][0] for y in ys[i:j + 1])
            c1 = max(self.sujas[y][1] for y in ys[i:j + 1])
            x, top = self.pad + c0 * self.cw, self.pad + ys[i] * self.ch
            w = min((c1 - c0 + 1) * self.cw, self.larg - x)
            h = min((ys[j] - ys[i] + 1) * self.ch, self.alt - top)
            if w > 0 and h > 0:
                res.append((x, top, w, h))
            i = j + 1
        return res

    # ── pintura ──
    def _cel_linha(self, y):
        n = self.colunas
        sel = self.selecao.get(y)
        cel = []
        for key, texto in self.runs.get(y, []):
            k0 = (key[0], key[1], bool(key[2]), bool(key[3]), bool(key[4]), bool(key[5]))
            for c in celulas(texto):
                x = len(cel)
                if x >= n:
                    break
                k = (self.sel_fg, self.sel_bg) + k0[2:] if sel and sel[0] <= x <= sel[1] else k0
                cel.append((k, c, None))
            if len(cel) >= n:
                break
        while len(cel) < n:
            cel.append(self.branco)
        cp = self.cursor_pos
        if cp and cp[1] == y and cp[0] < n:
            k, c, _ = cel[cp[0]]
            cel[cp[0]] = (k, c, cp[2])
        return cel

    def _pinta(self, y):
        if not 0 <= y < self.linhas:
            return
        n = self.colunas
        new = self._cel_linha(y)
        old = self._cel.get(y)
        if old is None or len(old) != n:
            x0, x1 = 0, n - 1
        else:                      # só o trecho que mudou
            dif = [i for i in range(n) if old[i] != new[i]]
            if not dif:
                return
            x0, x1 = dif[0], dif[-1]
        while x0 > 0 and new[x0][1] == "":            # não corta caractere largo ao meio
            x0 -= 1
        while x1 + 1 < n and new[x1 + 1][1] == "":
            x1 += 1
        self._cel[y] = new
        d, cw, ch = self.draw, self.cw, self.ch
        top = self.pad + y * ch
        d.rectangle([self.pad + x0 * cw, top, self.pad + (x1 + 1) * cw - 1, top + ch - 1], fill=self.bg)
        x = x0
        while x <= x1:
            key = new[x][0]
            j = x
            while j + 1 <= x1 and new[j + 1][0] == key:
                j += 1
            fg, bg, neg, ita, sub, ris = key
            px, w = self.pad + x * cw, (j - x + 1) * cw
            if bg != self.bg:
                d.rectangle([px, top, px + w - 1, top + ch - 1], fill=bg)
            for i in range(x, j + 1):
                c = new[i][1]
                if c >= "\U00100000" and c[0] in self.ladrilhos:
                    self._cola_ladrilho(c[0], self.pad + i * cw, top, y, i)
                elif c and c != " ":
                    larg = 2 if i + 1 < n and new[i + 1][1] == "" else 1
                    self._cola(c, fg, neg, ita, larg, self.pad + i * cw, top)
            if sub:
                d.line([(px, top + self.asc + 1), (px + w - 1, top + self.asc + 1)], fill=fg)
            if ris:
                d.line([(px, top + int(self.asc * 0.6)), (px + w - 1, top + int(self.asc * 0.6))], fill=fg)
            x = j + 1
        for i in range(x0, x1 + 1):
            forma = new[i][2]
            if forma:
                cx, cor = self.pad + i * cw, self.cor_cursor or self.fg
                if forma == "block":
                    (_fg, bg, neg, ita, _s, _r), c, _ = new[i]
                    larg = 2 if i + 1 < n and new[i + 1][1] == "" else 1
                    d.rectangle([cx, top, cx + larg * cw - 1, top + ch - 1], fill=cor)
                    if c and c != " " and c < "\U00100000":
                        self._cola(c, bg, neg, ita, larg, cx, top)
                elif forma == "bar":
                    d.rectangle([cx, top, cx + 1, top + ch - 1], fill=cor)
                else:
                    d.rectangle([cx, top + ch - 2, cx + cw - 1, top + ch - 1], fill=cor)
        s = self.sujas.get(y)
        if s:
            s[0], s[1] = min(s[0], x0), max(s[1], x1)
        else:
            self.sujas[y] = [x0, x1]


# ── teclado: keysym X11 -> (nome estilo Tk, caractere) ──────────────────────
_ESPECIAIS = {0xff0d: "Return", 0xff8d: "KP_Enter", 0xff08: "BackSpace", 0xff09: "Tab",
              0xfe20: "ISO_Left_Tab", 0xff1b: "Escape", 0xff63: "Insert", 0xffff: "Delete",
              0xff55: "Prior", 0xff56: "Next", 0xff50: "Home", 0xff57: "End",
              0xff52: "Up", 0xff54: "Down", 0xff51: "Left", 0xff53: "Right",
          0x1008ff11: "XF86AudioLowerVolume", 0x1008ff12: "XF86AudioMute", 0x1008ff13: "XF86AudioRaiseVolume",
          0x1008ff02: "XF86MonBrightnessUp", 0x1008ff03: "XF86MonBrightnessDown"}
_ESPECIAIS.update({0xffbe + i: f"F{i + 1}" for i in range(12)})
_MODIF = {0xffe1: "Shift_L", 0xffe2: "Shift_R", 0xffe3: "Control_L", 0xffe4: "Control_R",
          0xffe5: "Caps_Lock", 0xffe7: "Meta_L", 0xffe8: "Meta_R", 0xffe9: "Alt_L", 0xffea: "Alt_R",
          0xffeb: "Super_L", 0xffec: "Super_R", 0xff7f: "Num_Lock", 0xff14: "Scroll_Lock",
          0xfe03: "ISO_Level3_Shift", 0xff7e: "Mode_switch"}
_NOMES_MODIF = set(_MODIF.values())
_KP_OPS = {0xffaa: "*", 0xffab: "+", 0xffad: "-", 0xffae: ".", 0xffaf: "/"}
# teclas mortas (ABNT2: ´ ` ~ ^ ¨ ç): combinante e forma isolada
_MORTAS = {0xfe50: "\u0300", 0xfe51: "\u0301", 0xfe52: "\u0302", 0xfe53: "\u0303",
           0xfe57: "\u0308", 0xfe5b: "\u0327"}
_ISOLADA = {"\u0300": "`", "\u0301": "\u00b4", "\u0302": "^", "\u0303": "~",
            "\u0308": "\u00a8", "\u0327": "\u00b8"}


def traduzir_keysym(ks):
    if ks in _MODIF:
        return _MODIF[ks], ""
    if ks in _ESPECIAIS:
        return _ESPECIAIS[ks], ""
    if 0xffb0 <= ks <= 0xffb9:
        return f"KP_{ks - 0xffb0}", str(ks - 0xffb0)
    if ks in _KP_OPS:
        return "KP_" + _KP_OPS[ks], _KP_OPS[ks]
    if 0x20 <= ks <= 0x7e or 0xa0 <= ks <= 0xff:
        c = chr(ks)
        return ("space" if c == " " else c), c
    if ks & 0xff000000 == 0x01000000:
        c = chr(ks & 0xffffff)
        return c, c
    return "", ""


class Evento:
    """Imita o evento do Tk: keysym, char, state, x, y, num, delta."""

    def __init__(self, **kw):
        self.keysym, self.char, self.state = "", "", 0
        self.x = self.y = self.num = self.delta = 0
        self.__dict__.update(kw)


_MODS_N = 0xF8     # Mod1..Mod5 (Alt, NumLock, AltGr...). Shift/Lock/Control ficam de fora de propósito.


def resolver_tecla(kc, st, consulta):
    """(keysym, nome, char, state) onde state sai SEM os modificadores que a tradução consumiu.
    AltGr (nível 3) é consumido pelo layout para gerar o caractere; então "/" com AltGr chega
    como "/" sem Mod5/Mod1 no state, e o Alt de verdade (não consumido) continua lá.
    Shift/Lock/Control são mantidos: o JTerm precisa deles (Ctrl+Shift+C, Shift+Tab, setas com Shift)."""
    ks, consumido = consulta(kc, st)
    nome, ch = traduzir_keysym(ks)
    return ks, nome, ch, st & ~(consumido & _MODS_N)


class _Xkb:
    """Tradução de tecla pelo XKB (a mesma do xterm): grupo, nível 3, Shift, NumLock, Caps.
    Usa uma conexão própria via libX11 (ctypes); devolve (keysym, modificadores consumidos)."""

    def __init__(self, ct, lib, dpy):
        self.ct, self.lib, self.dpy = ct, lib, dpy

    @classmethod
    def criar(cls):
        try:
            import ctypes as ct
            lib = ct.CDLL("libX11.so.6")
            lib.XOpenDisplay.restype = ct.c_void_p
            lib.XOpenDisplay.argtypes = [ct.c_char_p]
            lib.XCloseDisplay.argtypes = [ct.c_void_p]
            lib.XkbLookupKeySym.restype = ct.c_int
            lib.XkbLookupKeySym.argtypes = [ct.c_void_p, ct.c_ubyte, ct.c_uint,
                                            ct.POINTER(ct.c_uint), ct.POINTER(ct.c_ulong)]
            dpy = lib.XOpenDisplay(None)
            return cls(ct, lib, dpy) if dpy else None
        except Exception:
            return None

    def __call__(self, kc, st):
        ct = self.ct
        mods, ks = ct.c_uint(0), ct.c_ulong(0)
        if not self.lib.XkbLookupKeySym(self.dpy, kc & 0xff, st & 0xffff, ct.byref(mods), ct.byref(ks)):
            return 0, 0
        return ks.value, mods.value

    def fechar(self):
        try:
            self.lib.XCloseDisplay(self.dpy)
        except Exception:
            pass


class Grade:
    _vivas = []     # grades deste processo (colar entre painéis do JDesk)
    # animações (desligadas por padrão): só mexem no que vai para a tela, nunca nas células
    animar = False
    _rol = None           # rolagem em curso: (deslocamento_px, início)
    _rol_pend, _rol_t = 0, 0.0
    _rolo = None          # pixmap auxiliar da rolagem
    _queda = _desliza = _cur_ant = None
    _sobras = ()          # retângulos com animação por cima, a restaurar
    _acorda = _recopiar = False
    _ultimo = 0.0         # hora do último quadro de animação

    def __init__(self, titulo="JGrid", colunas=80, linhas=24, fonte_pt=12,
                 fg="#a9b1d6", bg="#1a1b26", pad=8, classe=("jgrid", "JGrid"), pai=None):
        """pai: id de uma janela X11 já existente; a grade vira filha dela (sem laço próprio: use passo())."""
        try:
            from Xlib import X, Xatom, Xutil, display as xdisplay
        except ImportError as exc:
            raise JGridErro("python-xlib não está instalado (pip install python-xlib)") from exc
        if not os.environ.get("DISPLAY"):
            raise JGridErro("sem display: a variável DISPLAY não está definida (rode dentro de uma sessão X11)")
        try:
            self.X, self.Xatom, self.Xutil = X, Xatom, Xutil
            self.d = xdisplay.Display()
        except Exception as exc:
            raise JGridErro(f"não consegui abrir o display X ({os.environ['DISPLAY']}): "
                            f"{type(exc).__name__}: {exc}") from exc
        scr = self.d.screen()
        self.p = Pintor(colunas, linhas, fonte_pt, fg, bg, pad)
        self.cb, self._timers, self._tid = {}, [], 0
        self._fila, self._donos, self._morta = [], {}, None
        self._clique = (0.0, 0, 0, 0)
        self._sair = False
        self._fechada = False
        self._depth = scr.root_depth
        # sem fundo: o servidor não apaga a janela (nem em resize); quem pinta somos nós, pelo pixmap
        mae = scr.root if pai is None else self.d.create_resource_object("window", pai)
        self.janela = mae.create_window(
            0, 0, self.p.larg, self.p.alt, 0, scr.root_depth, X.InputOutput, X.CopyFromParent,
            background_pixmap=X.NONE,
            event_mask=(X.ExposureMask | X.KeyPressMask | X.ButtonPressMask | X.ButtonReleaseMask
                        | X.PointerMotionMask | X.StructureNotifyMask | X.FocusChangeMask))
        # sem NoExpose a cada copy_area: nas animações isso faria o laço girar sem dormir
        self.gc = self.janela.create_gc(graphics_exposures=False)
        self.pix = None
        self._nova_pixmap()
        self.janela.set_wm_class(*classe)
        self._wm_delete = self._a("WM_DELETE_WINDOW")
        self.janela.set_wm_protocols([self._wm_delete])
        self.titulo(titulo)
        self._hints()
        self._xkb = None
        self._prepara_teclado()
        Grade._vivas.append(self)

    # ── API ──
    @property
    def colunas(self):
        return self.p.colunas

    @property
    def linhas(self):
        return self.p.linhas

    def ligar(self, nome, fn):
        self.cb[nome] = fn

    def titulo(self, texto):
        self.janela.set_wm_name(texto)
        self.janela.change_property(self._a("_NET_WM_NAME"), self._a("UTF8_STRING"), 8, texto.encode("utf-8"))

    def desenhar_linha(self, y, runs):
        self.p.desenhar_linha(y, runs)

    def cursor(self, x, y, forma):
        if forma:
            ant = self._cur_ant
            if self.animar and ant and ant != (x, y) and abs(ant[1] - y) <= 1:
                self._desliza = (ant, time.monotonic())
            self._cur_ant = (x, y)
        self.p.definir_cursor(x, y, forma)

    def rolar(self, n):
        """O conteúdo subiu n linhas (n < 0: desceu). Chamar depois de desenhar o quadro novo."""
        if not self.animar or not n:
            return
        agora = time.monotonic()
        recente, self._rol_t = agora - self._rol_t < 0.12, agora
        if recente:             # enxurrada de saída: mostra na hora, sem animar
            self._recopiar = self._recopiar or self._rol is not None
            self._rol, self._rol_pend = None, 0
        else:
            self._rol_pend = n

    def cair(self, x, y):
        """A letra recém-ecoada em (x, y) cai no lugar."""
        linha = self.p._cel.get(y)
        if self.animar and linha and 0 <= x < len(linha):
            self._queda = (x, y, linha[x][1], time.monotonic())

    def selecao(self, faixas):
        self.p.definir_selecao(faixas)

    def mudar_fonte(self, pt):
        self.p.mudar_fonte(pt)
        self._hints()
        self._redimensionou(self.p.larg, self.p.alt)

    def depois(self, ms, fn, *args):
        self._tid += 1
        self._timers.append([time.monotonic() + ms / 1000, self._tid, fn, args])
        return self._tid

    def cancelar(self, tid):
        self._timers = [t for t in self._timers if t[1] != tid]

    def sair(self):
        self._sair = True

    def dono(self, nome, fn_texto):
        """Passa a ser o dono de PRIMARY/CLIPBOARD; fn_texto() devolve o texto quando alguém pedir."""
        a = self._a(nome)
        self.janela.set_selection_owner(a, self.X.CurrentTime)   # (é método da Window; o Display não tem)
        self._donos[a] = fn_texto
        self.d.flush()                                           # o dono precisa valer ANTES de alguém pedir

    def largar(self, nome):
        """Larga a posse de PRIMARY/CLIPBOARD de verdade (só se ainda somos o dono: nunca rouba de outro)."""
        a = self._a(nome)
        if self._donos.pop(a, None) is None:
            return
        try:
            dono = self.d.get_selection_owner(a)
            if dono != self.X.NONE and getattr(dono, "id", dono) == self.janela.id:
                from Xlib.protocol import request
                request.SetSelectionOwner(display=self.d.display, window=self.X.NONE,
                                          selection=a, time=self.X.CurrentTime)   # sem dono
                self.d.flush()
        except Exception:
            traceback.print_exc(file=sys.stderr)

    def colar(self, nome="CLIPBOARD"):
        X = self.X
        a = self._a(nome)
        # Dono no mesmo processo (outro painel): pedir pelo X travaria, pois o laço é um só.
        for g in [self] + [o for o in Grade._vivas if o is not self]:
            fn = g._donos.get(a)
            if fn is None:
                continue
            dono = self.d.get_selection_owner(a)
            if getattr(dono, "id", dono) == g.janela.id:
                return fn()
        prop = self._a("JGRID_COLAR")
        self.janela.delete_property(prop)
        self.janela.convert_selection(a, self._a("UTF8_STRING"), prop, X.CurrentTime)
        self.d.flush()
        fim = time.monotonic() + 0.6
        while time.monotonic() < fim:
            while self.d.pending_events():
                ev = self.d.next_event()
                if ev.type == X.SelectionNotify:
                    if ev.property == X.NONE:
                        return None
                    r = self.janela.get_full_property(prop, X.AnyPropertyType)
                    self.janela.delete_property(prop)
                    if r is None:
                        return None
                    v = r.value
                    if isinstance(v, str):
                        v = v.encode("latin-1", "replace")
                    return bytes(v).decode("utf-8", "replace")
                self._fila.append(ev)
            select.select([self.d.fileno()], [], [], 0.05)
        return None

    def mapear(self):
        self.janela.map()
        self.d.flush()

    def redimensionar(self, w, h):
        """Modo filha: o dono da janela mãe informa a nova área em pixels."""
        if self._fechada or w <= 1 or h <= 1 or (w, h) == (self.p.larg, self.p.alt):
            return
        self.janela.configure(width=w, height=h)
        self._redimensionou(w, h)

    def passo(self):
        """Uma volta do laço sem bloquear: eventos, timers e desenho."""
        if self._fechada:
            return
        while self._fila:
            self._trata_seguro(self._fila.pop(0))
        while not self._fechada and self.d.pending_events():
            self._trata_seguro(self.d.next_event())
        if not self._fechada:
            self._timers_vencidos()
        if not self._fechada:
            try:
                self._flush()
            except Exception:
                # desenho/animação nunca pode matar o terminal: desliga a animação e segue
                traceback.print_exc(file=sys.stderr)
                self.animar = False
                self._rol = self._queda = self._desliza = None
                self._rol_pend, self._sobras, self._recopiar = 0, (), False
            self.d.flush()      # respostas de seleção, dono etc. saem antes de bloquear (Firefox desiste em 500 ms)

    def fechar(self):
        if self._fechada:
            return
        self._fechada = self._sair = True
        if self in Grade._vivas:
            Grade._vivas.remove(self)
        if self._xkb:
            self._xkb.fechar()
        try:
            self.janela.destroy()
            self.d.close()
        except Exception:
            pass

    def executar(self):
        self.mapear()
        fd = self.d.fileno()
        try:
            while not self._sair:
                self.passo()
                if self._fila or self.d.pending_events():
                    continue
                prox = min((t[0] for t in self._timers), default=None)
                espera = 0.5 if prox is None else max(0.0, prox - time.monotonic())
                select.select([fd], [], [], min(espera, 0.5))
        finally:
            self.fechar()

    # ── internos ──
    def _a(self, nome):
        return self.d.intern_atom(nome)

    def _hints(self):
        p, Xu = self.p, self.Xutil
        self.janela.set_wm_normal_hints(
            flags=Xu.PMinSize | Xu.PResizeInc | Xu.PBaseSize,
            min_width=20 * p.cw + 2 * p.pad, min_height=5 * p.ch + 2 * p.pad,
            base_width=2 * p.pad, base_height=2 * p.pad, width_inc=p.cw, height_inc=p.ch)

    def _chama(self, nome, ev):
        fn = self.cb.get(nome)
        if fn is None:
            return None
        try:
            return fn(ev)
        except Exception:
            traceback.print_exc(file=sys.stderr)   # o laço de eventos nunca pode morrer por um callback

    def _timers_vencidos(self):
        agora = time.monotonic()
        prontos = sorted((t for t in self._timers if t[0] <= agora), key=lambda t: t[0])
        if prontos:
            self._timers = [t for t in self._timers if t[0] > agora]
        for _, _, fn, args in prontos:
            try:
                fn(*args)
            except Exception:
                traceback.print_exc(file=sys.stderr)

    def _nova_pixmap(self):
        if self._rolo is not None:
            self._rolo.free()
        self._rolo = self._rol = self._queda = self._desliza = self._cur_ant = None
        self._rol_pend, self._sobras = 0, ()
        if self.pix is not None:
            try:
                self.pix.free()
            except Exception:
                pass
        self.pix = self.janela.create_pixmap(self.p.larg, self.p.alt, self._depth)

    def _envia(self, x, y, w, h):
        """Sobe um retângulo do framebuffer para o PIXMAP (invisível; sem dano na janela)."""
        maximo = self.d.display.info.max_request_length * 4 - 64
        por_vez = max(1, maximo // (w * 4))
        for y0 in range(0, h, por_vez):
            hh = min(por_vez, h - y0)
            parte = self.p.fb.crop((x, y + y0, x + w, y + y0 + hh))
            self.pix.put_image(self.gc, x, y + y0, w, hh, self.X.ZPixmap, self._depth, 0,
                               parte.tobytes("raw", "BGRX"))

    def _flush(self):
        p = self.p
        n, self._rol_pend = self._rol_pend, 0
        if n and not p.tudo:
            self._prepara_rolagem(n)          # guarda as linhas que vão sair, antes do upload
        if p.tudo:
            rets = [(0, 0, p.larg, p.alt)]
            self._rol, self._sobras = None, ()
        else:
            rets = (p.retangulos() if p.sujas else []) + p.extras
        if self._rol or self._recopiar:       # o que tinha animação por cima volta ao normal
            rets += self._sobras
            self._sobras = ()
        for r in rets:
            self._envia(*r)
        p.tudo, p.extras = False, []
        p.sujas.clear()
        agora = time.monotonic()
        animando = self._rol or self._queda or self._desliza or self._sobras
        if animando and not rets and not self._recopiar and agora - self._ultimo < 0.015:
            pass                              # nada novo e ainda não é hora do próximo quadro
        elif self._rol:
            self._ultimo = agora
            self._quadro_rolagem(bool(rets))
        else:
            self._ultimo = agora
            if self._recopiar:
                rets.append((0, 0, p.larg, p.alt))
            self._recopiar = False
            rets += self._sobrepor()
            if rets:
                # UM copy_area por ciclo: a janela (e o compositor) enxerga a atualização inteira de uma vez
                ux, uy = min(r[0] for r in rets), min(r[1] for r in rets)
                uw = max(r[0] + r[2] for r in rets) - ux
                uh = max(r[1] + r[3] for r in rets) - uy
                self.janela.copy_area(self.gc, self.pix, ux, uy, uw, uh, ux, uy)
        self.d.flush()
        if (self._rol or self._queda or self._desliza or self._sobras) and not self._acorda:
            self._acorda = True
            self.depois(16, self._acordou)

    def _acordou(self):
        self._acorda = False      # o próximo passo() chama _flush e desenha o quadro

    # ── rolagem: tudo é cópia dentro do servidor, nenhum pixel reenviado por quadro ──
    def _area_texto(self):
        p = self.p
        return p.pad, p.larg - p.pad, p.linhas * p.ch      # y, largura (sem a barra), altura

    def _prepara_rolagem(self, n):
        p = self.p
        y, w, h = self._area_texto()
        s = min(abs(n), max(1, p.linhas // 2)) * p.ch
        if s >= h or w <= 0:
            return
        if self._rolo is None:
            self._rolo = self.janela.create_pixmap(p.larg, p.alt * 2, self._depth)
        if n > 0:     # sobe: [linhas antigas do topo][quadro novo]
            self._rolo.copy_area(self.gc, self.pix, 0, y, w, s, 0, 0)
            self._rol = (s, time.monotonic())
        else:         # desce: [quadro novo][linhas antigas do fim]
            self._rolo.copy_area(self.gc, self.pix, 0, y + h - s, w, s, 0, h)
            self._rol = (-s, time.monotonic())
        self._queda = self._desliza = None

    def _quadro_rolagem(self, mudou):
        s, t0 = self._rol
        y, w, h = self._area_texto()
        if mudou:
            self._rolo.copy_area(self.gc, self.pix, 0, y, w, h, 0, max(0, s))
        t = min(1.0, (time.monotonic() - t0) / 0.09)
        e = 1 - (1 - t) ** 3
        off = round(s * e) if s > 0 else round(-s * (1 - e))
        self.janela.copy_area(self.gc, self._rolo, 0, off, w, h, 0, y)
        if t >= 1:
            self._rol = None
            self.janela.copy_area(self.gc, self.pix, 0, 0, self.p.larg, self.p.alt, 0, 0)

    # ── letra caindo e cursor deslizando: só um pedacinho por quadro ──
    def _ret_cel(self, x, y, larg=1):
        p = self.p
        return p.pad + x * p.cw, p.pad + y * p.ch, larg * p.cw, p.ch

    def _poe(self, img, x, y):
        # fatiado como o _envia: um PutImage só estoura o tamanho máximo de pedido do X11
        # (o campo de comprimento é CARD16) quando o retângulo da animação fica grande
        maximo = self.d.display.info.max_request_length * 4 - 64
        por_vez = max(1, maximo // (img.width * 4))
        for y0 in range(0, img.height, por_vez):
            hh = min(por_vez, img.height - y0)
            parte = img.crop((0, y0, img.width, y0 + hh))
            self.pix.put_image(self.gc, x, y + y0, img.width, hh, self.X.ZPixmap, self._depth, 0,
                               parte.tobytes("raw", "BGRX"))

    def _sobrepor(self):
        p, agora = self.p, time.monotonic()
        velhos, novos = list(self._sobras), []
        for r in velhos:
            self._envia(*r)
        if self._queda:
            x, y, c, t0 = self._queda
            linha = p._cel.get(y)
            t = (agora - t0) / 0.1
            if t >= 1 or not linha or x >= len(linha) or linha[x][1] != c:
                self._queda = None
            else:
                e = 1 - (1 - t) ** 3
                a, b = (bytes.fromhex(v[1:]) for v in (p.cor_cursor or p.fg, linha[x][0][0]))
                cor = tuple(round(i + (j - i) * e) for i, j in zip(a, b))
                img = p.celula(x, y, cor=cor, dy=-round(p.ch * 0.45 * (1 - e)))
                px, py = self._ret_cel(x, y)[:2]
                self._poe(img, px, py)
                novos.append((px, py, img.width, img.height))
        if self._desliza:
            (x0, y0), t0 = self._desliza
            cp = p.cursor_pos
            t = (agora - t0) / 0.07
            # o cursor pode ter fugido para longe depois do início (Enter + enxurrada de saída
            # dentro dos 70 ms): deslizar só vale para vizinho, senão o retângulo vira a tela
            if (t >= 1 or not cp or not p._cel.get(cp[1]) or max(x0, cp[0]) >= p.colunas
                    or y0 >= p.linhas or abs(cp[1] - y0) > 1 or abs(cp[0] - x0) > 8):
                self._desliza = None
            else:
                x1, y1, forma = cp
                e = 1 - (1 - t) ** 3
                bx, by = min(x0, x1), min(y0, y1)
                rx, ry = self._ret_cel(bx, by)[:2]
                rw = min(p.larg - rx, (abs(x1 - x0) + 1) * p.cw)
                rh = min(p.alt - ry, (abs(y1 - y0) + 1) * p.ch)
                img = p.fb.crop((rx, ry, rx + rw, ry + rh))
                img.paste(p.celula(x1, y1), ((x1 - bx) * p.cw, (y1 - by) * p.ch))    # destino sem cursor
                cx = round((x0 + (x1 - x0) * e - bx) * p.cw)
                cy = round((y0 + (y1 - y0) * e - by) * p.ch)
                larg, topo = {"bar": (2, 0), "underline": (p.cw, p.ch - 2)}.get(forma, (p.cw, 0))
                ImageDraw.Draw(img).rectangle([cx, cy + topo, cx + larg - 1, cy + p.ch - 1],
                                              fill=p.cor_cursor or p.fg)
                self._poe(img, rx, ry)
                novos.append((rx, ry, rw, rh))
        self._sobras = tuple(novos)
        return velhos + novos

    def _redimensionou(self, w, h):
        lin, col = self.p.ajustar(w, h)
        self._nova_pixmap()
        self._chama("tamanho", Evento(linhas=lin, colunas=col))

    def _trata_seguro(self, ev):
        try:
            self._trata(ev)
        except Exception:
            traceback.print_exc(file=sys.stderr)    # um evento ruim não derruba o terminal

    def _trata(self, ev):
        X, t = self.X, ev.type
        if t == X.Expose:
            if self.pix is not None and not self.p.tudo:   # o pixmap já tem a imagem: só copia o pedaço
                self.janela.copy_area(self.gc, self.pix, ev.x, ev.y, ev.width, ev.height, ev.x, ev.y)
        elif t == X.ConfigureNotify:
            if (ev.width, ev.height) != (self.p.larg, self.p.alt):
                self._redimensionou(ev.width, ev.height)
        elif t == X.KeyPress:
            self._tecla(ev)
        elif t == X.ButtonPress:
            self._botao(ev)
        elif t == X.ButtonRelease:
            if ev.detail in (1, 2, 3):
                self._chama(f"solta{ev.detail}", Evento(x=ev.event_x, y=ev.event_y, state=ev.state, num=ev.detail))
        elif t == X.MotionNotify:
            e = Evento(x=ev.event_x, y=ev.event_y, state=ev.state)
            nome = ("arrasto1" if ev.state & X.Button1Mask else "arrasto2" if ev.state & X.Button2Mask
                    else "arrasto3" if ev.state & X.Button3Mask else "mov")
            self._chama(nome, e)
        elif t == X.FocusIn:
            self._chama("foco", Evento(detail=ev.detail))
        elif t == X.ClientMessage:
            if ev.client_type == self._a("WM_PROTOCOLS") and ev.data[1][0] == self._wm_delete:
                self._chama("fechar", Evento())
        elif t == X.MappingNotify:                      # layout trocado (setxkbmap): recarrega a tradução
            if ev.request == X.MappingKeyboard:
                self.d.refresh_keyboard_mapping(ev)
                self._prepara_teclado()
        elif t == X.SelectionRequest:
            self._responde_selecao(ev)
        elif t == X.SelectionClear:
            self._donos.pop(ev.atom, None)               # SelectionClear usa .atom (não .selection)
            self._chama("selecao_perdida", Evento(nome=self.d.get_atom_name(ev.atom)))

    def _prepara_teclado(self):
        if self._xkb:
            self._xkb.fechar()
        self._xkb = _Xkb.criar()
        self._consulta = self._consulta_xkb if self._xkb else self._consulta_xlib

    def _consulta_xkb(self, kc, st):
        ks, consumido = self._xkb(kc, st)
        return (ks, consumido) if ks else self._consulta_xlib(kc, st)

    def _consulta_xlib(self, kc, st):
        """Plano B sem XKB. Colunas do mapa X: 0/1 = grupo 1 nível 1/2, 2/3 = grupo 2, 4/5 = NÍVEL 3/4 (AltGr)."""
        X = self.X
        shift = bool(st & X.ShiftMask)
        base = self.d.keycode_to_keysym(kc, 0)
        if 0xff80 <= base <= 0xffbd and st & X.Mod2Mask:        # teclado numérico com NumLock
            return (self.d.keycode_to_keysym(kc, 0 if shift else 1) or base), X.Mod2Mask
        if st & X.LockMask and 0 < base < 0x250 and chr(base).isalpha():
            shift = not shift                                   # Caps Lock em letras
        s = 1 if shift else 0
        if st & X.Mod5Mask:
            ks = self.d.keycode_to_keysym(kc, 4 + s) or self.d.keycode_to_keysym(kc, 2 + s)
            if ks:
                return ks, X.Mod5Mask
        return (self.d.keycode_to_keysym(kc, s) or base), 0

    def _botao(self, ev):
        b = ev.detail
        e = Evento(x=ev.event_x, y=ev.event_y, state=ev.state, num=b)
        if b in (4, 5):
            self._chama("roda", e)
        elif b in (1, 2, 3):
            self._chama(f"press{b}", e)
            if b == 1:   # o Tk dispara Button-1 e depois Double/Triple-Button-1
                agora = time.monotonic()
                t0, x0, y0, n = self._clique
                n = n + 1 if (agora - t0 < 0.4 and abs(e.x - x0) < 5 and abs(e.y - y0) < 5 and n < 3) else 1
                self._clique = (agora, e.x, e.y, n)
                if n == 2:
                    self._chama("duplo1", e)
                elif n == 3:
                    self._chama("triplo1", e)

    def _tecla(self, ev):
        X = self.X
        kc, st0 = ev.detail, ev.state
        ks, nome, ch, st = resolver_tecla(kc, st0, self._consulta)
        if st0 & X.LockMask and not st0 & X.ShiftMask and ch.isalpha() and ch.islower():
            up = ch.upper()                                     # Caps Lock em letras, se o XKB ainda não aplicou
            if len(up) == 1:
                nome, ch = (up if nome == ch else nome), up

        if ks in _MORTAS:                                       # tecla morta: espera a próxima
            comb = _MORTAS[ks]
            if self._morta == comb:
                self._morta, nome, ch = None, "", _ISOLADA[comb]
            else:
                self._morta = comb
                return
        elif self._morta and nome not in _NOMES_MODIF:
            comb, self._morta = self._morta, None
            if ch == " ":
                ch = _ISOLADA[comb]
            elif ch.isalpha():
                n = unicodedata.normalize("NFC", ch + comb)
                ch = n if len(n) == 1 else _ISOLADA[comb] + ch
            elif ch:
                ch = _ISOLADA[comb] + ch

        if st & X.ControlMask and len(ch) == 1:                 # Ctrl+letra -> caractere de controle (como o Tk)
            o = ord(ch.lower()) if ch.isascii() and ch.isalpha() else ord(ch)
            if 97 <= o <= 122:
                ch = chr(o - 96)
            elif ch in "[\\]^_":
                ch = chr(ord(ch) - 64)
            else:
                ch = ""
        self._chama("tecla", Evento(keysym=nome, char=ch, state=st, bruto=st0, x=ev.event_x, y=ev.event_y))

    def _responde_selecao(self, ev):
        X, Xatom = self.X, self.Xatom
        fn = self._donos.get(ev.selection)
        prop, ok = ev.property or ev.target, False
        if fn:
            utf8 = self._a("UTF8_STRING")
            if ev.target == self._a("TARGETS"):
                ev.requestor.change_property(prop, Xatom.ATOM, 32,
                                             [self._a("TARGETS"), utf8, Xatom.STRING])
                ok = True
            elif ev.target in (utf8, self._a("TEXT")):
                ev.requestor.change_property(prop, utf8, 8, fn().encode("utf-8"))
                ok = True
            elif ev.target == Xatom.STRING:
                ev.requestor.change_property(prop, Xatom.STRING, 8, fn().encode("latin-1", "replace"))
                ok = True
        from Xlib.protocol import event as xevent
        resp = xevent.SelectionNotify(time=ev.time, requestor=ev.requestor, selection=ev.selection,
                                      target=ev.target, property=prop if ok else X.NONE)
        ev.requestor.send_event(resp)


def main(argv=None) -> int:
    """Demonstração: mostra o que chega de teclado; Ctrl+Q fecha. Argumentos são tratados antes de abrir o display."""
    args = sys.argv[1:] if argv is None else argv
    if "--help" in args or "-h" in args:
        print(__doc__)
        return 0
    if args:
        print(f"jgrid: argumento desconhecido: {args[0]} (use --help)", file=sys.stderr)
        return 2
    try:
        g = Grade("jgrid demo", 64, 14)
    except JGridErro as exc:
        print(f"jgrid: {exc}", file=sys.stderr)
        return 3
    FG, BG = g.p.fg, g.p.bg
    def estilo(fg=FG, bg=BG, n=0, i=0, s=0, r=0):
        return fg, bg, n, i, s, r
    g.desenhar_linha(0, [(estilo("#7aa2f7", n=1), "JGRID"), (estilo(), "  Ctrl+Q fecha")])
    g.desenhar_linha(1, [(estilo("#9ece6a"), "verde "), (estilo(i=1), "italico "), (estilo(s=1), "sublinhado "),
                         (estilo("#1a1b26", "#e0af68"), " fundo ")])
    g.desenhar_linha(2, [(estilo(), "ação ✓ 日本語 ñ \uf115 \uf07b \ue0b0 😀 — Unicode e ícones")])
    msgs = []

    def tecla(e):
        if e.keysym.lower() == "q" and e.state & 4:
            g.sair()
            return True
        msgs.append(f"keysym={e.keysym!r} char={e.char!r} state={e.state:#x} bruto={e.bruto:#x}")
        for i, m in enumerate(msgs[-9:]):
            g.desenhar_linha(4 + i, [(estilo(), m)])
        return True

    g.ligar("tecla", tecla)
    g.ligar("fechar", lambda e: g.sair())
    g.executar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
