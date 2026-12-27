#!/usr/bin/env python3
"""JCRTC - RandR direto pelo Xlib, sem subprocess (sem xrandr, sem cvt).

Leitura: usa as variantes *_current do RandR: leem o estado que o servidor ja conhece, sem re-sondar as
saidas (DDC/EDID), entao custam microssegundos e nao travam o Xorg.
Modos nao anunciados (parte 3): se a config pede um modo que o monitor nao anuncia (ex.: VGA em 1600x900),
o aplicar() calcula o modeline CVT-RB e cria o modo por RandR (CreateMode + AddOutputMode), sem cvt nem xrandr.
Escrita (parte 2): aplicar(dpy, raiz, cfg) planeja e executa a config numa transacao so (SetCrtcConfig,
SetScreenSize, SetOutputPrimary), guarda uma foto antes e tenta voltar a ela se algo falhar no meio.

    python3 jcore/jcrtc.py                         estado legivel (parecido com `xrandr --query`)
    python3 jcore/jcrtc.py --json                  o mesmo estado em JSON
    python3 jcore/jcrtc.py --plano ARQ.json        mostra o que faria com essa config; NAO muda nada
    python3 jcore/jcrtc.py --aplicar ARQ.json      aplica (--reverter-em N: volta ao estado anterior depois de N s)
    python3 jcore/jcrtc.py --modeline W H [HZ]     imprime o modeline CVT reduzido (como `cvt -r`); nao usa o X
    (ARQ.json: o formato do screens.json do JScreens; `JScreens.py --show` gera um)

API:
    est = ler(dpy, raiz)        -> Estado (levanta JCrtcErro se o RandR falhar)
    est.saidas                  -> lista de Saida (mesmos campos do Saida do JScreens)
    est.tela                    -> (largura, altura) da tela virtual
    est.monitores()             -> (retangulos, primario, nomes), igual ao jrandr.monitores()
    monitores(dpy, raiz)        -> igual ao jrandr.monitores(): tupla ou None se falhar
    EVENTOS                     -> mascara para raiz.xrandr_select_input(EVENTOS)
    planejar(cfg, est)          -> Plano (puro; levanta JCrtcRecusa/JCrtcErro sem tocar em nada)
    aplicar(dpy, raiz, cfg)     -> Resultado(foto=...) ou JCrtcErro (ja com a reversao tentada)
    reverter(dpy, raiz, foto)   -> volta a uma foto (Resultado.foto ou ler() de antes)

A parte de montagem (montar_estado, montar_saida, taxa_do_modo...) e pura: recebe estruturas com os
mesmos atributos das respostas do python-xlib e tem testes em tests/ sem precisar de X.

Codigos de saida da CLI: 0 ok, 2 argumento invalido ou config recusada, 3 falha (display, python-xlib ou RandR).
"""
from __future__ import annotations

import json
import re
import struct
import sys
import time
from dataclasses import asdict, dataclass, field

try:                                    # sem python-xlib a parte pura continua importavel (testes)
    from Xlib.ext import randr
except ImportError:                     # pragma: no cover
    randr = None

EVENTOS = ((randr.RRScreenChangeNotifyMask | randr.RRCrtcChangeNotifyMask | randr.RROutputChangeNotifyMask)
           if randr is not None else 0)

# Constantes do protocolo RandR (fixas; copiadas aqui para a parte pura nao depender do Xlib)
_CONECTADA = 0                          # RR_Connected
_FLAG_INTERLACE = 0x10                  # RR_Interlace
_FLAG_DOUBLESCAN = 0x20                 # RR_DoubleScan
_ROTACOES = {1: "normal", 2: "left", 4: "inverted", 8: "right"}   # Rotate_0 / 90 / 180 / 270 (nomes do xrandr)
_REFLEXOES = ((16, "x"), (32, "y"))     # Reflect_X / Reflect_Y

_NOME_MODO = re.compile(r"^(\d+x\d+)(\S*)$")
_TENTATIVAS = 3                         # a config pode mudar no meio da leitura; relê


class JCrtcErro(Exception):
    """Falha do JCRTC com mensagem pronta para o usuario."""


# ══════════════════════════════════════════════════════════════════════════════
#  Dados
# ══════════════════════════════════════════════════════════════════════════════
@dataclass
class ModoX:
    id: int
    nome: str            # nome real do servidor, ex.: "1600x900_60.00"
    w: int
    h: int
    taxa: float


@dataclass
class Saida:
    """Mesmos campos do Saida do JScreens (troca direta na parte 4), mais os ids do X."""
    nome: str
    conectada: bool = False
    ativa: bool = False
    primaria: bool = False
    x: int = 0
    y: int = 0
    w: int = 0                    # tamanho atual, ja com a rotacao
    h: int = 0
    rotacao: str = "normal"
    modo: str | None = None       # "1600x900"
    taxa: float | None = None
    modos: dict[str, list[float]] = field(default_factory=dict)   # "1600x900" -> [60.0, 59.93]
    alias: dict[str, str] = field(default_factory=dict)           # "1600x900" -> "1600x900_60.00" (modo criado)
    preferido: str | None = None          # modo preferido (EDID), ex.: "1366x768"
    taxa_preferida: float | None = None
    reflexao: str = ""                    # "", "x", "y" ou "xy" (o JScreens ignora; guardado para reverter fiel)
    xid: int = 0                          # id da saida no X
    xcrtc: int = 0                        # id do CRTC em uso (0 = nenhum)
    modo_id: int = 0                      # id do modo atual no X (0 = desligada)
    rotacao_bits: int = 1                 # bits crus de rotacao + reflexao do CRTC
    crtcs_possiveis: list[int] = field(default_factory=list)
    lista: list[ModoX] = field(default_factory=list, repr=False)   # todos os modos, na ordem do servidor


@dataclass
class Estado:
    saidas: list[Saida]
    tela: tuple[int, int]                                 # tamanho atual da tela virtual
    limites: tuple[int, int, int, int] | None = None      # min_w, min_h, max_w, max_h
    timestamp: int = 0
    config_timestamp: int = 0
    crtcs: list[int] = field(default_factory=list)        # ids de todos os CRTCs
    dpi: float = 96.0                                     # densidade da tela (mantida ao redimensionar)
    modos_globais: dict[int, ModoX] = field(default_factory=dict, repr=False)   # todos os modos do servidor

    def primaria_xid(self) -> int:
        return next((s.xid for s in self.saidas if s.primaria and s.ativa), 0)

    def conectadas(self) -> list[Saida]:
        return [s for s in self.saidas if s.conectada]

    def por_nome(self, nome: str) -> Saida | None:
        return next((s for s in self.saidas if s.nome == nome), None)

    def monitores(self):
        """([(x, y, w, h)], primario (x, y, w, h) ou None, nomes das saidas conectadas): contrato do jrandr."""
        rects, nomes, prim = [], [], None
        for s in self.saidas:
            if not s.conectada:
                continue
            nomes.append(s.nome)
            if not (s.ativa and s.w and s.h):
                continue
            r = (s.x, s.y, s.w, s.h)
            if r not in rects:
                rects.append(r)
            if s.primaria:
                prim = r
        return rects, prim, tuple(sorted(nomes))

    def para_dict(self) -> dict:
        rects, prim, nomes = self.monitores()
        return {
            "tela": list(self.tela),
            "limites": list(self.limites) if self.limites else None,
            "timestamp": self.timestamp,
            "config_timestamp": self.config_timestamp,
            "monitores": [list(r) for r in rects],
            "primario": list(prim) if prim else None,
            "nomes": list(nomes),
            "dpi": round(self.dpi, 2),
            "crtcs": list(self.crtcs),
            "saidas": [{k: v for k, v in asdict(s).items() if k != "lista"} for s in self.saidas],
        }


# ══════════════════════════════════════════════════════════════════════════════
#  Montagem (pura: testavel sem X)
# ══════════════════════════════════════════════════════════════════════════════
def _texto(v) -> str:
    return v.decode(errors="replace") if isinstance(v, (bytes, bytearray)) else str(v)


def taxa_do_modo(m) -> float:
    """Taxa de atualizacao em Hz com 2 casas (como o xrandr imprime). 0.0 se o modo nao traz timings."""
    ht, vt = m.h_total, m.v_total
    if not ht or not vt:
        return 0.0
    flags = m.flags
    if flags & _FLAG_DOUBLESCAN:
        vt *= 2
    if flags & _FLAG_INTERLACE:
        vt /= 2
    return round(m.dot_clock / (ht * vt), 2)


def tabela_de_modos(res) -> dict[int, ModoX]:
    """id -> ModoX, a partir de GetScreenResources (os nomes vem todos juntos em res.mode_names)."""
    # python-xlib: o campo se chama `names` em GetScreenResourcesCurrent e `mode_names` em GetScreenResources
    nomes = res.names if hasattr(res, "names") else res.mode_names
    if isinstance(nomes, str):
        nomes = nomes.encode("latin-1", errors="replace")
    nomes = bytes(nomes)
    out: dict[int, ModoX] = {}
    pos = 0
    for m in res.modes:
        n = m.name_length
        nome = nomes[pos:pos + n].decode(errors="replace")
        pos += n
        out[m.id] = ModoX(m.id, nome, m.width, m.height, taxa_do_modo(m))
    return out


def separar_nome(nome: str, w: int, h: int) -> tuple[str, str]:
    """"1600x900_60.00" -> ("1600x900", "_60.00"); "1920x1080i" -> ("1920x1080", "i"); fora do padrao -> (WxH, "")."""
    m = _NOME_MODO.match(nome)
    if m:
        return m.group(1), m.group(2)
    return f"{w}x{h}", ""


def rotacao_de(bits: int) -> str:
    """Bits de rotacao do CRTC -> nome do xrandr (Rotate_90 = left, Rotate_270 = right)."""
    for bit, nome in _ROTACOES.items():
        if bits & bit:
            return nome
    return "normal"


def reflexao_de(bits: int) -> str:
    return "".join(letra for bit, letra in _REFLEXOES if bits & bit)


def montar_saida(xid: int, info, crtc, modos: dict[int, ModoX], prim_id: int) -> Saida:
    """Uma Saida a partir de GetOutputInfo (`info`), GetCrtcInfo (`crtc`, ou None) e a tabela de modos."""
    s = Saida(nome=_texto(info.name), conectada=info.connection == _CONECTADA,
              primaria=bool(prim_id) and xid == prim_id, xid=xid, xcrtc=int(info.crtc or 0),
              crtcs_possiveis=[int(c) for c in getattr(info, "crtcs", ())])
    ids = list(info.modes)
    for mid in ids:
        m = modos.get(mid)
        if m is None:
            continue
        s.lista.append(m)
        base, sufixo = separar_nome(m.nome, m.w, m.h)
        if sufixo.startswith("_"):
            s.alias[base] = m.nome
        taxas = s.modos.setdefault(base, [])
        if m.taxa not in taxas:
            taxas.append(m.taxa)
    if ids and int(getattr(info, "num_preferred", 0) or 0) > 0 and ids[0] in modos:
        p = modos[ids[0]]
        s.preferido, s.taxa_preferida = separar_nome(p.nome, p.w, p.h)[0], p.taxa
    if crtc is not None and crtc.mode and crtc.width and crtc.height:
        s.ativa = True
        s.x, s.y, s.w, s.h = crtc.x, crtc.y, crtc.width, crtc.height      # ja com a rotacao aplicada
        s.rotacao, s.reflexao = rotacao_de(crtc.rotation), reflexao_de(crtc.rotation)
        s.modo_id, s.rotacao_bits = int(crtc.mode), int(crtc.rotation)
        atual = modos.get(crtc.mode)
        if atual is not None:
            s.modo, s.taxa = separar_nome(atual.nome, atual.w, atual.h)[0], atual.taxa
        else:                                       # modo desconhecido: deduz pela geometria
            w, h = (s.h, s.w) if s.rotacao in ("left", "right") else (s.w, s.h)
            s.modo = f"{w}x{h}"
    return s


def montar_estado(res, infos: dict, crtcs: dict, prim_id: int, tela: tuple[int, int],
                  limites: tuple[int, int, int, int] | None = None, dpi: float = 96.0) -> Estado:
    """Junta tudo. `infos`: id da saida -> GetOutputInfo; `crtcs`: id do crtc -> GetCrtcInfo."""
    modos = tabela_de_modos(res)
    saidas = []
    for xid in res.outputs:
        info = infos[xid]
        saidas.append(montar_saida(xid, info, crtcs.get(int(info.crtc or 0)), modos, prim_id))
    return Estado(saidas=saidas, tela=tela, limites=limites, timestamp=getattr(res, "timestamp", 0),
                  config_timestamp=getattr(res, "config_timestamp", 0), crtcs=[int(c) for c in res.crtcs], dpi=dpi,
                  modos_globais=modos)


# ══════════════════════════════════════════════════════════════════════════════
#  Leitura (chama o X)
# ══════════════════════════════════════════════════════════════════════════════
class _MudouNoMeio(Exception):
    pass


def _ler_uma_vez(dpy, raiz) -> Estado:
    res = raiz.xrandr_get_screen_resources_current()
    ts = res.config_timestamp
    prim_id = raiz.xrandr_get_output_primary().output
    infos, crtcs = {}, {}
    for xid in res.outputs:
        info = dpy.xrandr_get_output_info(xid, ts)
        if getattr(info, "status", 0) != 0:
            raise _MudouNoMeio()
        infos[xid] = info
        cid = int(info.crtc or 0)
        if cid and cid not in crtcs:
            c = dpy.xrandr_get_crtc_info(cid, ts)
            if getattr(c, "status", 0) != 0:
                raise _MudouNoMeio()
            crtcs[cid] = c
    g = raiz.get_geometry()                 # a janela raiz acompanha o SetScreenSize (dpy.screen() fica velho)
    try:
        f = raiz.xrandr_get_screen_size_range()
        limites = (f.min_width, f.min_height, f.max_width, f.max_height)
    except Exception:
        limites = None
    sc = dpy.screen()
    dpi = 25.4 * sc.height_in_pixels / sc.height_in_mms if sc.height_in_mms else 96.0
    return montar_estado(res, infos, crtcs, prim_id, (g.width, g.height), limites, dpi)


def ler(dpy, raiz) -> Estado:
    """Le o estado atual do RandR. Levanta JCrtcErro com mensagem clara se falhar."""
    try:
        if not dpy.has_extension("RANDR"):
            raise JCrtcErro("o servidor X nao tem a extensao RANDR")
        for _ in range(_TENTATIVAS):
            try:
                return _ler_uma_vez(dpy, raiz)
            except _MudouNoMeio:
                continue
        raise JCrtcErro("a configuracao de monitores ficou mudando durante a leitura; tente de novo")
    except JCrtcErro:
        raise
    except Exception as exc:
        raise JCrtcErro(f"RandR falhou: {type(exc).__name__}: {exc}") from exc


def monitores(dpy, raiz):
    """Mesmo contrato do jrandr.monitores(): (retangulos, primario, nomes) ou None se falhar."""
    try:
        return ler(dpy, raiz).monitores()
    except JCrtcErro:
        return None


# ══════════════════════════════════════════════════════════════════════════════
#  Modos que o monitor nao anuncia (CVT com blanking reduzido, como `cvt -r`)
# ══════════════════════════════════════════════════════════════════════════════
_FLAG_HSYNC_POS = 0x1
_FLAG_VSYNC_NEG = 0x8
# constantes do CVT 1.1 com blanking reduzido (as mesmas do libxcvt)
_RB_MIN_VBLANK = 460.0          # us
_RB_H_BLANK = 160               # pixels
_RB_H_SYNC = 32                 # pixels
_RB_V_FPORCH = 3                # linhas
_MIN_V_BPORCH = 6               # linhas
_PASSO_CLOCK = 250              # kHz


@dataclass
class Modeline:
    nome: str
    dot_clock: int               # Hz
    hdisplay: int
    hsync_start: int
    hsync_end: int
    htotal: int
    vdisplay: int
    vsync_start: int
    vsync_end: int
    vtotal: int
    flags: int = _FLAG_HSYNC_POS | _FLAG_VSYNC_NEG       # +hsync -vsync, como o cvt -r

    def taxa(self) -> float:
        return self.dot_clock / (self.htotal * self.vtotal)

    def para_x(self) -> dict:
        """Campos do ModeInfo do RandR (id 0: o servidor atribui)."""
        return {"id": 0, "width": self.hdisplay, "height": self.vdisplay, "dot_clock": self.dot_clock,
                "h_sync_start": self.hsync_start, "h_sync_end": self.hsync_end, "h_total": self.htotal,
                "h_skew": 0, "v_sync_start": self.vsync_start, "v_sync_end": self.vsync_end,
                "v_total": self.vtotal, "name_length": len(self.nome.encode()), "flags": self.flags}


def _f32(v: float) -> float:
    """Arredonda para float de 32 bits: o libxcvt calcula em `float` e isso decide o truncamento das linhas."""
    return struct.unpack("f", struct.pack("f", v))[0]


def modeline_cvt_rb(hdisplay: int, vdisplay: int, taxa: float = 60.0) -> Modeline:
    """Modeline CVT com blanking reduzido (como `cvt -r`), so progressivo. ValueError se nao der.
    Nome no padrao do projeto, "1600x900_60.00" (o cvt -r poria "1600x900R"): o JScreens/jcrtc reconhecem
    o sufixo `_` como modo criado (alias)."""
    if hdisplay <= 0 or vdisplay <= 0 or not taxa or taxa <= 0:
        raise ValueError("resolucao e taxa precisam ser positivas")
    hd = hdisplay - hdisplay % 8
    if hd != hdisplay and not (hdisplay == 1366 and vdisplay == 768):
        raise ValueError(f"largura {hdisplay} nao e multipla de 8 (o CVT nao expressa)")
    if hd <= 0:
        raise ValueError("largura invalida")
    # largura do sync pelo formato (proporcao), com a largura ja arredondada, como no libxcvt
    if not vdisplay % 3 and vdisplay * 4 // 3 == hd:
        vsync = 4
    elif not vdisplay % 9 and vdisplay * 16 // 9 == hd:
        vsync = 5
    elif not vdisplay % 10 and vdisplay * 16 // 10 == hd:
        vsync = 6
    elif not vdisplay % 4 and vdisplay * 5 // 4 == hd:
        vsync = 7
    elif not vdisplay % 9 and vdisplay * 15 // 9 == hd:
        vsync = 7
    else:
        vsync = 10
    hperiod = _f32(_f32(1e6 / _f32(taxa) - _RB_MIN_VBLANK) / vdisplay)               # us por linha
    vbi = int(_f32(_f32(_RB_MIN_VBLANK / hperiod) + 1))
    vbi = max(vbi, _RB_V_FPORCH + vsync + _MIN_V_BPORCH)
    htotal = hd + _RB_H_BLANK
    hsync_end = hd + _RB_H_BLANK // 2
    hsync_start = hsync_end - _RB_H_SYNC
    vsync_start = vdisplay + _RB_V_FPORCH
    khz = int(htotal * 1000.0 / hperiod)
    khz -= khz % _PASSO_CLOCK
    if hdisplay == 1366:                 # remendo conhecido do X: 1366 nao e multiplo de 8 (so horizontal)
        hd, hsync_start, hsync_end = 1366, hsync_start - 1, hsync_end - 1
    return Modeline(nome=f"{hdisplay}x{vdisplay}_{float(taxa):.2f}", dot_clock=khz * 1000, hdisplay=hd,
                    hsync_start=hsync_start, hsync_end=hsync_end, htotal=htotal, vdisplay=vdisplay,
                    vsync_start=vsync_start, vsync_end=vsync_start + vsync, vtotal=vdisplay + vbi)


def formatar_modeline(ml: Modeline) -> str:
    return (f"# {ml.hdisplay}x{ml.vdisplay} {ml.taxa():.2f} Hz (CVT-RB) hsync: {ml.dot_clock / ml.htotal / 1000:.2f} kHz; "
            f"pclk: {ml.dot_clock / 1e6:.2f} MHz\n"
            f'Modeline "{ml.nome}"  {ml.dot_clock / 1e6:.2f}  {ml.hdisplay} {ml.hsync_start} {ml.hsync_end} {ml.htotal}  '
            f"{ml.vdisplay} {ml.vsync_start} {ml.vsync_end} {ml.vtotal} +hsync -vsync")


# VGA é analógico: 1600x900@60 sai com o tempo VESA (DMT, 108 MHz). O CVT-RB (e o modo de alguns EDIDs)
# deixa a imagem cortada na borda. O nome é próprio para não reaproveitar um "1600x900_60.00" de outro tempo.
MODELINE_VGA = Modeline(nome="1600x900_60.00_vga", dot_clock=108_000_000, hdisplay=1600, hsync_start=1624,
                        hsync_end=1704, htotal=1800, vdisplay=900, vsync_start=901, vsync_end=904, vtotal=1000,
                        flags=0x1 | 0x4)                                # +hsync +vsync


def _quer_vga_dmt(saida: str, modo: str | None, taxa: float | None) -> bool:
    try:
        return saida.startswith("VGA") and modo == "1600x900" and float(taxa or 60) < 61   # 58 salvo também; 75 não
    except (TypeError, ValueError):
        return False


def modos_a_criar(cfg: dict, est: Estado) -> list[tuple[str, str, int, int, int]]:
    """(saida, "WxH", w, h, taxa inteira) de cada saida ativa da config cujo modo o monitor nao anuncia
    (mesma regra do garantir_modos do JScreens: se a saida ja tem algum modo WxH, nao cria)."""
    out = []
    for nome, e in cfg.get("saidas", {}).items():
        s = est.por_nome(nome)
        modo = e.get("modo")
        if s is None or not s.conectada or not e.get("ativa", True) or not modo or "x" not in modo:
            continue
        if _quer_vga_dmt(nome, modo, e.get("taxa")):
            if any(m.nome == MODELINE_VGA.nome for m in s.lista):
                continue                        # já está ligado à saída
        elif modo in s.modos:
            continue
        try:
            w, h = (int(v) for v in modo.split("x", 1))
            taxa = int(float(e.get("taxa") or 60))
        except ValueError:
            continue
        out.append((nome, modo, w, h, taxa))
    return out


def garantir_modos(dpy, raiz, cfg: dict, est: Estado) -> tuple[bool, list[str]]:
    """Cria (CreateMode) e liga a saida (AddOutputMode) os modos que faltam, reusando um modo de mesmo nome
    se ja existir no servidor. Falha de um modo nao e fatal: vira mensagem e a saida cai no modo automatico
    (igual ao fluxo antigo). Devolve (mudou_algo, mensagens)."""
    msgs: list[str] = []
    mudou = False
    ids_novos: dict[str, int] = {}
    for nome, modo, w, h, taxa in modos_a_criar(cfg, est):
        s = est.por_nome(nome)
        try:
            ml = MODELINE_VGA if _quer_vga_dmt(nome, modo, taxa) else modeline_cvt_rb(w, h, taxa)
        except ValueError as exc:
            msgs.append(f"{nome}: modo {modo} indisponivel ({exc}); usando automatico")
            continue
        mid = ids_novos.get(ml.nome) or next((m.id for m in est.modos_globais.values() if m.nome == ml.nome), 0)
        criado = not mid
        try:
            if criado:
                mid = raiz.xrandr_create_mode(ml.para_x(), ml.nome).mode
                ids_novos[ml.nome] = mid
                mudou = True
            if not any(m.id == mid for m in s.lista):
                _void_checado(dpy, lambda xid=s.xid, mode_id=mid: dpy.xrandr_add_output_mode(xid, mode_id))
                mudou = True
        except Exception as exc:
            if criado and mid:
                try:
                    dpy.xrandr_destroy_mode(mid)       # nao deixa modo orfao
                    ids_novos.pop(ml.nome, None)
                except Exception:
                    pass
            msgs.append(f"{nome}: nao consegui criar o modo {modo} ({type(exc).__name__}: {exc}); usando automatico")
            continue
        msgs.append(f"{nome}: modo {modo} " + ("criado" if criado else "reaproveitado") + f" ({ml.nome})")
    return mudou, msgs


def _void_checado(dpy, chamada) -> None:
    """Roda uma requisicao sem resposta e levanta se o X devolver erro (sync + handler temporario)."""
    erros: list = []
    anterior = getattr(dpy.display, "error_handler", None)
    dpy.set_error_handler(lambda err, _req: erros.append(err))
    try:
        chamada()
        dpy.sync()
    finally:
        dpy.set_error_handler(anterior)
    if erros:
        raise JCrtcErro(f"erro do servidor X: {erros[0]}")


# ══════════════════════════════════════════════════════════════════════════════
#  Aplicar (planejar e executar)
# ══════════════════════════════════════════════════════════════════════════════
_ROT_BITS = {"normal": 1, "left": 2, "inverted": 4, "right": 8}
_REFL_BITS = {"x": 16, "y": 32}
_STATUS_CRTC = {1: "config desatualizada (InvalidConfigTime)", 2: "timestamp invalido (InvalidTime)",
                3: "o driver recusou a configuracao (Failed)"}


class JCrtcRecusa(JCrtcErro):
    """A config foi recusada ANTES de tocar em qualquer coisa (ex.: desligaria todos os monitores)."""


@dataclass
class Alvo:
    """O que um CRTC deve ficar fazendo."""
    nome: str
    xids: tuple[int, ...]          # saidas ligadas a esse CRTC (mais de uma = clone)
    crtc: int
    modo_id: int
    x: int
    y: int
    w: int                         # ja com a rotacao
    h: int
    rot_bits: int
    modo: str = ""


@dataclass
class Plano:
    alvos: list[Alvo]
    tela: tuple[int, int]
    primaria_xid: int = 0
    avisos: list[str] = field(default_factory=list)


@dataclass
class Resultado:
    foto: Estado                   # estado de antes: entregue a reverter() para desfazer
    plano: Plano
    passos: list[tuple]
    avisos: list[str] = field(default_factory=list)      # mensagens de modos criados/reaproveitados/falhos


def _rot_bits(rotacao: str, reflexao: str = "") -> int:
    bits = _ROT_BITS.get(rotacao, 1)
    for letra, bit in _REFL_BITS.items():
        if letra in reflexao:
            bits |= bit
    return bits


def _modo_auto(s: Saida) -> ModoX | None:
    """Preferido do monitor; sem preferido, o de maior area."""
    if s.preferido:
        m = next((m for m in s.lista if separar_nome(m.nome, m.w, m.h)[0] == s.preferido
                  and m.taxa == s.taxa_preferida), None)
        if m:
            return m
    return max(s.lista, key=lambda m: m.w * m.h, default=None)


def escolher_modo(s: Saida, modo: str | None, taxa: float | None) -> ModoX | None:
    """Mesma regra do montar_args: modo criado (alias) tem prioridade; taxa so vale sem alias; senao automatico."""
    if _quer_vga_dmt(s.nome, modo, taxa):
        m = next((m for m in s.lista if m.nome == MODELINE_VGA.nome), None)
        if m:
            return m
    if modo and modo in s.modos:
        if modo in s.alias:
            m = next((m for m in s.lista if m.nome == s.alias[modo]), None)
            if m:
                return m
        else:
            cands = ([m for m in s.lista if m.nome == modo]
                     or [m for m in s.lista if separar_nome(m.nome, m.w, m.h)[0] == modo])
            if taxa:
                for m in cands:
                    if abs(taxa - m.taxa) < 0.05:
                        return m
            if cands:
                return cands[0]
    return _modo_auto(s)


def _tamanho(m: ModoX, rot_bits: int) -> tuple[int, int]:
    return (m.h, m.w) if rot_bits & 0xA else (m.w, m.h)      # Rotate_90 (2) e Rotate_270 (8) trocam


def _atribuir_crtcs(alvos: list[Alvo], conect: dict[str, Saida], est: Estado) -> None:
    usados: set[int] = set()
    for a in alvos:                                   # 1) quem ja tem CRTC fica com ele
        c = conect[a.nome].xcrtc
        if c and c not in usados:
            a.crtc = c
            usados.add(c)
    em_uso = {s.xcrtc for s in est.saidas if s.xcrtc}
    for a in alvos:                                   # 2) os outros pegam um CRTC livre que sirva
        if a.crtc:
            continue
        cands = [c for c in conect[a.nome].crtcs_possiveis if c not in usados]
        cands.sort(key=lambda c: c in em_uso)         # sort estavel: os parados primeiro
        if not cands:
            raise JCrtcErro(f"{a.nome}: nenhum CRTC livre para ligar essa saida")
        a.crtc = cands[0]
        usados.add(a.crtc)


def _exigir(valor, tipo: type, nome: str) -> None:
    if not isinstance(valor, tipo):
        raise JCrtcRecusa(f"entrada invalida: {nome} deve ser um {tipo.__name__} "
                          f"(veio {type(valor).__name__}); nada foi alterado")


def validar_config(cfg) -> None:
    """Recusa (JCrtcRecusa) config com tipos errados. Campos ausentes continuam valendo o padrao."""
    def recusa(onde: str, esperado: str, veio) -> None:
        raise JCrtcRecusa(f"config invalida: {onde} deve ser {esperado} (veio {repr(veio)[:40]}); nada foi alterado")

    def numero(v, minimo, maximo) -> bool:        # NaN e infinito falham na comparacao
        return isinstance(v, (int, float)) and not isinstance(v, bool) and minimo <= v <= maximo

    if not isinstance(cfg, dict):
        recusa("o arquivo", "um objeto", cfg)
    saidas = cfg.get("saidas", {})
    if not isinstance(saidas, dict):
        recusa('"saidas"', "um objeto", saidas)
    for nome, e in saidas.items():
        if not isinstance(e, dict):
            recusa(nome, "um objeto", e)
        for k in ("ativa", "primaria"):
            if k in e and not isinstance(e[k], bool):
                recusa(f"{nome}.{k}", "true ou false", e[k])
        for k in ("x", "y"):
            if k in e and not numero(e[k], -100000, 100000):
                recusa(f"{nome}.{k}", "um numero entre -100000 e 100000", e[k])
        modo = e.get("modo")
        if modo is not None and not (isinstance(modo, str) and re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", modo)):
            recusa(f"{nome}.modo", 'um texto como "1600x900" ou null', e["modo"])
        if e.get("taxa") is not None and not numero(e["taxa"], 0, 1000):
            recusa(f"{nome}.taxa", "um numero entre 0 e 1000 ou null", e["taxa"])
        if "rotacao" in e and not isinstance(e["rotacao"], str):
            recusa(f"{nome}.rotacao", "um texto", e["rotacao"])


def planejar(cfg: dict, est: Estado) -> Plano:
    """Config + estado -> Plano. Puro. Mesma semantica do montar_args do JScreens:
    - saida da config que nao esta conectada: ignorada, salvo se ela ainda estiver ativa num CRTC;
      nesse caso recusa, porque o RandR pode estar no meio de um handshake e desligar o CRTC
      apagaria um monitor que a config manda manter ligado
    - conectada fora da config: vai para a direita, no modo automatico
    - posicoes deslocadas para o canto 0x0; primaria respeitada; saida marcada inativa e desligada
    Recusa (JCrtcRecusa) se nao sobrar nenhum monitor ligado."""
    validar_config(cfg)
    _exigir(est, Estado, "o estado")
    conect = {s.nome: s for s in est.saidas if s.conectada}
    cfg_s = cfg.get("saidas", {})
    for nome, e in cfg_s.items():
        s = est.por_nome(nome)
        if e.get("ativa", True) and nome not in conect and s is not None and s.ativa and s.xcrtc:
            raise JCrtcRecusa(
                f"{nome} aparece desconectada mas ainda esta ativa no CRTC {s.xcrtc}; "
                "nada foi alterado para nao apagar um monitor que a config manda manter ligado")
    ativos = [(n, e) for n, e in cfg_s.items() if n in conect and e.get("ativa", True)]
    extras = [n for n in conect if n not in cfg_s]
    if not ativos and not extras:
        if any(n in conect for n in cfg_s):
            raise JCrtcRecusa("a config desligaria todos os monitores; nada foi alterado")
        raise JCrtcRecusa("a config nao tem nenhum monitor conectado; nada foi alterado")

    minx = min((int(e.get("x", 0)) for _, e in ativos), default=0)
    miny = min((int(e.get("y", 0)) for _, e in ativos), default=0)
    prim_nome = next((n for n, e in ativos if e.get("primaria")), None)
    if prim_nome is None:
        prim_nome = ativos[0][0] if ativos else extras[0]

    alvos: list[Alvo] = []
    ref = None                                        # (x, y, w) do monitor mais a direita
    for nome, e in ativos:
        s = conect[nome]
        rot = e.get("rotacao", "normal")
        bits = _rot_bits(rot if rot in _ROT_BITS else "normal", s.reflexao)
        m = escolher_modo(s, e.get("modo"), e.get("taxa"))
        if m is None:
            raise JCrtcErro(f"{nome}: a saida nao tem nenhum modo")
        w, h = _tamanho(m, bits)
        x, y = int(e.get("x", 0)) - minx, int(e.get("y", 0)) - miny
        alvos.append(Alvo(nome, (s.xid,), 0, m.id, x, y, w, h, bits, m.nome))
        if ref is None or x + w > ref[0] + ref[2]:
            ref = (x, y, w)
    for nome in extras:
        s = conect[nome]
        m = _modo_auto(s)
        if m is None:
            raise JCrtcErro(f"{nome}: a saida nao tem nenhum modo")
        bits = _rot_bits("normal", s.reflexao)
        x, y = (ref[0] + ref[2], ref[1]) if ref else (0, 0)
        alvos.append(Alvo(nome, (s.xid,), 0, m.id, x, y, m.w, m.h, bits, m.nome))
        ref = (x, y, m.w)

    _atribuir_crtcs(alvos, conect, est)
    W, H = max(a.x + a.w for a in alvos), max(a.y + a.h for a in alvos)
    if est.limites:
        W, H = max(W, est.limites[0]), max(H, est.limites[1])
        if W > est.limites[2] or H > est.limites[3]:
            raise JCrtcRecusa(f"a disposicao pede tela {W}x{H}, acima do maximo {est.limites[2]}x{est.limites[3]}")
    prim = next(a.xids[0] for a in alvos if a.nome == prim_nome)
    return Plano(alvos, (W, H), prim)


def plano_de_foto(foto: Estado, atual: Estado) -> Plano:
    """Plano que devolve a tela ao estado da foto (clones ficam juntos no mesmo CRTC)."""
    por_crtc: dict[int, list[Saida]] = {}
    avisos: list[str] = []
    for s in foto.saidas:
        if not (s.conectada and s.ativa and s.xcrtc):
            continue
        a = atual.por_nome(s.nome)
        if a is None or not a.conectada or a.xid != s.xid:
            avisos.append(f"{s.nome}: nao esta mais conectada; nao restaurada")
            continue
        por_crtc.setdefault(s.xcrtc, []).append(s)
    alvos = []
    for crtc, grupo in por_crtc.items():
        s = grupo[0]
        if crtc not in atual.crtcs:
            raise JCrtcErro(f"{s.nome}: o CRTC {crtc} da foto nao existe mais")
        if not any(m.id == s.modo_id for m in atual.por_nome(s.nome).lista):
            raise JCrtcErro(f"{s.nome}: o modo {s.modo} da foto nao existe mais")
        alvos.append(Alvo(s.nome, tuple(g.xid for g in grupo), crtc, s.modo_id, s.x, s.y, s.w, s.h,
                          s.rotacao_bits, s.modo or ""))
    if not alvos:
        raise JCrtcErro("a foto nao tem nenhum monitor ativo para restaurar")
    prim = foto.primaria_xid()
    if prim and not any(prim in a.xids for a in alvos):
        prim = 0
    return Plano(alvos, foto.tela, prim, avisos)


def _tela_mm(w: int, h: int, dpi: float) -> tuple[int, int]:
    dpi = dpi if dpi and dpi > 0 else 96.0
    return round(25.4 * w / dpi), round(25.4 * h / dpi)


def passos_de(plano: Plano, est: Estado | None = None) -> list[tuple]:
    """Lista ordenada de passos para ir de `est` ao plano. Puro.
    Ordem pensada para nunca ficar sem monitor: cresce a tela primeiro (se precisar), configura os CRTCs
    alvo, so depois desliga o que sobrou e por fim encolhe a tela. Passos:
      ("tela", w, h, mm_w, mm_h) | ("crtc", crtc, xids, x, y, modo_id, rot_bits) | ("desativar", crtc)
      | ("primaria", xid)"""
    _exigir(plano, Plano, "o plano")
    _exigir(est, Estado, "o estado")
    W, H = plano.tela
    inter = (max(W, est.tela[0]), max(H, est.tela[1]))
    out: list[tuple] = []
    if inter != est.tela:
        out.append(("tela", *inter, *_tela_mm(*inter, est.dpi)))
    por_crtc: dict[int, list[Saida]] = {}
    for s in est.saidas:
        if s.xcrtc:
            por_crtc.setdefault(s.xcrtc, []).append(s)
    for a in plano.alvos:
        atuais = por_crtc.get(a.crtc, [])
        igual = (len(atuais) == len(a.xids) and sorted(s.xid for s in atuais) == sorted(a.xids)
                 and all(s.ativa and (s.x, s.y) == (a.x, a.y) and s.modo_id == a.modo_id
                         and s.rotacao_bits == a.rot_bits for s in atuais))
        if not igual:
            out.append(("crtc", a.crtc, a.xids, a.x, a.y, a.modo_id, a.rot_bits))
    alvo_crtcs = {a.crtc for a in plano.alvos}
    for c in sorted(por_crtc):
        if c not in alvo_crtcs and any(s.ativa for s in por_crtc[c]):
            out.append(("desativar", c))
    if plano.tela != inter:
        out.append(("tela", W, H, *_tela_mm(W, H, est.dpi)))
    if plano.primaria_xid != est.primaria_xid():
        out.append(("primaria", plano.primaria_xid))
    return out


def descrever(p: tuple) -> str:
    t = p[0]
    if t == "tela":
        return f"tela {p[1]}x{p[2]}"
    if t == "crtc":
        return f"CRTC {p[1]} -> +{p[3]}+{p[4]} modo {p[5]}"
    if t == "desativar":
        return f"desligar CRTC {p[1]}"
    return f"primaria = saida {p[1]}"


def _passo(dpy, raiz, p: tuple, config_ts: int) -> None:
    t = p[0]
    if t == "tela":
        raiz.xrandr_set_screen_size(p[1], p[2], p[3], p[4])
    elif t == "crtc":
        r = dpy.xrandr_set_crtc_config(p[1], config_ts, p[3], p[4], p[5], p[6], list(p[2]))
        if r.status != 0:
            raise JCrtcErro(f"{descrever(p)}: {_STATUS_CRTC.get(r.status, f'status {r.status}')}")
    elif t == "desativar":
        r = dpy.xrandr_set_crtc_config(p[1], config_ts, 0, 0, 0, 1, [])
        if r.status != 0:
            raise JCrtcErro(f"{descrever(p)}: {_STATUS_CRTC.get(r.status, f'status {r.status}')}")
    elif t == "primaria":
        raiz.xrandr_set_output_primary(p[1])


def executar(dpy, raiz, passos: list[tuple], config_ts: int) -> None:
    """Roda os passos em ordem; para no primeiro que falhar (JCrtcErro). Erros de requisicoes sem resposta
    (SetScreenSize, SetOutputPrimary) chegam assincronos: um sync() apos cada passo os atribui ao passo certo."""
    erros: list = []
    anterior = getattr(dpy.display, "error_handler", None)
    dpy.set_error_handler(lambda err, _req: erros.append(err))
    try:
        for p in passos:
            try:
                _passo(dpy, raiz, p, config_ts)
                dpy.sync()
            except JCrtcErro:
                raise
            except Exception as exc:
                raise JCrtcErro(f"{descrever(p)}: {type(exc).__name__}: {exc}") from exc
            if erros:
                raise JCrtcErro(f"{descrever(p)}: erro do servidor X: {erros[0]}")
    finally:
        dpy.set_error_handler(anterior)


def _restaurar(dpy, raiz, foto: Estado) -> None:
    atual = ler(dpy, raiz)
    executar(dpy, raiz, passos_de(plano_de_foto(foto, atual), atual), atual.config_timestamp)


def _travar(dpy) -> None:
    dpy.grab_server()


def _destravar(dpy) -> None:
    try:
        dpy.ungrab_server()
        dpy.flush()
    except Exception:
        pass


def aplicar(dpy, raiz, cfg: dict) -> Resultado:
    """Aplica a config numa transacao so, com o servidor travado. Antes guarda uma foto do estado.
    - config recusada (ex.: desligaria tudo): JCrtcRecusa, nada foi tocado
    - falha no meio: tenta voltar a foto e levanta JCrtcErro dizendo o que houve (`.revertido` True/False)
    - sucesso: Resultado; passe `.foto` a reverter() para desfazer."""
    validar_config(cfg)
    _travar(dpy)
    try:
        foto = ler(dpy, raiz)
        mudou, avisos = garantir_modos(dpy, raiz, cfg, foto)
        if mudou:
            foto = ler(dpy, raiz)          # modos novos mudam a config (timestamp): relê antes de planejar
        plano = planejar(cfg, foto)
        passos = passos_de(plano, foto)
        try:
            executar(dpy, raiz, passos, foto.config_timestamp)
        except JCrtcErro as falha:
            try:
                _restaurar(dpy, raiz, foto)
                erro = JCrtcErro(f"falhou em {falha}. A tela foi revertida ao estado anterior.")
                erro.revertido = True
            except JCrtcErro as e2:
                erro = JCrtcErro(f"falhou em {falha}. Tentei reverter e tambem falhou ({e2}); "
                                 "o estado da tela pode estar inconsistente.")
                erro.revertido = False
            erro.foto = foto
            raise erro from falha
        return Resultado(foto, plano, passos, avisos)
    finally:
        _destravar(dpy)


def reverter(dpy, raiz, foto: Estado) -> None:
    """Devolve a tela ao estado de `foto`. Levanta JCrtcErro se nao conseguir."""
    _travar(dpy)
    try:
        _restaurar(dpy, raiz, foto)
    finally:
        _destravar(dpy)


# ══════════════════════════════════════════════════════════════════════════════
#  CLI
# ══════════════════════════════════════════════════════════════════════════════
def formatar(est: Estado) -> str:
    """Texto legivel do estado (parecido com `xrandr --query`, em portugues)."""
    linhas = []
    cab = f"Tela {est.tela[0]}x{est.tela[1]}"
    if est.limites:
        cab += f"  (minimo {est.limites[0]}x{est.limites[1]}, maximo {est.limites[2]}x{est.limites[3]})"
    linhas.append(cab)
    for s in est.saidas:
        partes = [s.nome, "conectada" if s.conectada else "desconectada"]
        if s.ativa:
            partes += ["primaria"] if s.primaria else []
            partes += [f"{s.w}x{s.h}+{s.x}+{s.y}", s.rotacao + (f" (espelho {s.reflexao})" if s.reflexao else "")]
            partes.append(f"modo {s.modo or '?'}" + (f" @ {s.taxa:.2f} Hz" if s.taxa else ""))
        elif s.conectada:
            partes.append("desligada")
        linhas.append("  ".join(partes))
        for base, taxas in s.modos.items():
            marcas = []
            for t in taxas:
                m = f"{t:.2f}"
                if base == s.modo and t == s.taxa:
                    m += "*"
                if base == s.preferido and t == s.taxa_preferida:
                    m += "+"
                marcas.append(m)
            extra = f"  [{s.alias[base]}]" if base in s.alias else ""
            linhas.append(f"   {base:<11} " + "  ".join(marcas) + extra)
    return "\n".join(linhas)


def _valor(args: list[str], flag: str) -> str | None:
    if flag not in args:
        return None
    i = args.index(flag)
    return args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else ""


def formatar_plano(plano: Plano, passos: list[tuple]) -> str:
    linhas = [f"Tela final {plano.tela[0]}x{plano.tela[1]}"]
    for a in plano.alvos:
        linhas.append(f"  {a.nome}  {a.w}x{a.h}+{a.x}+{a.y}  modo {a.modo}  CRTC {a.crtc}"
                      + ("  primaria" if plano.primaria_xid in a.xids else ""))
    linhas += [f"  aviso: {v}" for v in plano.avisos]
    linhas.append(f"{len(passos)} passo(s)" + (":" if passos else " (a tela ja esta assim)"))
    linhas += [f"  {i}. {descrever(p)}" for i, p in enumerate(passos, 1)]
    return "\n".join(linhas)


def _carregar_cfg(caminho: str) -> dict:
    try:
        with open(caminho, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as exc:
        raise JCrtcRecusa(f"nao consegui ler a config {caminho}: {exc}") from exc
    if not isinstance(cfg, dict) or not isinstance(cfg.get("saidas"), dict):
        raise JCrtcRecusa(f"{caminho}: config invalida (esperado {{\"saidas\": {{...}}}})")
    validar_config(cfg)
    return cfg


def _cli_modeline(nums: list[str]) -> int:
    try:
        if len(nums) not in (2, 3):
            raise ValueError("uso: --modeline LARGURA ALTURA [HZ]")
        ml = modeline_cvt_rb(int(nums[0]), int(nums[1]), float(nums[2]) if len(nums) == 3 else 60.0)
    except ValueError as exc:
        print(f"jcrtc: {exc}", file=sys.stderr)
        return 2
    print(formatar_modeline(ml))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--help" in args or "-h" in args:
        print(__doc__)
        return 0
    if args and args[0] == "--modeline":
        return _cli_modeline(args[1:])
    valores = {"--plano", "--aplicar", "--reverter-em"}
    ignorar = {args[i + 1] for i, a in enumerate(args) if a in valores and i + 1 < len(args)}
    desconhecidos = [a for a in args if a not in ("--json", *valores) and a not in ignorar]
    if desconhecidos:
        print(f"jcrtc: argumento desconhecido: {desconhecidos[0]} (use --help)", file=sys.stderr)
        return 2
    espera = None
    if "--reverter-em" in args:
        try:
            espera = float(_valor(args, "--reverter-em") or "")
        except ValueError:
            print("jcrtc: --reverter-em precisa de um numero de segundos", file=sys.stderr)
            return 2
        if "--aplicar" not in args:
            print("jcrtc: --reverter-em so vale junto com --aplicar", file=sys.stderr)
            return 2
    arq_plano, arq_aplicar = _valor(args, "--plano"), _valor(args, "--aplicar")
    if arq_plano == "" or arq_aplicar == "":
        print("jcrtc: faltou o arquivo da config", file=sys.stderr)
        return 2
    try:
        from Xlib import display
    except ImportError:
        print("jcrtc: python-xlib nao esta instalado", file=sys.stderr)
        return 3
    try:
        cfg = _carregar_cfg(arq_plano or arq_aplicar) if (arq_plano or arq_aplicar) else None
    except JCrtcRecusa as exc:
        print(f"jcrtc: {exc}", file=sys.stderr)
        return 2
    try:
        dpy = display.Display()
    except Exception as exc:
        print(f"jcrtc: nao consegui abrir o display X: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    raiz = dpy.screen().root
    try:
        if arq_plano:
            est = ler(dpy, raiz)
            plano = planejar(cfg, est)
            for nome, modo, w, h, taxa in modos_a_criar(cfg, est):
                try:
                    print(f"modo a criar em {nome}: {modeline_cvt_rb(w, h, taxa).nome} (o plano abaixo usa o automatico)")
                except ValueError as exc:
                    print(f"modo {modo} em {nome} nao pode ser criado: {exc}")
            print(formatar_plano(plano, passos_de(plano, est)))
        elif arq_aplicar:
            res = aplicar(dpy, raiz, cfg)
            for msg in res.avisos:
                print(msg)
            print(formatar_plano(res.plano, res.passos))
            if espera is not None:
                print(f"aplicado; revertendo em {espera:g} s (Ctrl+C reverte agora)")
                try:
                    time.sleep(espera)
                except KeyboardInterrupt:
                    pass
                reverter(dpy, raiz, res.foto)
                print("revertido")
        else:
            est = ler(dpy, raiz)
            print(json.dumps(est.para_dict(), indent=2, ensure_ascii=False) if "--json" in args else formatar(est))
    except JCrtcRecusa as exc:
        print(f"jcrtc: recusado: {exc}", file=sys.stderr)
        return 2
    except JCrtcErro as exc:
        print(f"jcrtc: {exc}", file=sys.stderr)
        return 3
    finally:
        try:
            dpy.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
