#!/usr/bin/env python3
"""
JToast - notificações do JDev.

Fala o protocolo de notificações do desktop (org.freedesktop.Notifications, D-Bus): tudo que usa
`notify-send` ou uma biblioteca de notificação do sistema (Firefox, Telegram, Discord...) passa por
aqui e aparece como um cartão no canto inferior direito do monitor principal.

  python3 jcore/JToast.py            sobe o serviço (precisa de:  pip install jeepney)
  python3 jcore/JToast.py --demo     mostra cartões de exemplo, sem D-Bus (testa só o visual)
  notify-send "Oi" "corpo"     (pacote libnotify) manda uma notificação de teste

No cartão: ícone/foto do app, título, texto, botões de ação (ex.: "Responder"), barra de tempo
restante e um som curto. Clicar abre a ação padrão do app (ex.: foca a aba do Firefox) e fecha;
botão direito ou × só fecha; passar o mouse por cima segura o tempo.

Firefox: instale `libnotify`, deixe `alerts.useSystemBackend` = true no about:config e permita
notificações no site. Som mudo: JTOAST_SOM=0.

Princípios:
  * o núcleo (Gerente) é puro e testado: ids, substituição, tempo de vida, ações, limite de enxurrada;
  * texto de fora nunca é confiável: tags viram texto, controles somem, tamanho é limitado;
  * a interface só lê o Gerente; o D-Bus roda em outra thread e nunca toca no Tk;
  * se outro daemon de notificação já está ativo (dunst, mako...), avisa e sai sem brigar.

Estado para a JBar e o painel central: ~/.cache/jtoast-state.json
  {"pid", "count" (na memória), "unread", "critical", "dnd", "history": [últimas notificações]}.
Comandos do painel para o JToast: ~/.cache/jtoast-cmd.json  ({"seq", "cmd": limpar|lidas|dnd, "valor"}).

Histórico: guarda as últimas HIST_MAX notificações mesmo depois de fecharem, com lida/não lida.
Não perturbe: não mostra cartão nem toca som, mas guarda no histórico (como não lida); crítica fura.
Janela em foco: se o app que notificou é o da janela focada (o JWM publica a classe em
~/.cache/jwm-state.json, campo "wm_class"), a notificação não vira cartão nem som, mas entra no histórico
como NÃO lida (o contador da JBar sobe). Navegadores nunca são segurados: o foco na janela não diz qual
aba está à vista. Crítica fura. JTOAST_FOCO=0 desliga. Sem JWM (ou JWM antigo, sem o campo): nada é segurado.
"""
import glob
import html
import importlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional
from urllib.parse import unquote

VERSAO = "0.3.0"
NOME_BUS = "org.freedesktop.Notifications"
CAMINHO_BUS = "/org/freedesktop/Notifications"

# ── Ajustes ──────────────────────────────────────────────────────────────────
MAX_VISIVEIS = 5            # cartões na tela ao mesmo tempo (os mais novos)
MAX_GUARDADAS = 50          # teto de notificações vivas (as mais antigas expiram)
ESPERA_NORMAL = 7.0         # segundos na tela (urgência normal)
ESPERA_BAIXA = 4.0
DEDUP_JANELA = 60.0         # s: reenvio idêntico (recarga de página) dentro disso só conta; depois é nova
AGRUPAR_JANELA = 12.0       # s: nos apps agrupados, a notificação nova toma o lugar do cartão anterior
AGRUPAR_PADRAO = ("firefox", "librewolf", "chromium", "chrome", "brave", "vivaldi", "epiphany", "jbrowser")
HIST_MAX = 30               # notificações guardadas no histórico do painel
ESPERA_MAXIMA = 60.0        # nem um pedido explícito passa disso (0 = fica até clicar)
LIMITE_RESUMO = 120
LIMITE_CORPO = 400
LIMITE_ROTULO = 24
LINHAS_CORPO = 6
MAX_ACOES = 3
MAX_IMG = 512               # lado máximo aceito de image-data
MAX_BYTES_IMG = 1_100_000
ENXURRADA = (20, 2.0)       # mais de 20 notificações do mesmo app em 2 s: o excesso é descartado
LARGURA = 380
MARGEM = 18
ESPACO = 10
ICONE = 48
TICK_MS = 100
DESLOC = 36                 # px do deslizar de entrada
DURACAO_ENTRADA = 0.2
ALFA = 0.98

RE_TAG = re.compile(r"<[^>]*>")
RE_CONTROLE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
RE_NOME_ICONE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
MOTIVO_EXPIROU, MOTIVO_CLIQUE, MOTIVO_CHAMADA, MOTIVO_OUTRO = 1, 2, 3, 4


# ══════════════════════════════════════════════════════════════════════════════
#  Núcleo (sem Tk e sem D-Bus: fácil de testar)
# ══════════════════════════════════════════════════════════════════════════════
def limpar_texto(texto, limite: int, linhas: int = 1) -> str:
    """Texto de fora -> texto seguro: sem tags, sem caracteres de controle, tamanho limitado."""
    if not isinstance(texto, str):
        texto = "" if texto is None else str(texto)
    texto = html.unescape(RE_TAG.sub("", texto))
    texto = RE_CONTROLE.sub("", texto).replace("\r", "")
    partes = [p.strip() for p in texto.split("\n")]
    saida = "\n".join([p for p in partes if p][:linhas])
    if len(saida) > limite:
        saida = saida[: limite - 1].rstrip() + "…"
    return saida


def limpar_acoes(lista):
    """Lista plana [chave, rótulo, ...] do D-Bus -> (tem_padrão, ((chave, rótulo), ...))."""
    try:
        itens = list(lista or ())
    except TypeError:
        return False, ()
    padrao, saida = False, []
    for i in range(0, len(itens) - 1, 2):
        chave, rotulo = itens[i], itens[i + 1]
        if not isinstance(chave, str) or not chave or len(chave) > 100:
            continue
        if chave == "default":
            padrao = True
            continue
        rotulo = limpar_texto(rotulo, LIMITE_ROTULO)
        if rotulo and len(saida) < MAX_ACOES:
            saida.append((chave, rotulo))
    return padrao, tuple(saida)


@dataclass
class Registro:
    """Uma linha do histórico (sobrevive ao cartão)."""
    id: int
    app: str
    resumo: str
    corpo: str
    urgencia: int
    hora: float             # relógio de parede (time.time), para mostrar HH:MM
    lida: bool = False
    repeticoes: int = 1     # quantas vezes o app mandou exatamente isto (reload de página, reenvio)


@dataclass
class Notificacao:
    id: int
    app: str
    resumo: str
    corpo: str
    urgencia: int           # 0 baixa, 1 normal, 2 crítica
    criada: float
    expira_em: Optional[float]
    versao: int = 0         # sobe quando o app substitui o conteúdo (a interface redesenha)
    duracao: float = 0.0    # tempo total de vida (para a barra de progresso)
    icone: str = ""         # nome de ícone ou caminho de arquivo
    imagem: object = None   # (w, h, rowstride, alpha, bits, canais, bytes) do hint image-data
    acoes: tuple = ()       # ((chave, rótulo), ...) sem a "default"
    padrao: bool = False    # o app aceita a ação padrão (clique no cartão)


def _norm(texto) -> str:
    return re.sub(r"[^a-z0-9]", "", str(texto).lower())


def e_origem(app, classe) -> bool:
    """O `app` da notificação é o programa da janela com WM_CLASS `classe`?
    Compara sem pontuação, por igualdade ou por um conter o outro ("Telegram Desktop" x "telegram-desktop",
    "Firefox" x "navigator firefox"). Nomes com menos de 4 letras nunca casam (evita falso positivo)."""
    a = _norm(app)
    if len(a) < 4:
        return False
    for token in str(classe or "").split():
        t = _norm(token)
        if len(t) >= 4 and (a == t or a in t or t in a):
            return True
    return False


def _agrupar_do_ambiente():
    """JTOAST_AGRUPAR: vazio = padrão (navegadores); '*' = todos os apps; 'nenhum' = desliga; ou 'app1,app2'."""
    v = os.environ.get("JTOAST_AGRUPAR", "").strip().lower()
    if not v:
        return None
    if v == "*":
        return "*"
    if v in ("0", "nenhum", "off"):
        return ()
    return tuple(p.strip() for p in v.split(",") if p.strip())


class Gerente:
    """Guarda as notificações vivas. Seguro entre threads (D-Bus escreve, a interface lê)."""

    def __init__(self, max_visiveis=MAX_VISIVEIS, max_guardadas=MAX_GUARDADAS, enxurrada=ENXURRADA, foco=None):
        self.foco = foco               # () -> WM_CLASS da janela focada (ou None); None = não segura por foco
        self.max_visiveis = max_visiveis
        self.max_guardadas = max_guardadas
        self.enxurrada = enxurrada
        self._lock = threading.RLock()
        self._itens: dict = {}
        self._seq = 0
        self._fechadas: list = []
        self._acionadas: list = []
        self._pausas: dict = {}        # id -> instante em que o mouse parou em cima
        self._recentes: dict = {}      # app -> instantes das últimas notificações
        self._ultimo_id: dict = {}
        self._hist: list = []          # Registro, o mais novo primeiro
        self.nao_perturbe = False
        self.agrupar = _agrupar_do_ambiente()      # None = navegadores; "*" = todos; tupla = esses apps
        self._rev = 0                  # sobe a cada mudança que o painel precisa ver

    # ── entrada ──
    def notificar(self, app, replaces_id, resumo, corpo, urgencia=1, timeout_ms=-1, agora=None,
                  icone="", imagem=None, acoes=(), padrao=False, hora=None) -> int:
        agora = time.monotonic() if agora is None else agora
        hora = time.time() if hora is None else hora
        app = limpar_texto(app, 40) or "app"
        resumo = limpar_texto(resumo, LIMITE_RESUMO)
        corpo = limpar_texto(corpo, LIMITE_CORPO, LINHAS_CORPO)
        icone = limpar_texto(icone, 400)
        acoes = tuple(acoes or ())[:MAX_ACOES]
        if not resumo and not corpo:
            resumo = "(sem texto)"
        urgencia = urgencia if urgencia in (0, 1, 2) else 1
        em_foco = urgencia < 2 and self._origem_em_foco(app)     # lido fora do lock (abre um arquivo pequeno)
        expira = self._expiracao(urgencia, timeout_ms, agora)
        duracao = (expira - agora) if expira is not None else 0.0
        with self._lock:
            if replaces_id in self._itens:
                n = self._itens[replaces_id]
                n.app, n.resumo, n.corpo, n.urgencia = app, resumo, corpo, urgencia
                n.icone, n.imagem, n.acoes, n.padrao = icone, imagem, acoes, bool(padrao)
                n.criada, n.expira_em, n.duracao, n.versao = agora, expira, duracao, n.versao + 1
                self._pausas.pop(n.id, None)
                self._registrar(n.id, app, resumo, corpo, urgencia, hora)
                return n.id
            repetida = self._repetida(app, resumo, corpo, hora)
            if repetida is not None:         # igual a uma que já está no histórico: só conta, sem cartão
                return repetida
            if self._enxurrada(app, agora):
                return self._ultimo_id.get(app, 0)
            if self._agrupa(app):            # um cartão por vez neste app (o histórico guarda todas)
                for velho in [o for o in self._itens.values() if o.app == app and agora - o.criada <= AGRUPAR_JANELA]:
                    self._fechar(velho.id, MOTIVO_EXPIROU)
            nid = self._novo_id()
            self._registrar(nid, app, resumo, corpo, urgencia, hora)
            self._ultimo_id[app] = nid
            if self.nao_perturbe and urgencia < 2:      # só histórico: sem cartão e sem som
                self._fechadas.append((nid, MOTIVO_EXPIROU))
                return nid
            if em_foco:                     # o usuário está no app: sem cartão e sem som, mas continua não lida
                self._fechadas.append((nid, MOTIVO_EXPIROU))
                return nid
            self._itens[nid] = Notificacao(nid, app, resumo, corpo, urgencia, agora, expira, 0, duracao,
                                           icone, imagem, acoes, bool(padrao))
            while len(self._itens) > self.max_guardadas:
                mais_velha = min(self._itens.values(), key=lambda x: x.criada)
                self._fechar(mais_velha.id, MOTIVO_EXPIROU)
            return nid

    def fechar(self, nid, motivo=MOTIVO_CHAMADA) -> bool:
        with self._lock:
            return self._fechar(nid, motivo)

    # ── histórico e não perturbe (o painel central) ──
    def historico(self) -> list:
        with self._lock:
            return [Registro(**vars(r)) for r in self._hist]

    def nao_lidas(self) -> int:
        with self._lock:
            return sum(1 for r in self._hist if not r.lida)

    def tem_critica_nao_lida(self) -> bool:
        with self._lock:
            return any(r.urgencia >= 2 and not r.lida for r in self._hist)

    def marcar_lidas(self):
        with self._lock:
            if any(not r.lida for r in self._hist):
                for r in self._hist:
                    r.lida = True
                self._rev += 1

    def limpar_historico(self):
        with self._lock:
            if self._hist:
                self._hist.clear()
                self._rev += 1

    def remover_historico(self, nid) -> bool:
        """Tira UMA notificação do histórico. False se o id não está lá."""
        with self._lock:
            for i, reg in enumerate(self._hist):
                if reg.id == nid:
                    del self._hist[i]
                    self._rev += 1
                    return True
        return False

    def definir_nao_perturbe(self, ligado: bool):
        with self._lock:
            if bool(ligado) != self.nao_perturbe:
                self.nao_perturbe = bool(ligado)
                self._rev += 1

    def rev(self) -> int:
        with self._lock:
            return self._rev

    def resumo_estado(self) -> dict:
        """O que a JBar e o painel leem do arquivo de estado (sem imagens, textos curtos)."""
        with self._lock:
            return {
                "unread": sum(1 for r in self._hist if not r.lida),
                "critical": any(r.urgencia >= 2 and not r.lida for r in self._hist),
                "dnd": self.nao_perturbe,
                "history": [{"id": r.id, "app": r.app, "resumo": r.resumo[:100], "corpo": r.corpo[:140],
                             "urgencia": r.urgencia, "hora": r.hora, "lida": r.lida, "n": r.repeticoes}
                            for r in self._hist],
            }

    def clicar(self, nid) -> bool:
        """Clique no cartão: dispara a ação padrão (se o app tem uma) e fecha."""
        with self._lock:
            n = self._itens.get(nid)
            if n is None:
                return False
            if n.padrao:
                self._acionadas.append((nid, "default"))
            return self._fechar(nid, MOTIVO_CLIQUE)

    def acionar(self, nid, chave) -> bool:
        """Clique num botão de ação: avisa o app e fecha."""
        with self._lock:
            n = self._itens.get(nid)
            if n is None or chave not in {k for k, _ in n.acoes}:
                return False
            self._acionadas.append((nid, chave))
            return self._fechar(nid, MOTIVO_CLIQUE)

    def segurar(self, nid, agora=None):
        """Mouse em cima: o relógio para."""
        agora = time.monotonic() if agora is None else agora
        with self._lock:
            if nid in self._itens and nid not in self._pausas:
                self._pausas[nid] = agora

    def soltar(self, nid, agora=None):
        agora = time.monotonic() if agora is None else agora
        with self._lock:
            inicio = self._pausas.pop(nid, None)
            n = self._itens.get(nid)
            if inicio is not None and n is not None and n.expira_em is not None:
                n.expira_em += max(0.0, agora - inicio)

    def expirar(self, agora=None) -> list:
        agora = time.monotonic() if agora is None else agora
        with self._lock:
            vencidas = [n.id for n in self._itens.values()
                        if n.expira_em is not None and n.expira_em <= agora and n.id not in self._pausas]
            for nid in vencidas:
                self._fechar(nid, MOTIVO_EXPIROU)
            return vencidas

    # ── saída ──
    def visiveis(self) -> list:
        """As mais novas primeiro, no máximo `max_visiveis`."""
        with self._lock:
            itens = sorted(self._itens.values(), key=lambda n: (n.criada, n.id), reverse=True)
            return itens[: self.max_visiveis]

    def ids(self) -> set:
        with self._lock:
            return set(self._itens)

    def total(self) -> int:
        with self._lock:
            return len(self._itens)

    def fracao(self, nid, agora=None) -> Optional[float]:
        """Quanto do tempo ainda resta (1.0 -> 0.0); None se a notificação não expira."""
        agora = time.monotonic() if agora is None else agora
        with self._lock:
            n = self._itens.get(nid)
            if n is None or n.expira_em is None or n.duracao <= 0:
                return None
            ref = self._pausas.get(nid, agora)
            return max(0.0, min(1.0, (n.expira_em - ref) / n.duracao))

    def pegar_fechadas(self) -> list:
        """[(id, motivo)] fechadas desde a última chamada (o D-Bus transforma em sinais)."""
        with self._lock:
            saida, self._fechadas = self._fechadas, []
            return saida

    def pegar_acionadas(self) -> list:
        """[(id, chave)] ações pedidas desde a última chamada (o D-Bus emite ActionInvoked)."""
        with self._lock:
            saida, self._acionadas = self._acionadas, []
            return saida

    # ── internos ──
    def _repetida(self, app, resumo, corpo, hora):
        """Id da entrada do histórico idêntica e recente (ex.: o Instagram reenvia ao recarregar a página)."""
        for reg in self._hist:
            if reg.app == app and reg.resumo == resumo and reg.corpo == corpo and 0 <= hora - reg.hora <= DEDUP_JANELA:
                reg.repeticoes += 1
                self._rev += 1
                return reg.id
        return None

    def _origem_em_foco(self, app) -> bool:
        if self.foco is None or any(g in app.lower() for g in AGRUPAR_PADRAO):
            return False                    # navegador: a janela em foco pode estar em outra aba
        try:
            return e_origem(app, self.foco() or "")
        except Exception:                   # foco é só uma dica: nunca derruba a notificação
            return False

    def _agrupa(self, app) -> bool:
        grupo = self.agrupar if self.agrupar is not None else AGRUPAR_PADRAO
        if grupo == "*":
            return True
        a = app.lower()
        return any(g and g in a for g in grupo)

    def _registrar(self, nid, app, resumo, corpo, urgencia, hora):
        """Entra (ou atualiza, se o app substituiu) no histórico como não lida."""
        for r in self._hist:
            if r.id == nid:
                r.app, r.resumo, r.corpo, r.urgencia, r.hora, r.lida = app, resumo, corpo, urgencia, hora, False
                break
        else:
            self._hist.insert(0, Registro(nid, app, resumo, corpo, urgencia, hora))
            del self._hist[HIST_MAX:]
        self._rev += 1

    def _fechar(self, nid, motivo) -> bool:
        if nid not in self._itens:
            return False
        if motivo == MOTIVO_CLIQUE:       # o usuário mexeu no cartão: está lida
            for r in self._hist:
                if r.id == nid and not r.lida:
                    r.lida = True
                    self._rev += 1
        del self._itens[nid]
        self._pausas.pop(nid, None)
        self._fechadas.append((nid, motivo))
        return True

    def _novo_id(self) -> int:
        for _ in range(0xFFFFFFFF):
            self._seq = self._seq + 1 if self._seq < 0xFFFFFFFF else 1
            if self._seq not in self._itens:
                return self._seq
        raise RuntimeError("sem ids livres")

    def _enxurrada(self, app, agora) -> bool:
        limite, janela = self.enxurrada
        fila = self._recentes.setdefault(app, deque())
        while fila and agora - fila[0] > janela:
            fila.popleft()
        if len(fila) >= limite:
            return True
        fila.append(agora)
        if len(self._recentes) > 200:   # app que nunca mais volta não fica na memória
            for chave in [k for k, f in self._recentes.items() if not f or agora - f[-1] > janela]:
                self._recentes.pop(chave, None)
        return False

    @staticmethod
    def _expiracao(urgencia, timeout_ms, agora):
        if not isinstance(timeout_ms, int) or timeout_ms < 0:    # -1: a daemon decide
            if urgencia >= 2:
                return None                                       # crítica: fica até clicar
            return agora + (ESPERA_BAIXA if urgencia == 0 else ESPERA_NORMAL)
        if timeout_ms == 0:
            return None
        return agora + min(timeout_ms / 1000.0, ESPERA_MAXIMA)


def parse_monitor(saida_xrandr: str):
    """(x, y, largura, altura) do monitor primário numa saída de `xrandr --current`; None se não achar."""
    achados = re.findall(r"^(\S+) connected( primary)? (\d+)x(\d+)\+(-?\d+)\+(-?\d+)", saida_xrandr or "", re.M)
    if not achados:
        return None
    escolhido = next((a for a in achados if a[1]), achados[0])
    _nome, _prim, w, h, x, y = escolhido
    return int(x), int(y), int(w), int(h)


def _rgb(cor, padrao=(31, 35, 53)):
    m = re.fullmatch(r"#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})", cor or "")
    return tuple(int(g, 16) for g in m.groups()) if m else padrao


def imagem_ppm(img, fundo=(31, 35, 53), alvo=ICONE):
    """image-data do D-Bus -> (largura, altura, bytes PPM) reduzida/ampliada para caber em `alvo` px.
    Transparência é misturada com a cor de fundo. None se a imagem for inválida."""
    try:
        w, h, rs, alfa, bits, canais, dados = img
        w, h, rs, bits, canais = int(w), int(h), int(rs), int(bits), int(canais)
        dados = bytes(dados)
    except (TypeError, ValueError):
        return None
    if bits != 8 or canais not in (3, 4) or not (0 < w <= MAX_IMG and 0 < h <= MAX_IMG):
        return None
    if rs < w * canais or len(dados) < rs * (h - 1) + w * canais:
        return None
    lado = max(w, h)
    ow, oh = max(1, round(w * alvo / lado)), max(1, round(h * alvo / lado))
    fr, fg, fb = fundo
    mistura = bool(alfa) and canais == 4
    saida = bytearray()
    for oy in range(oh):
        linha = min(h - 1, oy * h // oh) * rs
        for ox in range(ow):
            p = linha + min(w - 1, ox * w // ow) * canais
            r, g, b = dados[p], dados[p + 1], dados[p + 2]
            if mistura:
                a = dados[p + 3]
                r, g, b = (r * a + fr * (255 - a)) // 255, (g * a + fg * (255 - a)) // 255, \
                          (b * a + fb * (255 - a)) // 255
            saida += bytes((r, g, b))
    return ow, oh, b"P6\n%d %d\n255\n" % (ow, oh) + bytes(saida)


# ── D-Bus: despacho das chamadas (puro; a conexão fica em outra camada) ──────────
INTROSPECT_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.freedesktop.Notifications">
    <method name="GetCapabilities"><arg direction="out" type="as"/></method>
    <method name="Notify">
      <arg direction="in" type="s"/><arg direction="in" type="u"/><arg direction="in" type="s"/>
      <arg direction="in" type="s"/><arg direction="in" type="s"/><arg direction="in" type="as"/>
      <arg direction="in" type="a{sv}"/><arg direction="in" type="i"/><arg direction="out" type="u"/>
    </method>
    <method name="CloseNotification"><arg direction="in" type="u"/></method>
    <method name="GetServerInformation">
      <arg direction="out" type="s"/><arg direction="out" type="s"/>
      <arg direction="out" type="s"/><arg direction="out" type="s"/>
    </method>
    <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
    <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
  </interface>
</node>"""


def _valor(v):
    """jeepney entrega variantes como (assinatura, valor); tira o invólucro."""
    if isinstance(v, (tuple, list)) and len(v) == 2 and isinstance(v[0], str):
        return v[1]
    return v


def _urgencia(dicas) -> int:
    try:
        return int(_valor(dicas.get("urgency", 1)))
    except (AttributeError, TypeError, ValueError):
        return 1


def _dica_texto(dicas, *nomes) -> str:
    for nome in nomes:
        v = _valor(dicas.get(nome))
        if isinstance(v, str) and v:
            return v
    return ""


def _dica_imagem(dicas):
    """Hint image-data (w, h, rowstride, alpha, bits, canais, bytes) se existir e for razoável."""
    for nome in ("image-data", "image_data", "icon_data"):
        v = _valor(dicas.get(nome))
        if isinstance(v, (tuple, list)) and len(v) == 7:
            try:
                if 0 < int(v[0]) <= MAX_IMG and 0 < int(v[1]) <= MAX_IMG and len(v[6]) <= MAX_BYTES_IMG:
                    return tuple(v)
            except (TypeError, ValueError):
                pass
    return None


def despachar(gerente: Gerente, interface, membro, corpo):
    """Responde a uma chamada de método: devolve (assinatura, valores). LookupError = método desconhecido;
    ValueError = argumentos inválidos."""
    corpo = tuple(corpo or ())
    if interface in (None, NOME_BUS):
        if membro == "GetServerInformation":
            return "ssss", ("JToast", "JDev", VERSAO, "1.2")
        if membro == "GetCapabilities":
            # Sem "persistence": nada sobrevive ao reinicio do JToast, e anunciar
            # o que nao faz faz o app guardar notificacao esperando que ela volte.
            return "as", (["body", "actions", "icon-static"],)
        if membro == "Notify":
            try:
                app, rid, icone, resumo, texto, acoes, dicas, timeout = corpo
                dicas = dicas if isinstance(dicas, dict) else {}
                padrao, lista = limpar_acoes(acoes)
                imagem = _dica_imagem(dicas)
                icone = _dica_texto(dicas, "image-path", "image_path") or (icone if isinstance(icone, str) else "") \
                    or _dica_texto(dicas, "desktop-entry")
                nid = gerente.notificar(app, rid, resumo, texto, _urgencia(dicas), timeout,
                                        icone=icone, imagem=imagem, acoes=lista, padrao=padrao)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Notify inválido: {exc}") from exc
            return "u", (nid,)
        if membro == "CloseNotification":
            try:
                gerente.fechar(int(corpo[0]), MOTIVO_CHAMADA)
            except (IndexError, TypeError, ValueError) as exc:
                raise ValueError("CloseNotification inválido") from exc
            return "", ()
    if interface == "org.freedesktop.DBus.Introspectable" and membro == "Introspect":
        return "s", (INTROSPECT_XML,)
    if interface == "org.freedesktop.DBus.Peer" and membro == "Ping":
        return "", ()
    raise LookupError(f"{interface}.{membro}")


# ══════════════════════════════════════════════════════════════════════════════
#  D-Bus (jeepney) numa thread própria
# ══════════════════════════════════════════════════════════════════════════════
def conectar_dbus():
    """Abre a conexão e toma o nome de serviço. Levanta RuntimeError com mensagem clara se não der."""
    try:
        from jeepney import DBusAddress, new_method_call
        from jeepney.io.blocking import open_dbus_connection
    except ImportError as exc:
        raise RuntimeError("falta o jeepney:  pip install --user --break-system-packages jeepney") from exc
    try:
        conn = open_dbus_connection(bus="SESSION")
    except Exception as exc:
        raise RuntimeError(f"sem barramento D-Bus de sessão ({exc})") from exc
    bus = DBusAddress("/org/freedesktop/DBus", bus_name="org.freedesktop.DBus", interface="org.freedesktop.DBus")
    resposta = conn.send_and_get_reply(new_method_call(bus, "RequestName", "su", (NOME_BUS, 4)), timeout=3)
    codigo = resposta.body[0] if resposta.body else 0
    if codigo not in (1, 4):   # 1 = dono; 4 = já era
        conn.close()
        raise RuntimeError("outro programa de notificação já está ativo (dunst, mako...). Feche-o antes.")
    return conn


def servir(conn, gerente: Gerente, parar: threading.Event):
    """Laço do D-Bus: responde às chamadas e emite ActionInvoked/NotificationClosed. Nunca mexe no Tk."""
    from jeepney import DBusAddress, HeaderFields, MessageType, new_error, new_method_return, new_signal
    emissor = DBusAddress(CAMINHO_BUS, interface=NOME_BUS)
    while not parar.is_set():
        try:
            for nid, chave in gerente.pegar_acionadas():       # ação antes do fechamento
                conn.send(new_signal(emissor, "ActionInvoked", "us", (nid, chave)))
            for nid, motivo in gerente.pegar_fechadas():
                conn.send(new_signal(emissor, "NotificationClosed", "uu", (nid, motivo)))
            try:
                msg = conn.receive(timeout=0.2)
            except TimeoutError:
                continue
            campos = msg.header.fields
            if msg.header.message_type != MessageType.method_call:
                continue
            try:
                assinatura, valores = despachar(gerente, campos.get(HeaderFields.interface),
                                                campos.get(HeaderFields.member), msg.body)
                resposta = new_method_return(msg, assinatura, valores)
            except LookupError:
                resposta = new_error(msg, "org.freedesktop.DBus.Error.UnknownMethod", "s", ("método desconhecido",))
            except ValueError as exc:
                resposta = new_error(msg, "org.freedesktop.DBus.Error.InvalidArgs", "s", (str(exc),))
            conn.send(resposta)
        except (OSError, EOFError):   # a conexão caiu: não há o que fazer além de sair
            break
        except Exception as exc:      # um pedido ruim nunca derruba o serviço
            print(f"JToast: erro ao tratar mensagem: {exc!r}", file=sys.stderr)
    try:
        conn.close()
    except Exception:
        pass
    parar.set()      # perdeu o D-Bus (ex.: a sessão acabou): a interface também encerra


# ══════════════════════════════════════════════════════════════════════════════
#  Apoio da interface: ícones, som, estado, monitor
# ══════════════════════════════════════════════════════════════════════════════
_icones: dict = {}


def achar_icone(nome) -> Optional[str]:
    """Nome de ícone (ou caminho/file://) -> arquivo PNG/GIF/PPM carregável pelo Tk; None se não achar."""
    if not nome or not isinstance(nome, str):
        return None
    if nome in _icones:
        return _icones[nome]
    achado = None
    caminho = unquote(nome[7:]) if nome.startswith("file://") else nome
    try:
        if caminho.startswith("/"):
            if os.path.isfile(caminho) and os.path.getsize(caminho) <= 4_000_000:
                achado = caminho
        elif RE_NOME_ICONE.match(nome):
            bases = [os.path.expanduser("~/.local/share/icons"), "/usr/share/icons"]
            for tam in ("48x48", "64x64", "128x128", "96x96", "256x256", "32x32"):
                for base in bases:
                    achados = glob.glob(f"{base}/*/{tam}/apps/{nome}.png")
                    achados.sort(key=lambda p: ("hicolor" not in p, p))
                    if achados:
                        achado = achados[0]
                        break
                if achado:
                    break
            if not achado and os.path.isfile(f"/usr/share/pixmaps/{nome}.png"):
                achado = f"/usr/share/pixmaps/{nome}.png"
    except OSError:
        achado = None
    if len(_icones) > 200:
        _icones.clear()
    _icones[nome] = achado
    return achado


_som = {"ultimo": 0.0}


def _rodar(cmd):
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def tocar_som(urgencia):
    """Som curto do tema freedesktop (canberra-gtk-play, ou paplay/pw-play). Baixa urgência é muda."""
    if urgencia == 0 or os.environ.get("JTOAST_SOM", "1") == "0":
        return
    agora = time.monotonic()
    if agora - _som["ultimo"] < 1.0:
        return
    _som["ultimo"] = agora
    evento = "dialog-warning" if urgencia >= 2 else "message"
    cmd = None
    if shutil.which("canberra-gtk-play"):
        cmd = ["canberra-gtk-play", "-i", evento]
    else:
        for player in ("paplay", "pw-play"):
            if not shutil.which(player):
                continue
            for ext in ("oga", "ogg", "wav"):
                arq = f"/usr/share/sounds/freedesktop/stereo/{evento}.{ext}"
                if os.path.exists(arq):
                    cmd = [player, arq]
                    break
            if cmd:
                break
    if cmd:
        threading.Thread(target=_rodar, args=(cmd,), daemon=True).start()


def _estado_path() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "jtoast-state.json")


def escrever_estado(count: int, caminho: Optional[str] = None, extra: Optional[dict] = None) -> None:
    """Escrita atômica do estado que a JBar lê. Nunca levanta."""
    caminho = caminho or _estado_path()
    try:
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        tmp = f"{caminho}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({**(extra or {}), "pid": os.getpid(), "count": int(count)}, f)
        os.replace(tmp, caminho)
    except OSError:
        pass


def _jwm_estado_path() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "jwm-state.json")


def foco_do_jwm(caminho: Optional[str] = None) -> Optional[str]:
    """WM_CLASS (minúscula) da janela focada, lida do estado do JWM. None se não há janela focada, se o JWM
    não publicou o campo ou se o arquivo é de um JWM que já morreu."""
    try:
        with open(caminho or _jwm_estado_path(), encoding="utf-8") as f:
            dados = json.load(f)
        pid, classe = dados.get("pid"), dados.get("wm_class")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if not isinstance(classe, str) or not classe.strip():
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None                         # estado velho: o JWM caiu sem apagar o arquivo
    except OSError:
        pass                                # existe, só não é nosso
    return classe.lower()


def _cmd_path() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "jtoast-cmd.json")


def aplicar_comando(gerente: Gerente, dados) -> bool:
    """Executa um comando vindo do painel. False se for desconhecido ou malformado."""
    if not isinstance(dados, dict):
        return False
    cmd = dados.get("cmd")
    if cmd == "limpar":
        gerente.limpar_historico()
    elif cmd == "lidas":
        gerente.marcar_lidas()
    elif cmd == "remover" and isinstance(dados.get("valor"), int) and not isinstance(dados.get("valor"), bool):
        gerente.remover_historico(dados["valor"])
    elif cmd == "dnd" and isinstance(dados.get("valor"), bool):
        gerente.definir_nao_perturbe(dados["valor"])
    else:
        return False
    return True


class VigiaComandos:
    """Observa o arquivo de comandos (barato: um stat por verificação). Comando velho, de antes de o
    JToast subir, é ignorado: só vale `seq` maior que o último visto."""

    def __init__(self, gerente: Gerente, caminho: Optional[str] = None):
        self.g = gerente
        self.caminho = caminho or _cmd_path()
        self._mtime = None
        self.visto = 0
        dados = self._ler()
        if isinstance(dados, dict) and isinstance(dados.get("seq"), int):
            self.visto = dados["seq"]

    def _ler(self):
        try:
            with open(self.caminho, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def verificar(self) -> bool:
        try:
            m = os.stat(self.caminho).st_mtime_ns
        except OSError:
            return False
        if m == self._mtime:
            return False
        self._mtime = m
        dados = self._ler()
        seq = dados.get("seq") if isinstance(dados, dict) else None
        if not isinstance(seq, int) or isinstance(seq, bool) or seq <= self.visto:
            return False
        self.visto = seq
        return aplicar_comando(self.g, dados)


_cache_monitor = {"quando": 0.0, "valor": None}


def monitor_principal(tk_root):
    """Retângulo do monitor primário (via xrandr, lembrado por 5 s); sem xrandr, a tela inteira do Tk."""
    agora = time.monotonic()
    if _cache_monitor["valor"] is None or agora - _cache_monitor["quando"] > 5.0:
        _cache_monitor.update(quando=agora, valor=_consultar_monitor(tk_root))
    return _cache_monitor["valor"]


def _consultar_monitor(tk_root):
    try:
        saida = subprocess.run(["xrandr", "--current"], capture_output=True, text=True, timeout=2).stdout
        achado = parse_monitor(saida)
        if achado:
            return achado
    except (OSError, subprocess.SubprocessError):
        pass
    return 0, 0, tk_root.winfo_screenwidth(), tk_root.winfo_screenheight()


# ══════════════════════════════════════════════════════════════════════════════
#  Interface (Tk)
# ══════════════════════════════════════════════════════════════════════════════
class Interface:
    def __init__(self, root, gerente: Gerente, parar: Optional[threading.Event] = None, demo=False):
        import tkinter as tk
        from tkinter import font
        self.tk = tk
        self.fontmod = font
        self.root = root
        self.g = gerente
        self.parar = parar
        self.demo = demo
        self.janelas: dict = {}          # id -> (versao, Toplevel)
        self.geometrias: dict = {}       # id -> última geometria aplicada
        self.rects: dict = {}            # id -> (x, y, w, h) de destino
        self.mostradas: set = set()      # ids cujo Toplevel atual já foi exibido
        self.vistos: set = set()         # ids que já tiveram entrada animada e som
        self.anim: dict = {}             # id -> instante em que a entrada começou
        self.barras: dict = {}           # id -> [canvas, retângulo, última largura]
        self.imagens: dict = {}          # id -> PhotoImage (o Tk perde a imagem se ninguém segurar)
        self._fontes_antigas: list = []
        self.ultimo_count = None
        self.vigia = VigiaComandos(gerente)
        self._n_tick = 0
        self._carregar_tema()
        self._tema_mtime = self._mtime_tema()
        self.root.after(TICK_MS, self.tick)

    # ── tema ──
    def _carregar_tema(self, recarregar=False):
        font = self.fontmod
        try:
            import jcore.jtheme as t
            if recarregar:
                importlib.reload(t)
            self.cores = {"fundo": t.PILL_BG, "linha": t.LINE, "fg": t.FG, "dim": t.DIM,
                          0: t.DIM, 1: t.BLUE, 2: t.RED}
            tamanho = max(10, int(getattr(t, "BAR_FONT", 12)))
            escolher = getattr(t, "escolher_fonte", None)
            familia = escolher(set(font.families())) if escolher else None
        except (ImportError, AttributeError):
            self.cores = {"fundo": "#1f2335", "linha": "#292e42", "fg": "#c0caf5", "dim": "#7a88b8",
                          0: "#565f89", 1: "#7aa2f7", 2: "#f7768e"}
            tamanho, familia = 11, None
        familia = familia or "TkDefaultFont"
        self._fontes_antigas += [getattr(self, n) for n in ("f_normal", "f_titulo", "f_pequena") if hasattr(self, n)]
        self.f_normal = font.Font(family=familia, size=tamanho)
        self.f_titulo = font.Font(family=familia, size=tamanho + 1, weight="bold")
        self.f_pequena = font.Font(family=familia, size=max(8, tamanho - 3), weight="bold")

    @staticmethod
    def _mtime_tema():
        try:
            import jcore.jtheme as t
            arq = t._arquivo()
            return os.path.getmtime(arq) if arq and os.path.exists(arq) else None
        except Exception:
            return None

    def _atualizar_tema(self):
        """Trocou de tema com o JToast aberto? Os próximos cartões já saem com as cores novas."""
        mt = self._mtime_tema()
        if mt != self._tema_mtime:
            self._tema_mtime = mt
            try:
                self._carregar_tema(recarregar=True)
            except Exception as exc:
                print(f"JToast: não consegui recarregar o tema: {exc!r}", file=sys.stderr)

    # ── laço ──
    def tick(self):
        if self.parar is not None and self.parar.is_set():
            self.root.quit()
            return
        try:
            if self.demo:
                for nid, chave in self.g.pegar_acionadas():
                    print(f"JToast demo: ação {chave!r} na notificação {nid}")
            self._n_tick += 1
            if self._n_tick % 5 == 0:
                self.vigia.verificar()
            self._hover()
            self.g.expirar()
            self._reconciliar()
            self._progresso()
            self.vistos &= self.g.ids()
            chave = (self.g.total(), self.g.rev())
            if chave != self.ultimo_count:
                self.ultimo_count = chave
                escrever_estado(chave[0], extra=self.g.resumo_estado())
        except Exception as exc:    # a interface nunca morre por causa de um cartão
            print(f"JToast: erro na interface: {exc!r}", file=sys.stderr)
        self.root.after(TICK_MS, self.tick)

    def _hover(self):
        """Mouse em cima de um cartão segura o relógio dele."""
        try:
            px, py = self.root.winfo_pointerxy()
        except self.tk.TclError:
            return
        for nid, (x, y, w, h) in list(self.rects.items()):
            if nid in self.janelas:
                dentro = x <= px < x + w and y <= py < y + h
                (self.g.segurar if dentro else self.g.soltar)(nid)

    def _progresso(self):
        for nid, b in list(self.barras.items()):
            f = self.g.fracao(nid)
            if f is None:
                continue
            largura = int((LARGURA - 8) * f)
            if largura != b[2]:
                b[2] = largura
                try:
                    b[0].coords(b[1], 0, 0, largura, 3)
                except self.tk.TclError:
                    pass

    def _reconciliar(self):
        visiveis = self.g.visiveis()
        ids = {n.id for n in visiveis}
        if not visiveis and not self.janelas:
            return
        for nid in [i for i in self.janelas if i not in ids]:
            self._destruir(nid)
        mx, my, mw, mh = monitor_principal(self.root)
        x = mx + mw - LARGURA - MARGEM
        y = my + mh - MARGEM
        # A mais nova fica embaixo; as anteriores são empilhadas acima dela.
        for n in reversed(visiveis):
            atual = self.janelas.get(n.id)
            if atual is None or atual[0] != n.versao:
                if atual is not None:
                    self._destruir(n.id)
                self.janelas[n.id] = (n.versao, self._criar(n))
            top = self.janelas[n.id][1]
            top.update_idletasks()
            h = top.winfo_reqheight()
            y -= h
            self.rects[n.id] = (x, y, LARGURA, h)
            if n.id not in self.mostradas:
                self._apresentar(n, top)
            elif n.id not in self.anim:
                self._geom(n.id, top)
            y -= ESPACO

    def _geom(self, nid, top):
        x, y, w, h = self.rects[nid]
        geom = f"{w}x{h}+{x}+{y}"
        if self.geometrias.get(nid) != geom:
            top.geometry(geom)
            self.geometrias[nid] = geom

    def _apresentar(self, n, top):
        """Primeira exibição: desliza e aparece com fade (e toca o som). Recriado por substituição: só aparece."""
        self.mostradas.add(n.id)
        if n.id not in self.vistos:
            self.vistos.add(n.id)
            x, y, w, h = self.rects[n.id]
            self._alfa(top, 0.0)
            top.geometry(f"{w}x{h}+{x + DESLOC}+{y}")
            self.anim[n.id] = time.monotonic()
            tocar_som(n.urgencia)
            if len(self.anim) == 1:
                self.root.after(16, self._animar)
        else:
            self._geom(n.id, top)
        top.deiconify()
        top.lift()

    def _animar(self):
        agora = time.monotonic()
        fim = []
        for nid, t0 in list(self.anim.items()):
            j = self.janelas.get(nid)
            if j is None:
                fim.append(nid)
                continue
            p = min(1.0, (agora - t0) / DURACAO_ENTRADA)
            e = 1 - (1 - p) ** 3
            x, y, w, h = self.rects[nid]
            try:
                j[1].geometry(f"{w}x{h}+{x + int(DESLOC * (1 - e))}+{y}")
            except self.tk.TclError:
                pass
            self._alfa(j[1], ALFA * e)
            if p >= 1.0:
                fim.append(nid)
                self.geometrias[nid] = f"{w}x{h}+{x}+{y}"
        for nid in fim:
            self.anim.pop(nid, None)
        if self.anim:
            self.root.after(16, self._animar)

    def _alfa(self, top, valor):
        try:
            top.wm_attributes("-alpha", valor)
        except self.tk.TclError:
            pass

    def _destruir(self, nid):
        _v, top = self.janelas.pop(nid, (0, None))
        for tabela in (self.geometrias, self.rects, self.anim, self.barras, self.imagens):
            tabela.pop(nid, None)
        self.mostradas.discard(nid)
        self.g.soltar(nid)
        if top is not None:
            try:
                top.destroy()
            except self.tk.TclError:
                pass

    # ── desenho do cartão ──
    def _foto(self, n: Notificacao):
        """Foto/ícone do cartão como PhotoImage de no máximo ICONE px; None se não houver."""
        tk = self.tk
        try:
            if n.imagem:
                r = imagem_ppm(n.imagem, _rgb(self.cores["fundo"]), ICONE)
                if r:
                    return tk.PhotoImage(data=r[2])
            arq = achar_icone(n.icone)
            if arq:
                img = tk.PhotoImage(file=arq)
                m = max(img.width(), img.height())
                if m > ICONE:
                    img = img.subsample(math.ceil(m / ICONE))
                elif 0 < m and m * 2 <= ICONE:
                    img = img.zoom(ICONE // m)
                return img
        except (tk.TclError, ValueError, OSError):
            pass
        return None

    def _criar(self, n: Notificacao):
        tk = self.tk
        self._atualizar_tema()
        c = self.cores
        acento = c.get(n.urgencia, c[1])
        top = tk.Toplevel(self.root)
        top.withdraw()
        top.overrideredirect(True)          # o JWM não gerencia: sem foco, mosaico ou borda
        for atributo, valor in (("-type", "notification"), ("-topmost", True)):
            try:
                top.wm_attributes(atributo, valor)
            except tk.TclError:
                pass
        self._alfa(top, ALFA)
        quadro = tk.Frame(top, bg=c["fundo"], highlightthickness=1, highlightbackground=acento)
        quadro.pack(fill=tk.BOTH, expand=True)
        if n.urgencia < 2:                  # a borda "pisca" no acento e assenta; crítica fica marcada
            top.after(900, lambda: self._assentar(quadro, c["linha"]))
        tk.Frame(quadro, bg=acento, width=6).pack(side=tk.LEFT, fill=tk.Y)
        direita = tk.Frame(quadro, bg=c["fundo"])
        direita.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        if n.expira_em is not None:
            barra = tk.Canvas(direita, height=3, bg=c["fundo"], highlightthickness=0, bd=0)
            barra.pack(side=tk.BOTTOM, fill=tk.X)
            ret = barra.create_rectangle(0, 0, LARGURA - 8, 3, fill=acento, width=0)
            self.barras[n.id] = [barra, ret, LARGURA - 8]
        miolo = tk.Frame(direita, bg=c["fundo"])
        miolo.pack(fill=tk.BOTH, expand=True, padx=14, pady=(12, 8))
        espaco = LARGURA - 6 - 2 - 28
        especiais = set()
        foto = self._foto(n)
        if foto is not None:
            self.imagens[n.id] = foto
            tk.Label(miolo, image=foto, bg=c["fundo"], bd=0).pack(side=tk.LEFT, anchor="n", padx=(0, 12))
            espaco -= ICONE + 12
        col = tk.Frame(miolo, bg=c["fundo"])
        col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        cab = tk.Frame(col, bg=c["fundo"])
        cab.pack(fill=tk.X)
        etiqueta = n.app.upper() + ("   CRÍTICA" if n.urgencia == 2 else "")
        tk.Label(cab, text=etiqueta, bg=c["fundo"], fg=acento if n.urgencia == 2 else c["dim"],
                 font=self.f_pequena, anchor="w").pack(side=tk.LEFT)
        x_btn = tk.Label(cab, text="×", bg=c["fundo"], fg=c["dim"], font=self.f_titulo, cursor="hand2")
        x_btn.pack(side=tk.RIGHT)
        x_btn.bind("<Button-1>", lambda _e, i=n.id: self.g.fechar(i, MOTIVO_CLIQUE))
        x_btn.bind("<Enter>", lambda _e, w=x_btn: w.config(fg=c["fg"]))
        x_btn.bind("<Leave>", lambda _e, w=x_btn: w.config(fg=c["dim"]))
        especiais.add(x_btn)
        if n.resumo:
            tk.Label(col, text=n.resumo, bg=c["fundo"], fg=c["fg"], font=self.f_titulo, anchor="w",
                     justify="left", wraplength=espaco).pack(fill=tk.X, pady=(2, 0))
        if n.corpo:
            tk.Label(col, text=n.corpo, bg=c["fundo"], fg=c["fg"], font=self.f_normal, anchor="w",
                     justify="left", wraplength=espaco).pack(fill=tk.X, pady=(3, 0))
        if n.acoes:
            linha = tk.Frame(col, bg=c["fundo"])
            linha.pack(fill=tk.X, pady=(10, 0))
            for chave, rotulo in n.acoes:
                b = tk.Label(linha, text=rotulo, bg=c["linha"], fg=acento, font=self.f_pequena,
                             padx=12, pady=5, cursor="hand2")
                b.pack(side=tk.LEFT, padx=(0, 8))
                b.bind("<Button-1>", lambda _e, i=n.id, k=chave: self.g.acionar(i, k))
                b.bind("<Enter>", lambda _e, w=b: w.config(bg=acento, fg=c["fundo"]))
                b.bind("<Leave>", lambda _e, w=b: w.config(bg=c["linha"], fg=acento))
                especiais.add(b)
        self._ligar_clique(top, n.id, especiais)
        return top

    def _assentar(self, quadro, cor):
        try:
            quadro.config(highlightbackground=cor)
        except self.tk.TclError:
            pass

    def _ligar_clique(self, widget, nid, pular):
        """Clique esquerdo = ação padrão do app + fecha; direito = só fecha."""
        if widget not in pular:
            widget.bind("<Button-1>", lambda _e, i=nid: self.g.clicar(i))
            widget.bind("<Button-3>", lambda _e, i=nid: self.g.fechar(i, MOTIVO_CLIQUE))
        for filho in widget.winfo_children():
            self._ligar_clique(filho, nid, pular)


# ══════════════════════════════════════════════════════════════════════════════
def _imagem_demo():
    w = h = 64
    dados = bytearray()
    for y in range(h):
        for x in range(w):
            dados += bytes((255 * x // w, 120, 255 * y // h, 255))
    return (w, h, w * 4, True, 8, 4, bytes(dados))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--version" in argv:
        print(f"JToast {VERSAO}")
        return 0
    demo = "--demo" in argv
    foco = None if demo or os.environ.get("JTOAST_FOCO", "1") == "0" else foco_do_jwm
    gerente = Gerente(foco=foco)
    conn = None
    if not demo:
        try:
            conn = conectar_dbus()
        except RuntimeError as exc:
            print(f"JToast: {exc}", file=sys.stderr)
            return 1
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    parar = threading.Event()
    Interface(root, gerente, parar, demo)
    if demo:
        gerente.notificar("Firefox", 0, "Nova mensagem em exemplo.com", "Fulana: você viu o que mandei ontem?",
                          1, 20000, icone="firefox", imagem=_imagem_demo(),
                          acoes=(("responder", "Responder"), ("silenciar", "Silenciar")), padrao=True)
        gerente.notificar("JBar", 0, "Baixa urgência", "Some em 4 segundos, sem som.", 0, -1)
        gerente.notificar("Sistema", 0, "Bateria crítica", "Fica até você clicar.\nSegunda linha do corpo.", 2, -1,
                          acoes=(("ok", "Entendi"),))
    else:
        threading.Thread(target=servir, args=(conn, gerente, parar), daemon=True).start()
    try:
        root.mainloop()
    finally:
        parar.set()
        escrever_estado(0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
