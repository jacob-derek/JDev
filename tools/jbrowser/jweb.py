#!/usr/bin/env python3
"""Modo web do JBrowser: janela, barra, atalhos e perfil sao nossos; o WebKitGTK so renderiza."""
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import extras
import jyt
import senhas
from abas import Abas

AQUI = Path(__file__).resolve().parent
# UA compativel com o motor real (WebKit, formato Safari): alguns sites
# (Muse) barram navegador desconhecido como "audiencia nao liberada", mas
# nao fingimos Chrome/Chromium. A janela continua sendo o JBrowser.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.4 Safari/605.1.15")
INSTALAR = "sudo xbps-install -S python3-gobject libwebkit2gtk41"
MUNDO = "jbrowser"
INICIAL = "https://cortisolnewtab.netlify.app/"
FUNDO_PADRAO = "#1a1b26"  # bg do tokyonight: se o jtheme falhar, ainda nao pisca branco


class FaltaDependencia(Exception):
    pass


def normalizar(texto):
    """Do que foi digitado para uma url, caminho local, yt: ou busca."""
    t = texto.strip()
    if t.startswith("yt "):
        return "yt:" + quote(t[3:].strip())
    if t.startswith(("yt:", "file://", "http://", "https://", "about:")):
        return t
    if t.startswith(("/", "~", ".")) or Path(t).exists():
        return Path(t).expanduser().resolve().as_uri()
    if t == "localhost" or t.startswith(("localhost:", "localhost/", "127.0.0.1")):
        return "http://" + t
    if "://" in t or (" " not in t and "." in t):
        return t if "://" in t else "https://" + t
    return "https://duckduckgo.com/?" + urlencode({"q": t})


def rota(url, forcar=None):
    """'web' (WebKit) ou 'proprio'. forcar: None, 'web' ou 'proprio'. Recebe url normalizada."""
    if forcar == "proprio" or url.startswith("yt:"):
        return "proprio"
    if forcar == "web":
        return "web"
    # links de video do YouTube continuam indo para o mpv (jyt.py)
    if urlsplit(url).scheme in ("http", "https") and not jyt.video_id(url):
        return "web"
    return "proprio"


def destino_inicial(url=None, relacionada=None):
    """URL de abertura: a pedida; sem pedido, a inicial. Aba relacionada (window.open)
    nao carrega nada aqui: quem navega e a pagina que abriu."""
    if url:
        return url
    return None if relacionada else INICIAL


def _suave(t):
    """Mesma suavizacao do JRun/JTerm: cubica de saida, t de 0 a 1."""
    t = min(1.0, max(0.0, t))
    return 1 - (1 - t) ** 3


def _misturar(a, b, t):
    """Cor #rrggbb entre a e b (letra nasce na cor de foco e assenta no fg)."""
    try:
        ca = tuple(int(a[i:i + 2], 16) for i in (1, 3, 5))
        cb = tuple(int(b[i:i + 2], 16) for i in (1, 3, 5))
    except (TypeError, ValueError, IndexError):
        return b
    return tuple(round(x + (y - x) * t) / 255 for x, y in zip(ca, cb))


def cor_fundo(tema):
    """Fundo pre-pintura da pagina: o bg do tema (claro nos temas claros, sem
    forcar escuro em pagina clara nenhuma). Sem tema, o padrao escuro."""
    cor = (tema or {}).get("bg") or ""
    return cor if len(cor) == 7 and cor.startswith("#") else FUNDO_PADRAO


def pasta_perfil():
    return Path.home() / ".local/share/jbrowser/webkit"


def preparar_ambiente(env=None):
    """Modos de renderizacao (JBROWSER_RENDER), para comparar na maquina real:
    padrao: DMA-BUF + composicao acelerada sob demanda (o mais rapido quando
    o driver/compositor colabora); shm: sem DMA-BUF, mas mantem composicao
    acelerada via memoria compartilhada (meio-termo contra fantasma/artefato
    de quadro parcial, ex.: avatar animado bugado); seguro: tudo em software,
    sem DMA-BUF nem composicao (correto, porem CPU); rapido: composicao
    acelerada forcada sempre. Precisa rodar antes de criar contexto/WebView.
    Valor ja presente no ambiente nunca e sobrescrito."""
    env = os.environ if env is None else env
    modo = env.get("JBROWSER_RENDER", "").lower()
    if modo == "seguro":
        env.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
        env.setdefault("WEBKIT_DISABLE_COMPOSITING_MODE", "1")
    elif modo == "shm":
        env.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
    elif modo == "rapido":
        env.setdefault("WEBKIT_FORCE_COMPOSITING_MODE", "1")
    # bridge de acessibilidade (AT-SPI) do GTK3/WebKitGTK custa caro em pagina
    # pesada e nao e usada aqui; JBROWSER_A11Y=1 mantem ligado
    if env.get("JBROWSER_A11Y", "").lower() != "1":
        env.setdefault("NO_AT_BRIDGE", "1")
        env.setdefault("GTK_A11Y", "none")
    return env


def politica_hardware(env=None):
    """Politica de aceleracao: JBROWSER_WEBKIT_HARDWARE=never|always|ondemand
    manda; sem ele, o modo de render decide (seguro=software, rapido=sempre,
    padrao/shm=sob demanda, so onde a pagina pede: canvas, video, animacao)."""
    env = os.environ if env is None else env
    explicita = {"never": "NEVER", "always": "ALWAYS", "ondemand": "ON_DEMAND"}.get(
        env.get("JBROWSER_WEBKIT_HARDWARE", "").lower())
    if explicita:
        return explicita
    return {"seguro": "NEVER", "rapido": "ALWAYS"}.get(
        env.get("JBROWSER_RENDER", "").lower(), "ON_DEMAND")


def mudo_inativa(env=None):
    """Aba inativa ja fica oculta na pilha (visibility hidden: o WebKit freia
    requestAnimationFrame e timers dela). JBROWSER_ABAS_INATIVAS=mudo tambem
    silencia o audio das inativas; padrao nao, para musica em segundo plano."""
    env = os.environ if env is None else env
    return env.get("JBROWSER_ABAS_INATIVAS", "").lower() == "mudo"


def ortografia(env=None):
    """Corretor ortografico desligado por padrao: em pagina pesada ele disputa
    a thread da UI a cada tecla (campo do Muse). JBROWSER_ORTOGRAFIA=1 liga."""
    env = os.environ if env is None else env
    return env.get("JBROWSER_ORTOGRAFIA", "").lower() == "1"


def politica_cookies(env=None):
    """Cookies de terceiros liberados por padrao: login Google/YouTube (e
    Muse) fecha entre dominios diferentes (accounts.google.com dentro de
    youtube.com e afins) e sem eles a sessao nao se mantem. O WebKitGTK so
    oferece sempre/nunca/sem-terceiros, sem allowlist por dominio, entao o
    padrao e ALWAYS e a privacidade fica no opt-out explicito:
    JBROWSER_COOKIES=sem-terceiros volta a bloquear terceiros (login Google
    pode pedir senha de novo) e JBROWSER_COOKIES=nunca nao guarda cookie
    nenhum. JBROWSER_COOKIES=terceiros continua valendo, igual ao padrao."""
    env = os.environ if env is None else env
    pedido = env.get("JBROWSER_COOKIES", "").strip().lower()
    if pedido in ("sem-terceiros", "sem_terceiros", "sem terceiros",
                  "privado", "no-third-party", "no_third_party"):
        return "NO_THIRD_PARTY"
    if pedido in ("nunca", "nenhum", "never", "0"):
        return "NEVER"
    return "ALWAYS"


def _campo_cookie(cookie, *nomes):
    """Le campo de Soup.Cookie/dict sem nunca pedir o valor do cookie."""
    for nome in nomes:
        if isinstance(cookie, dict) and nome in cookie:
            return cookie[nome]
        valor = getattr(cookie, nome, None)
        if callable(valor):
            try:
                return valor()
            except Exception:
                continue
        if valor is not None:
            return valor
        props = getattr(cookie, "props", None)
        valor = getattr(props, nome, None) if props is not None else None
        if valor is not None:
            return valor
    return None


def dominio_cookie(valor):
    """Dominio normalizado para agrupar: sem ponto inicial, minusculo."""
    return str(valor or "").strip().lower().lstrip(".").rstrip(".")


def resumir_cookie(cookie):
    """Resumo seguro para UI: nome/dominio/caminho/flags, nunca o valor.
    Valor de cookie de sessao e credencial; controle simples nao precisa
    mostrar segredo para apagar, e mostrar convida a vazar em print."""
    expira = _campo_cookie(cookie, "get_expires", "expires", "expira")
    if isinstance(expira, str):
        expira = expira[:10] or "sessao"
    elif hasattr(expira, "format"):
        try:
            expira = expira.format("%Y-%m-%d")
        except Exception:
            expira = str(expira)
    elif expira:
        expira = str(expira)[:10]
    else:
        expira = "sessao"
    return {
        "nome": str(_campo_cookie(cookie, "get_name", "name", "nome") or ""),
        "dominio": dominio_cookie(_campo_cookie(cookie, "get_domain", "domain", "dominio")),
        "caminho": str(_campo_cookie(cookie, "get_path", "path", "caminho") or "/"),
        "expira": expira,
        "seguro": bool(_campo_cookie(cookie, "get_secure", "secure", "seguro")),
        "http_only": bool(_campo_cookie(cookie, "get_http_only", "http_only")),
    }


def agrupar_cookies(cookies):
    """{dominio: [resumos ordenados]} para a UI tipo Firefox."""
    grupos = {}
    for cookie in cookies or []:
        resumo = resumir_cookie(cookie)
        if resumo["dominio"] and resumo["nome"]:
            grupos.setdefault(resumo["dominio"], []).append(resumo)
    return {d: sorted(v, key=lambda c: (c["nome"].lower(), c["caminho"]))
            for d, v in sorted(grupos.items())}


def filtrar_cookies(grupos, busca=""):
    """Filtra por site ou nome do cookie, sem tocar em valor nenhum."""
    termo = (busca or "").strip().lower()
    if not termo:
        return grupos
    return {d: [c for c in v if termo in d or termo in c["nome"].lower()]
            for d, v in grupos.items()
            if termo in d or any(termo in c["nome"].lower() for c in v)}


def terceiros_ligados(politica):
    return politica == "ALWAYS"


def politica_terceiros(ligado):
    return "ALWAYS" if ligado else "NO_THIRD_PARTY"

def pastas_perfil(perfil=None):
    """Pastas do perfil persistente. Nada aqui e efemero nem apagado ao
    fechar: cookies, local storage, IndexedDB e service workers do
    Google/YouTube moram em 'dados' (o WebsiteDataManager cria as
    subpastas dele ali dentro) e sobrevivem entre aberturas. E isso, e
    nao senha guardada, que mantem o login depois do primeiro acesso
    manual."""
    perfil = pasta_perfil() if perfil is None else Path(perfil)
    return {"perfil": perfil,
            "dados": perfil / "data",
            "cache": perfil / "cache",
            "cookies": perfil / "cookies.sqlite"}


# Mesma preferencia do resto do JDev (jtheme.FONTES: JTerm/JBar/JRun), com
# outras mono boas no meio antes das genericas. E o browser dele: letra
# monoespaçada bonita por padrao, nao a fonte espremida que o site manda.
FONTES_MONO = ("JetBrainsMono Nerd Font Mono", "JetBrainsMono Nerd Font",
               "JetBrainsMono NFM", "JetBrains Mono",
               "Iosevka Nerd Font Mono", "Iosevka Term", "Iosevka",
               "CommitMono Nerd Font Mono", "Commit Mono",
               "Fira Code", "Cascadia Code", "Cascadia Mono", "Hack",
               "Source Code Pro", "IBM Plex Mono", "Ubuntu Mono",
               "DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono",
               "Noto Mono")
FONTE_TAMANHO_PADRAO = 17
_fonte_cache = {}


def _nome_fonte_seguro(nome):
    """Nome de familia vindo do ambiente, sem caractere que quebre CSS."""
    nome = "".join(c for c in (nome or "") if c.isalnum() or c in " -_").strip()
    return nome[:64] or None


def fonte_modo(env=None):
    """JBROWSER_FONTE: 'mono' (padrao), 'padrao' (fonte do site, sem folha
    nossa) ou o nome de uma familia para usar aquela. JFONT, a preferencia
    do JDev inteiro, vale quando JBROWSER_FONTE nao diz nada."""
    env = os.environ if env is None else env
    pedido = (env.get("JBROWSER_FONTE") or "").strip()
    if pedido.lower() in ("padrao", "padrão", "site", "nao", "não", "0"):
        return "padrao"
    if pedido.lower() == "mono":
        return "mono"  # explicito manda sobre o JFONT
    if pedido:
        return _nome_fonte_seguro(pedido) or "mono"
    return _nome_fonte_seguro(env.get("JFONT")) or "mono"


def tamanho_fonte(env=None):
    """JBROWSER_FONTE_TAMANHO em px, preso entre 12 e 24 para nao deformar
    layout nenhum por acidente. Padrao 17: um respiro acima dos 16 do site."""
    env = os.environ if env is None else env
    try:
        return max(12, min(24, int(env.get("JBROWSER_FONTE_TAMANHO"))))
    except (TypeError, ValueError):
        return FONTE_TAMANHO_PADRAO


def escolher_fonte_mono(instaladas, env=None):
    """Familia a usar, ou None no modo padrao. Familia pedida pelo nome e
    respeitada mesmo sem conferir instalacao (fontconfig resolve); no modo
    mono, a primeira da preferencia que existe; sem lista, 'monospace'."""
    modo = fonte_modo(env)
    if modo == "padrao":
        return None
    if modo != "mono":
        return modo
    achadas = {f.lower(): f for f in (instaladas or [])}
    for nome in FONTES_MONO:
        if nome.lower() in achadas:
            return achadas[nome.lower()]
    return "monospace"


def familias_instaladas():
    """Familias que o fontconfig conhece (fc-list, uma vez so, com cache).
    Falha qualquer devolve lista vazia: cai em 'monospace', nunca quebra."""
    if "familias" not in _fonte_cache:
        try:
            saida = subprocess.run(["fc-list", ":", "family"], capture_output=True,
                                   text=True, timeout=2).stdout
            _fonte_cache["familias"] = sorted(
                {f.strip() for linha in saida.splitlines()
                 for f in linha.split(",") if f.strip()})
        except Exception:
            _fonte_cache["familias"] = []
    return _fonte_cache["familias"]


def fonte_atual(env=None):
    return escolher_fonte_mono(familias_instaladas(), env)


def pilha_fonte(familia):
    """Pilha CSS: a escolhida, as outras mono boas como reserva, emoji no
    fim para glifo colorido nao virar quadradinho."""
    nomes = [familia] + [f for f in FONTES_MONO if f != familia]
    return ", ".join(f'"{n}"' for n in nomes) + ', monospace, "Noto Color Emoji"'


def css_fonte(env=None, familia=None):
    """Folha do usuario com a mono e o respiro (linha e entreletra) que
    faltava. Cuidados para nao deformar site: nada de font-size forcado no
    html (site com truque de 62.5% explodiria; tamanho vai pelo ajuste do
    WebKit), icone de fonte fora da regra (classe icon/fa/material, svg e
    aria-hidden mantem a fonte deles), codigo sem entreletra para nao
    desalinhar coluna. None no modo padrao: site manda na fonte dele."""
    familia = familia if familia is not None else fonte_atual(env)
    if not familia:
        return None
    pilha = pilha_fonte(familia)
    return (
        f"html, body {{ font-family: {pilha} !important; letter-spacing: 0.01em; }}"
        "body *:not(svg):not(svg *):not(i):not([aria-hidden=\"true\"])"
        ":not([class*=\"icon\" i]):not([class*=\"fa-\" i])"
        ":not([class*=\"material\" i]):not([class*=\"glyphicon\" i])"
        ":not([class*=\"octicon\" i]):not([class*=\"codicon\" i])"
        f" {{ font-family: {pilha} !important; }}"
        "p, li, blockquote, dd, dt, td, th"
        " { line-height: 1.6 !important; letter-spacing: 0.01em !important; }"
        "h1, h2, h3, h4, h5, h6 { line-height: 1.25 !important; letter-spacing: 0 !important; }"
        "pre, code, kbd, samp, textarea { letter-spacing: 0 !important; }")


# Chess.com leve: o sintoma e a aba do jogo congelar (outra aba segue
# utilizavel) bem quando o relogio aperta -- processo web daquela aba
# saturado de animacao/compositing (transicao de peca, sombra, blur,
# particula de fim de partida) disputando com o TPC. A folha abaixo vale
# SO para chess.com (allowlist) e corta o enfeite sem tocar em tabuleiro,
# relogio ou lance: nada de display:none em peca/casa/relogio, so
# animacao/transicao quase instantanea e pintura cara desligada.
# JBROWSER_CHESS=normal desliga a folha e volta ao site como ele e.
CHESS_PADROES = ["https://www.chess.com/*", "https://chess.com/*",
                 "http://www.chess.com/*", "http://chess.com/*"]


def eh_chess(url):
    """True so para chess.com e subdominio dele (nada de chess.com.evil)."""
    host = (urlsplit(url or "").hostname or "").lower()
    return host == "chess.com" or host.endswith(".chess.com")


def chess_leve(env=None):
    env = os.environ if env is None else env
    return env.get("JBROWSER_CHESS", "").strip().lower() not in (
        "normal", "completo", "site", "nao", "não", "off", "0")


def css_chess(env=None):
    """Folha leve do Chess.com, ou None com JBROWSER_CHESS=normal.
    Transicao de 0.01ms: a peca chega na casa na hora (bullet agradece)
    em vez de deslizar gastando quadro; animacao roda uma vez e para.
    Sombra/blur/filtro/will-change fora: sao o que forca camada de
    compositing nova a cada quadro no WebKitGTK. Confete/particula de
    fim de partida some. Relogio continua visivel e contando -- so sem
    pulsar. Nenhuma regra esconde tabuleiro, peca, casa ou relogio."""
    if not chess_leve(env):
        return None
    return (
        "*, *::before, *::after {"
        " animation-duration: 0.01ms !important;"
        " animation-iteration-count: 1 !important;"
        " transition-duration: 0.01ms !important;"
        " scroll-behavior: auto !important; }"
        "* { box-shadow: none !important; text-shadow: none !important;"
        " filter: none !important; backdrop-filter: none !important;"
        " -webkit-backdrop-filter: none !important;"
        " will-change: auto !important;"
        " background-attachment: scroll !important; }"
        "[class*='confetti' i], [class*='particle' i],"
        " [class*='firework' i], [class*='celebration' i]"
        " { display: none !important; }"
        "[class*='clock' i], [class*='timer' i]"
        " { animation: none !important; transition: none !important; }")


def carregar_gtk():
    preparar_ambiente()
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        try:
            gi.require_version("WebKit2", "4.1")
        except ValueError:
            gi.require_version("WebKit2", "4.0")
        from gi.repository import Gdk, Gtk, WebKit2
    except (ImportError, ValueError) as e:
        raise FaltaDependencia(f"Modo web indisponivel ({e}).\nInstale: {INSTALAR}") from None
    return Gtk, Gdk, WebKit2


def abrir(url, forcar=None):
    """Abre outro processo (usado pela janela do motor proprio). Retorna erro ou None."""
    try:
        carregar_gtk()
    except FaltaDependencia as e:
        return str(e)
    flag = ["--web"] if forcar == "web" else []
    subprocess.Popen([sys.executable, str(AQUI / "jbrowser.py"), *flag, url], start_new_session=True)
    return None


# extensoes que o xdg-open pode EXECUTAR ou instalar: o JBrowser nao abre
EXECUTAVEIS = {".desktop", ".sh", ".bash", ".zsh", ".fish", ".py", ".pyw", ".pl", ".rb",
               ".run", ".bin", ".appimage", ".jar", ".exe", ".msi", ".bat", ".cmd",
               ".com", ".scr", ".ps1", ".vbs", ".xbps", ".deb", ".rpm", ".flatpakref"}


def nome_seguro(nome):
    """Nome sugerido pelo site: sem pasta, sem caractere de controle ou
    inversor de texto (foto\u202egpj.exe), sem virar arquivo oculto e curto
    o bastante para o sistema de arquivos."""
    nome = Path(nome or "").name
    nome = "".join(c for c in nome if c.isprintable()).strip().lstrip(".").strip()
    base, ext = Path(nome).stem, Path(nome).suffix
    ext = ext.encode()[:32].decode(errors="ignore")
    base = base.encode()[:180].decode(errors="ignore")
    return (base + ext) or "download"


def pode_abrir(caminho):
    """False para o que rodaria codigo ao abrir: extensao de programa,
    bit de execucao, script com #! ou binario ELF."""
    caminho = Path(caminho)
    if caminho.suffix.lower() in EXECUTAVEIS:
        return False
    try:
        if caminho.stat().st_mode & 0o111:
            return False
        with caminho.open("rb") as arq:
            inicio = arq.read(4)
    except OSError:
        return False
    return not (inicio.startswith(b"#!") or inicio == b"\x7fELF")


def origem_sem_segredo(url):
    """Origem de download sem usuario:senha, query (links assinados levam
    token) nem fragmento. data:/blob: guardam so o esquema."""
    try:
        p = urlsplit(url or "")
        if p.scheme not in ("http", "https", "file"):
            return f"{p.scheme}:" if p.scheme else ""
        host = p.netloc.rsplit("@", 1)[-1]
        return f"{p.scheme}://{host}{p.path}"[:500]
    except ValueError:
        return ""


def destino_livre(pasta, nome, ocupados=()):
    """`ocupados`: caminhos de downloads em andamento que ainda podem nao
    existir no disco (dois arquivos de mesmo nome ao mesmo tempo)."""
    nome = nome_seguro(nome)
    destino, n = pasta / nome, 1
    while destino.exists() or str(destino) in ocupados:
        destino = pasta / f"{Path(nome).stem} ({n}){Path(nome).suffix}"
        n += 1
    return destino


# Downloads visiveis, tipo Firefox: antes o arquivo caia em ~/Downloads e
# so um print no terminal contava. Agora cada download vira item de uma
# lista recente (nome, tamanho, progresso, estado), guardada em JSON no
# perfil para continuar visivel ao reabrir. Limpar a lista nunca apaga
# arquivo nenhum: so o historico.
DOWNLOADS_LIMITE = 100
ESTADOS_DOWNLOAD = {"baixando": "Baixando", "concluido": "Concluido",
                    "falhou": "Falhou", "cancelado": "Cancelado",
                    "interrompido": "Interrompido"}


def pasta_downloads(env=None):
    """Onde os arquivos caem: ~/Downloads, ou JBROWSER_DOWNLOADS."""
    env = os.environ if env is None else env
    pedido = (env.get("JBROWSER_DOWNLOADS") or "").strip()
    return Path(pedido).expanduser() if pedido else Path.home() / "Downloads"


def arquivo_historico_downloads(base=None):
    base = Path.home() / ".local/share/jbrowser" if base is None else Path(base)
    return base / "downloads.json"


def formatar_tamanho(n):
    """Bytes para leitura humana: 0 B, 512 B, 1,5 KB, 10 MB..."""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    if n < 0:
        return "—"
    for unidade in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unidade == "TB":
            texto = f"{n:.0f}" if unidade == "B" or n >= 100 else f"{n:.1f}"
            return texto.replace(".", ",").removesuffix(",0") + f" {unidade}"
        n /= 1024


def _numero(valor, padrao=0):
    try:
        return float(valor)
    except (TypeError, ValueError):
        return padrao


def resumir_download(item):
    """Resumo para a UI: nome, tamanho, progresso e estado em texto."""
    item = item or {}
    estado = item.get("estado") if item.get("estado") in ESTADOS_DOWNLOAD else "interrompido"
    total = _numero(item.get("tamanho"), 0) or None
    baixado = _numero(item.get("baixado"), 0) or None
    progresso = item.get("progresso")
    progresso = min(1.0, max(0.0, _numero(progresso, -1)))
    if progresso < 0:
        progresso = (baixado / total) if baixado and total else None
    if estado == "concluido":
        progresso = 1.0
        tamanho = formatar_tamanho(total or baixado)
        texto = tamanho
    elif estado == "baixando" and total:
        pct = round((progresso or 0) * 100)
        tamanho = formatar_tamanho(total)
        texto = f"{pct}% · {formatar_tamanho(baixado or (progresso or 0) * total)} de {tamanho}"
    elif estado == "baixando":
        tamanho = "—"
        texto = f"{formatar_tamanho(baixado)} baixados" if baixado else "baixando..."
    else:
        tamanho = formatar_tamanho(total or baixado)
        texto = tamanho
    return {"nome": Path(item.get("caminho") or item.get("nome") or "download").name,
            "caminho": str(item.get("caminho") or ""),
            "tamanho": tamanho,
            "progresso": progresso,
            "progresso_pct": round(progresso * 100) if progresso is not None else 0,
            "progresso_texto": texto,
            "estado": estado,
            "estado_texto": ESTADOS_DOWNLOAD[estado]}


def _item_historico(item, carregando=False):
    """Item saneado para guardar/ler: so campos conhecidos, sem o objeto
    vivo do WebKit. Download que estava baixando ao fechar volta como
    interrompido, nao fingindo que continua."""
    if not isinstance(item, dict):
        return None
    caminho = str(item.get("caminho") or "")
    nome = Path(caminho or str(item.get("nome") or "")).name
    if not nome:
        return None
    estado = item.get("estado") if item.get("estado") in ESTADOS_DOWNLOAD else "interrompido"
    if carregando and estado == "baixando":
        estado = "interrompido"
    progresso = item.get("progresso")
    progresso = min(1.0, max(0.0, _numero(progresso, -1)))
    return {"nome": nome, "caminho": caminho,
            "origem": origem_sem_segredo(str(item.get("origem") or "")),
            "tamanho": int(_numero(item.get("tamanho"), 0)) or None,
            "baixado": int(_numero(item.get("baixado"), 0)) or None,
            "progresso": progresso if progresso >= 0 else None,
            "estado": estado,
            "inicio": _numero(item.get("inicio"), 0) or None,
            "fim": _numero(item.get("fim"), 0) or None,
            "erro": str(item.get("erro") or "")[:200]}


def adicionar_download(itens, item, limite=DOWNLOADS_LIMITE):
    """Recente primeiro, lista presa no limite (o resto cai do historico,
    nunca do disco)."""
    return [item] + list(itens or [])[:max(0, limite - 1)]


def carregar_historico_downloads(arquivo=None):
    arquivo = arquivo_historico_downloads() if arquivo is None else Path(arquivo)
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
    except Exception:
        return []
    itens = [_item_historico(i, carregando=True) for i in dados] \
        if isinstance(dados, list) else []
    return [i for i in itens if i][:DOWNLOADS_LIMITE]


def salvar_historico_downloads(itens, arquivo=None):
    arquivo = arquivo_historico_downloads() if arquivo is None else Path(arquivo)
    limpos = [i for i in (_item_historico(x) for x in (itens or [])) if i]
    try:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        temporario = arquivo.with_suffix(".tmp")
        temporario.touch(mode=0o600)
        temporario.chmod(0o600)  # historico de navegacao: so o dono le
        temporario.write_text(json.dumps(limpos[:DOWNLOADS_LIMITE],
                                         ensure_ascii=False), encoding="utf-8")
        temporario.replace(arquivo)
        return True
    except Exception:
        return False  # historico e conveniencia: falhar nele nao quebra download


def aplicar_tema(Gtk, Gdk):
    """Cores do JDev na barra. Qualquer falha deixa o tema padrao do GTK."""
    try:
        raiz = next(p for p in AQUI.parents if (p / "jcore/jtheme.py").is_file())
        sys.path.insert(0, str(raiz))
        from jcore.jtheme import T
        estilo = Gtk.CssProvider()
        # barra e abas na mesma mono da pagina (JBROWSER_FONTE=padrao desliga)
        familia = fonte_atual()
        # sem a fonte de emoji aqui: o GTK mede width_chars pelo digito mais
        # largo do conjunto, e o do emoji fazia a aba passar de 500 px
        pilha_gtk = pilha_fonte(familia).replace(', "Noto Color Emoji"', "") if familia else ""
        fonte_gtk = (f"window {{ font-family: {pilha_gtk}; }}"
                     "#barra entry { font-size: 14px; }"
                     "#abas button { font-size: 12px; }") if familia else ""
        apagado = T.get("secondary", T["fg"])
        fundo = T.get("bg_deep", T["bg"])
        hover = T.get("bg_hover", T["bg_alt"])
        estilo.load_from_data(
            # janela e pilha com fundo do tema: sem isto o GTK claro padrao
            # aparece (flash branco) antes de a pagina pintar e ao trocar de aba
            f"window, #pilha {{ background: {cor_fundo(T)}; }}"
            f"#abas scrolledwindow, #abas viewport {{ background: {fundo}; }}"
            f"#barra, #aviso {{ background: {T['bg']}; padding: 4px 6px; color: {T['fg']}; }}"
            f"#barra button, #barra entry, #aviso button {{ background: {T['bg_alt']}; color: {T['fg']};"
            " border: none; box-shadow: none; border-radius: 6px; }"
            f"#abas {{ background: {fundo}; padding: 4px 4px 0 4px; }}"
            f"#abas .aba {{ background: transparent; color: {apagado}; border-radius: 8px 8px 0 0;"
            " padding: 0 2px; }"
            f"#abas .aba:hover {{ background: {hover}; color: {T['fg']}; }}"
            f"#abas .aba.ativa {{ background: {T['bg']}; color: {T['fg']};"
            f" box-shadow: inset 0 2px 0 {T.get('focus', T['fg'])}; }}"
            "#abas button { background: transparent; color: inherit; border: none; box-shadow: none;"
            " padding: 2px 4px; min-height: 24px; min-width: 0; }"
            f"#abas .fechar:hover {{ background: {hover}; color: {T['fg']}; border-radius: 5px; }}"
            f"#nova-aba {{ background: transparent; color: {apagado}; border: none; box-shadow: none;"
            " padding: 2px 9px; min-height: 24px; border-radius: 7px; }"
            f"#nova-aba:hover {{ background: {hover}; color: {T['fg']}; }}"
            # dialogos (cookies, downloads) no mesmo tema, nao no GTK claro
            f"dialog {{ background: {T['bg']}; color: {T['fg']}; }}"
            f"dialog button, dialog entry {{ background: {T['bg_alt']}; color: {T['fg']};"
            " border: none; box-shadow: none; border-radius: 6px; }"
            f"dialog button:hover {{ background: {hover}; }}"
            f"dialog treeview {{ background: {T['bg_alt']}; color: {T['fg']}; }}"
            f"dialog treeview:selected {{ background: {T.get('focus', hover)};"
            f" color: {T['bg']}; }}"
            # cursor nativo some: quem desenha e a camada animada (desliza igual JRun/JTerm)
            "#barra entry { caret-color: transparent; }"
            f"{fonte_gtk}".encode())
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), estilo, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        return dict(T)
    except Exception:
        return {}


def arquivo_politica_cookies():
    return Path.home() / ".local/share/jbrowser/cookies_politica"


def politica_cookies_salva(env=None, arquivo=None):
    """JBROWSER_COOKIES manda; sem ela, vale a ultima escolha feita na
    janela de cookies (antes se perdia ao fechar)."""
    env = os.environ if env is None else env
    if not env.get("JBROWSER_COOKIES", "").strip():
        try:
            salvo = Path(arquivo or arquivo_politica_cookies()).read_text().strip()
            if salvo in ("ALWAYS", "NO_THIRD_PARTY"):
                return salvo
        except OSError:
            pass
    return politica_cookies(env)


def salvar_politica_cookies(politica, arquivo=None):
    arquivo = Path(arquivo or arquivo_politica_cookies())
    try:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        arquivo.write_text(politica)
        return True
    except OSError:
        return False


def usar_sandbox(env=None, procurar=shutil.which, rodar=subprocess.run):
    """Sandbox do processo web (bubblewrap). So liga se as ferramentas
    existem E o bwrap realmente roda neste kernel; senao toda aba morreria.
    JBROWSER_SANDBOX=0 desliga."""
    env = os.environ if env is None else env
    if env.get("JBROWSER_SANDBOX", "").strip().lower() in ("0", "off", "nao", "não"):
        return False
    if not (procurar("bwrap") and procurar("xdg-dbus-proxy")):
        return False
    try:
        return rodar(["bwrap", "--ro-bind", "/", "/", "--unshare-all", "true"],
                     capture_output=True, timeout=2).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def criar_contexto(WebKit2):
    pastas = pastas_perfil()
    for pasta in (pastas["perfil"], pastas["dados"], pastas["cache"]):
        pasta.mkdir(parents=True, exist_ok=True)
        pasta.chmod(0o700)  # sessao logada e dado sensivel: so o dono le
    # perfil persistente explicito (nunca o efemero): base_data_directory e
    # onde local storage/IndexedDB/service workers ficam entre aberturas.
    # is_ephemeral=False quando a versao aceita; sem ele, diretorio em disco
    # ja significa persistente.
    try:
        dados = WebKit2.WebsiteDataManager(
            base_data_directory=str(pastas["dados"]),
            base_cache_directory=str(pastas["cache"]),
            is_ephemeral=False)
    except Exception:
        dados = WebKit2.WebsiteDataManager(
            base_data_directory=str(pastas["dados"]),
            base_cache_directory=str(pastas["cache"]))
    contexto = WebKit2.WebContext.new_with_website_data_manager(dados)
    if usar_sandbox():  # precisa vir antes do primeiro processo web
        try:
            contexto.set_sandbox_enabled(True)
        except Exception:
            pass
    else:
        print("jbrowser: sandbox do processo web desligado "
              "(instale bubblewrap e xdg-dbus-proxy)", file=sys.stderr)
    # WEB_BROWSER: cache HTTP/memoria de navegador de verdade (o padrao
    # document-viewer descarta cache e repaga o custo de JS pesado a cada
    # abertura; era parte da lentidao inicial do Muse)
    for metodo, valor in (("set_cache_model", getattr(WebKit2.CacheModel, "WEB_BROWSER", None)),
                          ("set_spell_checking_enabled", ortografia())):
        try:
            if valor is not None:
                getattr(contexto, metodo)(valor)
        except Exception:
            pass  # API ausente em WebKit velho nao impede abrir
    cookies = contexto.get_cookie_manager()
    # cookie de sessao em SQLite no perfil: fechar e reabrir mantem o login
    # Google/YouTube sem guardar senha nenhuma. Nada limpa isto ao sair.
    cookies.set_persistent_storage(str(pastas["cookies"]),
                                   WebKit2.CookiePersistentStorage.SQLITE)
    cookies.set_accept_policy(getattr(WebKit2.CookieAcceptPolicy, politica_cookies_salva()))
    return contexto


# Ajustes de desempenho para pagina pesada (Muse, Chess.com). Cada um e
# aplicado com protecao: metodo ausente em WebKit velho e ignorado.
AJUSTES_OTIMIZADOS = (
    ("set_enable_page_cache", True),  # voltar/avancar sem recarregar JS pesado
    ("set_enable_smooth_scrolling", False),  # rolagem animada custa quadro e deixa rastro
    # popup de login (window.open) vira aba nossa via "create";
    # sem isto, SSO que abre janela fora do gesto morre calado
    ("set_javascript_can_open_windows_automatically", True),
    ("set_enable_dns_prefetching", True),  # resolve dominio antes do clique
    ("set_enable_accelerated_2d_canvas", True),  # canvas do Chess.com/avatar
    ("set_enable_webgl", True),
    ("set_enable_webaudio", True),
    ("set_enable_mediasource", True),
    ("set_enable_encrypted_media", True),
    ("set_enable_html5_local_storage", True),  # estado local Muse/Google
    ("set_enable_html5_database", True),  # IndexedDB/WebSQL da sessao
    ("set_enable_indexeddb", True),  # versoes que expoem o ajuste
    ("set_enable_offline_web_application_cache", True),
    ("set_enable_site_specific_quirks", True),
    ("set_enable_fullscreen", True),
    ("set_enable_webrtc", True),
    ("set_enable_media_stream", True),
    # avatar animado/video nao pode esperar gesto para tocar
    ("set_media_playback_requires_user_gesture", False),
    ("set_media_playback_allows_inline", True),
    ("set_enable_inline_media_playback", True),
    # legado e ruido fora: plugin/Java/auditoria/console so gastam processo
    ("set_enable_plugins", False),
    ("set_enable_java", False),
    ("set_enable_hyperlink_auditing", False),
    ("set_enable_write_console_messages_to_stdout", False),
    ("set_enable_developer_extras", False),
    ("set_draw_compositing_indicators", False),
    ("set_enable_spatial_navigation", False),
    ("set_enable_tabs_to_links", False),
    ("set_enable_caret_browsing", False),
    ("set_enable_back_forward_navigation_gestures", False),
    ("set_enable_mock_capture_devices", False),
    ("set_allow_file_access_from_file_urls", False),
    ("set_allow_universal_access_from_file_urls", False),
)


def criar_ajustes(WebKit2):
    ajustes = WebKit2.Settings()
    ajustes.set_user_agent(UA)
    ajustes.set_hardware_acceleration_policy(
        getattr(WebKit2.HardwareAccelerationPolicy, politica_hardware()))
    for metodo, valor in AJUSTES_OTIMIZADOS:
        try:
            getattr(ajustes, metodo)(valor)
        except Exception:
            pass  # ajuste ausente em WebKit velho nao impede abrir
    # Fonte: familia generica toda na mono escolhida (site que pede sans/
    # serif/mono recebe a nossa) e tamanho pelo ajuste, que respeita o
    # truque de 62.5% em vez de explodir layout. A folha do usuario, na
    # janela, cobre site que nomeia a fonte dele. Modo padrao: so o
    # tamanho pedido, se houver, sem tocar na familia do site.
    familia, tamanho = fonte_atual(), tamanho_fonte()
    fonte_ajustes = []
    if familia or "JBROWSER_FONTE_TAMANHO" in os.environ:
        fonte_ajustes = [("set_default_font_size", tamanho),
                         ("set_default_monospace_font_size", max(12, tamanho - 1)),
                         ("set_minimum_font_size", 11)]
    if familia:
        fonte_ajustes += [(f"set_{generica}_font_family", familia) for generica in
                          ("default", "sans_serif", "serif", "monospace",
                           "cursive", "fantasy")]
    for metodo, valor in fonte_ajustes:
        try:
            getattr(ajustes, metodo)(valor)
        except Exception:
            pass  # ajuste ausente em WebKit velho nao impede abrir
    return ajustes


class LimitePopups:
    """window.open com clique passa sempre (login). Sem clique, no maximo
    `maximo` por aba a cada `janela` segundos: segura bomba de popup."""

    def __init__(self, maximo=3, janela=10.0):
        self.maximo, self.janela, self.quando = maximo, janela, {}

    def permitir(self, aba, gesto, agora=None):
        if gesto:
            return True
        agora = time.monotonic() if agora is None else agora
        recentes = [t for t in self.quando.get(aba, []) if agora - t < self.janela]
        ok = len(recentes) < self.maximo
        self.quando[aba] = recentes + [agora] if ok else recentes
        return ok

    def esquecer(self, aba):
        self.quando.pop(aba, None)


class Janela:
    barra_de = None
    pergunta_aberta = False  # "salvar senha?" sobrevive a troca de aba

    def __init__(self, url):
        Gtk, Gdk, WebKit2 = carregar_gtk()
        self.Gtk, self.Gdk, self.WebKit2 = Gtk, Gdk, WebKit2
        if not Gtk.init_check()[0]:
            raise FaltaDependencia("Sem tela grafica (DISPLAY).")
        from gi.repository import GdkPixbuf, GLib, Pango
        self.GLib, self.Pango, self.GdkPixbuf = GLib, Pango, GdkPixbuf
        try:  # o Pango ja tem a lista de fontes: nao abrir o fc-list na partida
            from gi.repository import PangoCairo
            nomes = [f.get_name() for f in PangoCairo.FontMap.get_default().list_families()]
            if nomes:
                _fonte_cache["familias"] = sorted(nomes)
        except Exception:
            pass  # sem isto, familias_instaladas() usa fc-list
        self.tema = aplicar_tema(Gtk, Gdk)
        self.contexto = criar_contexto(WebKit2)
        self.ajustes = criar_ajustes(WebKit2)
        self.abas, self.cofre = Abas(), senhas.Cofre()
        self._estado_timer = self._resize_timer = None
        self._sujas, self._tamanho = set(), None  # abas a atualizar; tamanho p/ ignorar mover
        self._favicons, self.travadas, self._aviso_trava = {}, set(), False
        self._sem_resposta = {}  # view -> quando parou de responder (watchdog)
        self.partes = {}  # view -> (caixa da aba, botao do titulo)
        self.popups, self._cofre_ocupado = LimitePopups(), set()
        self._cookies = []  # objetos Soup.Cookie vivos p/ apagar; valor nunca vai p/ UI
        self._cookies_dialogo = None
        self._downloads = carregar_historico_downloads()  # recentes, tipo Firefox
        self._downloads_dialogo = None
        self._downloads_redesenhar = None
        self._downloads_timer = None

        self.scripts = WebKit2.UserContentManager()
        self.scripts.connect("script-message-received::jbsenha", self.senha_enviada)
        self.scripts.register_script_message_handler_in_world("jbsenha", MUNDO)
        self.scripts.add_script(WebKit2.UserScript.new_for_world(
            senhas.CAPTURA, WebKit2.UserContentInjectedFrames.TOP_FRAME,
            WebKit2.UserScriptInjectionTime.START, MUNDO, None, None))
        # so a pagina inicial nasce com fundo do tema (html) antes do CSS/JS
        # dela pintar; nenhuma outra pagina e tocada, clara ou escura
        try:
            self.scripts.add_style_sheet(WebKit2.UserStyleSheet.new(
                f"html {{ background-color: {cor_fundo(self.tema)} !important; }}",
                WebKit2.UserContentInjectedFrames.TOP_FRAME,
                WebKit2.UserStyleLevel.USER,
                ["https://cortisolnewtab.netlify.app/*"], None))
        except Exception:
            pass  # sem a folha, o fundo da WebView ainda segura o flash
        # mono bonita com respiro em toda pagina (css_fonte); nivel USER com
        # !important vence a fonte nomeada pelo site, icone fica de fora.
        # JBROWSER_FONTE=padrao nao adiciona folha nenhuma.
        folha_fonte = css_fonte()
        if folha_fonte:
            try:
                self.scripts.add_style_sheet(WebKit2.UserStyleSheet.new(
                    folha_fonte,
                    WebKit2.UserContentInjectedFrames.ALL_FRAMES,
                    WebKit2.UserStyleLevel.USER, None, None))
            except Exception:
                pass  # sem a folha, os ajustes de familia ainda valem

        # Chess.com leve: folha so dele (allowlist), animacao/sombra/blur
        # fora sem tocar tabuleiro/relogio. JBROWSER_CHESS=normal desliga.
        folha_chess = css_chess()
        if folha_chess:
            try:
                self.scripts.add_style_sheet(WebKit2.UserStyleSheet.new(
                    folha_chess,
                    WebKit2.UserContentInjectedFrames.ALL_FRAMES,
                    WebKit2.UserStyleLevel.USER, CHESS_PADROES, None))
            except Exception:
                pass  # sem a folha, o site abre como sempre abriu

        self.win = Gtk.Window(title="JBrowser")
        self.win.set_default_size(1200, 750)
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        topo = Gtk.Box(spacing=4, name="barra")
        self.voltar = self.botao("<", lambda *_: self.view.go_back())
        self.avancar = self.botao(">", lambda *_: self.view.go_forward())
        self.recarregar = self.botao("R", lambda *_: self.view.stop_loading()
                                     if self.view.is_loading() else self.view.reload())
        self.botao_cookies = self.botao("Cookies", lambda *_: self.abrir_cookies())
        self.botao_cookies.set_tooltip_text("Cookies por site (Ctrl+Shift+K)")
        self.botao_downloads = self.botao("Downloads", lambda *_: self.abrir_downloads())
        self.botao_downloads.set_tooltip_text("Downloads recentes (Ctrl+J)")
        self.barra = Gtk.Entry()
        self.barra.connect("activate", lambda e: self.ir(e.get_text()))
        # camada so de desenho sobre a barra: letra caindo + cursor deslizando.
        # O Entry continua dono de teclado, selecao, Enter e Esc.
        self._anim = {"letra": None, "de": None, "para": None, "inicio": 0.0,
                      "timer": None, "texto": "", "pos": 0}
        self.camada = Gtk.DrawingArea()
        self.camada.set_can_focus(False)
        self.camada.connect("draw", self.desenhar_barra)
        embrulho = Gtk.Overlay()
        embrulho.add(self.barra)
        embrulho.add_overlay(self.camada)
        try:
            embrulho.set_overlay_pass_through(self.camada, True)
        except Exception:
            self.camada.set_sensitive(False)  # clique atravessa para o Entry
        self.barra.connect("changed", self.barra_mudou)
        self.barra.connect("button-press-event", self.barra_clicada)
        self.barra.connect("notify::cursor-position", self.cursor_moveu)
        self.barra.connect("focus-in-event", self.barra_foco)
        self.barra.connect("focus-out-event", self.barra_sem_foco)
        for w in (self.voltar, self.avancar, self.recarregar, self.botao_cookies):
            topo.pack_start(w, False, False, 0)
        topo.pack_start(embrulho, True, True, 0)
        topo.pack_start(self.botao_downloads, False, False, 0)  # a direita, tipo Firefox
        self.aviso = Gtk.Box(spacing=6, name="aviso")
        self.pilha = Gtk.Stack(name="pilha")
        # sem transicao: crossfade/slide entre abas passa por quadro vazio
        self.pilha.set_transition_type(Gtk.StackTransitionType.NONE)
        self.faixa = Gtk.Box(spacing=2, name="abas")
        rolagem = Gtk.ScrolledWindow()
        rolagem.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        rolagem.set_propagate_natural_height(True)
        rolagem.add(self.faixa)
        faixa_topo = Gtk.Box(name="abas")
        faixa_topo.pack_start(rolagem, True, True, 0)
        nova = self.botao("+", lambda *_: self.nova_aba())
        nova.set_name("nova-aba")
        nova.set_tooltip_text("Nova aba (Ctrl+T)")
        faixa_topo.pack_start(nova, False, False, 0)
        caixa.pack_start(faixa_topo, False, False, 0)  # abas em cima, tipo Firefox
        caixa.pack_start(topo, False, False, 0)
        caixa.pack_start(self.aviso, False, False, 0)
        caixa.pack_start(self.pilha, True, True, 0)
        self.win.add(caixa)
        self.win.connect("destroy", Gtk.main_quit)
        self.win.connect("configure-event", self.redimensionou)
        self.win.connect("key-press-event", self.tecla)
        self.contexto.connect("download-started", self.download)
        self.win.show_all()
        # a camada do cursor tem janela propria: so depois de criada da para
        # deixar o clique atravessar (antes disso o GTK ignora o pedido)
        janela_camada = self.camada.get_window()
        if janela_camada is not None:
            janela_camada.set_pass_through(True)
        self.aviso.hide()
        self._atualizar_botao_downloads()
        self._iniciar_extras()
        self.nova_aba(url)

    # ── :config, bloqueador e suspensao ──
    def _iniciar_extras(self):
        self.cfg, self.token = extras.carregar(), secrets.token_urlsafe(16)
        self.suspensas, self.ligadas, self._vista = set(), set(), {}
        self.contexto.register_uri_scheme("jbrowser", self.servir_config)
        # "local": pagina da web nao consegue abrir nem incluir jbrowser://
        self.contexto.get_security_manager().register_uri_scheme_as_local("jbrowser")
        self.aplicar_bloqueador()
        self.aplicar_cores()
        self.GLib.timeout_add_seconds(60, self.suspender_paradas)

    def servir_config(self, pedido):
        acao = extras.aplicar_acao(pedido.get_uri(), self.cfg, self.token)
        if acao == "mudou":
            extras.salvar(self.cfg)
            self.aplicar_bloqueador()
            self.aplicar_cores()
        elif acao == "limpar":
            self.limpar_historico()
        dados = extras.pagina(self.cfg, self.token, self.tema, acao).encode()
        from gi.repository import Gio
        fluxo = Gio.MemoryInputStream.new_from_bytes(self.GLib.Bytes.new(dados))
        pedido.finish(fluxo, len(dados), "text/html")

    def aplicar_bloqueador(self):
        self.scripts.remove_all_filters()
        if not self.cfg["bloqueador"]:
            return

        def pronto(loja, resultado):
            try:
                filtro = loja.save_finish(resultado)
            except Exception:
                self.avisar("O bloqueador nao carregou (confira bloqueio.txt).")
                return
            if self.cfg["bloqueador"]:  # pode ter sido desligado no meio
                self.scripts.add_filter(filtro)

        try:
            loja = self.WebKit2.UserContentFilterStore.new(str(extras.BASE / "filtros"))
            loja.save("anuncios", self.GLib.Bytes.new(extras.regras().encode()), None, pronto)
        except Exception:
            self.avisar("Este WebKit nao tem bloqueador de conteudo.")

    def aplicar_cores(self):
        """prefers-color-scheme dos sites (o WebKit segue esta opcao do GTK)."""
        claro = bool(self.tema.get("light"))
        escuro = self.cfg["escuro_sites"] or (self.cfg["tema_pc"] and not claro)
        self.Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", escuro)

    def limpar_historico(self):
        """Cache e lista de downloads; cookies e logins ficam."""
        tipos = self.WebKit2.WebsiteDataTypes
        self.contexto.get_website_data_manager().clear(
            tipos.MEMORY_CACHE | tipos.DISK_CACHE, 0, None, None)
        self._downloads = [i for i in self._downloads if i.get("estado") == "baixando"]
        self._salvar_downloads()

    def suspender_paradas(self):
        agora = time.monotonic()
        for v in list(self.partes):
            if v is self.view:
                self._vista[v] = agora
            elif v not in self.suspensas and extras.pode_suspender(
                    agora - self._vista.get(v, agora), self.cfg["suspender_min"], v.get_uri(), False,
                    v.is_loading() or v.is_playing_audio(), v in self.ligadas):
                self.suspender(v)
        return True

    def suspender(self, v):
        item, titulo, _icone = self.partes[v]
        texto = titulo.get_child()
        self.suspensas.add(v)
        texto.set_text("z " + texto.get_text())
        v.terminate_web_process()  # libera a memoria; recarrega ao voltar

    @property
    def view(self):
        return self.abas.ativa

    def pintar_fundo(self, v):
        """Fundo da WebView = bg do tema, antes de mostrar/carregar: o padrao
        do WebKit e branco, e era esse o flash ao abrir, trocar e navegar.
        Opaco de proposito (transparente vazaria com o TPC). A pagina pinta
        por cima quando chega; pagina clara continua clara."""
        try:
            rgba = self.Gdk.RGBA()
            if rgba.parse(cor_fundo(self.tema)):
                v.set_background_color(rgba)
        except Exception:
            pass  # WebKit velho sem a API: janela/pilha ja tem fundo do tema

    def nova_aba(self, url=None, relacionada=None):
        W = self.WebKit2
        if relacionada:  # window.open precisa do mesmo processo da aba que abriu
            v = W.WebView.new_with_related_view(relacionada)
        else:
            v = W.WebView(web_context=self.contexto, user_content_manager=self.scripts)
        v.set_settings(self.ajustes)
        self.pintar_fundo(v)

        item = self.Gtk.Box(spacing=1)
        item.get_style_context().add_class("aba")
        item.set_size_request(190, -1)
        icone = self.Gtk.Image()
        icone.set_size_request(16, 16)
        titulo = self.botao("nova aba", lambda *_: self.ativar(v))
        rotulo = titulo.get_child()
        rotulo.set_ellipsize(self.Pango.EllipsizeMode.END)
        rotulo.set_width_chars(4)
        rotulo.set_max_width_chars(18)
        rotulo.set_xalign(0)
        fechar = self.botao("×", lambda *_: self.fechar_aba(v))
        fechar.get_style_context().add_class("fechar")
        fechar.set_tooltip_text("Fechar aba (Ctrl+W)")
        for b in (titulo, fechar):
            b.connect("button-press-event", lambda _b, e: e.button == 2 and (self.fechar_aba(v) or True))
        item.pack_start(icone, False, False, 0)
        item.pack_start(titulo, True, True, 0)
        item.pack_start(fechar, False, False, 0)
        item.show_all()
        self.partes[v] = (item, titulo, icone)
        self._vista[v] = time.monotonic()
        if relacionada:  # mesmo processo: suspender uma mataria a outra
            self.ligadas.update((v, relacionada))

        v.connect("notify::title", self.estado)
        v.connect("notify::uri", self.estado)
        v.connect("notify::is-loading", self.estado)
        v.connect("notify::estimated-load-progress", self.estado)
        v.connect("notify::favicon", self.estado)
        v.connect("load-changed", self.carregou)
        # popup/redirect de login (window.open do Google e afins) vira aba
        # relacionada nossa, mesmo contexto/perfil: a sessao fecha aqui
        v.connect("create", self.criar_popup)
        v.connect("close", self.fechar_aba)
        v.connect("permission-request", lambda _v, pedido: pedido.deny() or True)
        v.connect("decide-policy", self.politica)
        v.connect("web-process-terminated", self.travou)
        v.connect("load-failed", self.falhou)
        # clique na pagina devolve o foco a ela (peca de xadrez nao pode
        # depender de a barra ter soltado o teclado antes)
        v.connect("button-press-event", lambda view, _e: view.grab_focus() or False)
        try:
            v.connect("notify::is-web-process-responsive", self.responsivo)
        except Exception:
            pass  # WebKit < 2.34: sobra o web-process-terminated

        v.show()
        self.pilha.add(v)
        self.faixa.pack_start(item, False, False, 0)
        self.abas.abrir(v)
        self.faixa.reorder_child(item, self.abas.atual)
        self.ativar(v)
        destino = destino_inicial(url, relacionada)
        if destino:
            v.load_uri(destino)
        if not url and not relacionada:
            # nova aba tipo Firefox: pagina inicial carregando e barra focada/selecionada,
            # pronta para digitar por cima. barra_de evita o estado() apagar a digitacao.
            self.barra_de = v
            self.barra.set_text(INICIAL)
            self.barra.grab_focus()
            self.barra.select_region(0, -1)
        return v

    def criar_popup(self, pai, acao):
        try:
            gesto = acao.is_user_gesture()
        except Exception:
            gesto = True  # sem a API, nao arrisca quebrar login
        if not self.popups.permitir(pai, gesto):
            self.avisar("Popups demais sem clique: bloqueei os proximos desta aba.")
            return None
        return self.nova_aba(relacionada=pai)

    # ── efeito de escrita da barra (mesmo do JRun/JTerm) ──
    def _x_cursor(self, pos):
        """x em pixels de uma posicao de caractere na barra, ou None sem layout."""
        try:
            texto = self.barra.get_text()
            pos = max(0, min(pos, len(texto)))
            layout = self.barra.get_layout()
            ox, _oy = self.barra.get_layout_offsets()
            ret, _fraco = layout.index_to_pos(len(texto[:pos].encode()))
            return ox + ret.x / self.Pango.SCALE
        except Exception:
            return None

    def _redesenhar_barra(self):
        """Redesenha so a regiao da letra/cursor, nao a barra inteira: em
        pagina pesada cada quadro da UI disputa com o processo web."""
        try:
            xs = [x for x in (self._anim["de"], self._anim["para"]) if x is not None]
            altura = self.camada.get_allocated_height()
            if xs and altura > 0:
                x0 = max(0, int(min(xs)) - 4)
                self.camada.queue_draw_area(x0, 0, int(max(xs)) - x0 + 36, altura)
                return
        except Exception:
            pass
        self.camada.queue_draw()

    def _animar_barra(self):
        if self._anim["timer"] is None:
            self._anim["timer"] = self.GLib.timeout_add(16, self._quadro_barra)
        self._redesenhar_barra()

    def _quadro_barra(self):
        agora = time.monotonic()
        letra, inicio = self._anim["letra"], self._anim["inicio"]
        mexendo = bool(letra and agora - letra[2] < 0.11) or agora - inicio < 0.09
        self._redesenhar_barra()
        if not mexendo:
            self._anim["timer"] = None
        return mexendo

    def barra_foco(self, *_):
        self._anim.update(texto=self.barra.get_text(), pos=self.barra.get_position(),
                          letra=None)
        x = self._x_cursor(self._anim["pos"])
        self._anim.update(de=x, para=x)
        self.camada.queue_draw()
        return False

    def barra_clicada(self, barra, evento):
        """Primeiro clique seleciona o endereco todo (digitar substitui);
        com a barra ja focada, o clique posiciona o cursor como sempre."""
        if evento.button != 1 or barra.has_focus():
            return False
        barra.grab_focus()
        barra.select_region(0, -1)
        return True

    def barra_sem_foco(self, *_):
        self._anim["letra"] = None
        self.camada.queue_draw()
        return False

    def barra_mudou(self, *_):
        novo, pos = self.barra.get_text(), self.barra.get_position()
        velho = self._anim["texto"]
        # so letra digitada (uma, no cursor) cai; colar, apagar e set_text nao animam
        if (self.barra.has_focus() and len(novo) == len(velho) + 1 and pos >= 1
                and novo[:pos - 1] == velho[:pos - 1] and novo[pos:] == velho[pos - 1:]):
            self._anim["letra"] = (novo[pos - 1], pos - 1, time.monotonic())
            self._animar_barra()
        else:
            self._anim["letra"] = None
        self._anim.update(texto=novo, pos=pos)

    def cursor_moveu(self, *_):
        if not self.barra.has_focus():
            return
        para = self._x_cursor(self.barra.get_position())
        if para is None:
            return
        de = self._anim["para"] if self._anim["para"] is not None else para
        if abs(para - de) > 240:  # salto grande (Ctrl+L, clique longe): sem deslize
            de = para
        self._anim.update(de=de, para=para, inicio=time.monotonic())
        self._animar_barra()

    def desenhar_barra(self, _camada, cr):
        if not self.barra.has_focus():
            return False
        try:
            from gi.repository import PangoCairo
            altura = self.barra.get_allocated_height()
            fg = self.tema.get("fg", "#ffffff")
            foco = self.tema.get("focus", fg)
            fundo = self.tema.get("bg_alt", self.tema.get("bg", "#000000"))
            agora = time.monotonic()
            letra = self._anim["letra"]
            if letra and agora - letra[2] < 0.11:
                ch, pos, t0 = letra
                x0, x1 = self._x_cursor(pos), self._x_cursor(pos + 1)
                if x0 is not None and x1 is not None and x1 > x0:
                    t = _suave((agora - t0) / 0.11)
                    cr.set_source_rgb(*_misturar(fundo, fundo, 0))
                    cr.rectangle(x0, 1, x1 - x0, max(1, altura - 2))
                    cr.fill()  # cobre a letra assentada; a que cai desenha por cima
                    layout = self.camada.create_pango_layout(ch)
                    layout.set_font_description(
                        self.barra.get_style_context().get_font(self.Gtk.StateFlags.NORMAL))
                    _ox, oy = self.barra.get_layout_offsets()
                    base = oy + self.barra.get_layout().get_baseline() / self.Pango.SCALE
                    cr.set_source_rgb(*_misturar(foco, fg, t))
                    cr.move_to(x0, base - 8 * (1 - t))
                    PangoCairo.show_layout(cr, layout)
            limites = self.barra.get_selection_bounds() or ()
            # PyGObject devolve (tem, inicio, fim) ou (inicio, fim), conforme a versao
            selecionado = limites[0] if len(limites) == 3 else (
                len(limites) == 2 and limites[0] != limites[1])
            if selecionado:
                return False  # selecao visivel: sem cursor por cima
            para = self._anim["para"]
            if para is None:
                para = self._x_cursor(self.barra.get_position())
            if para is not None:
                de = self._anim["de"] if self._anim["de"] is not None else para
                t = _suave((agora - self._anim["inicio"]) / 0.09)
                x = de + (para - de) * t
                cr.set_source_rgb(*_misturar(foco, foco, 0))
                cr.rectangle(x, 5, 2, max(1, altura - 10))
                cr.fill()
        except Exception:
            pass  # enfeite nunca quebra a barra
        return False


    # ── controle simples de cookies (tipo Firefox) ──
    def _gerente_cookies(self):
        return self.contexto.get_cookie_manager()

    def _politica_cookies_atual(self):
        try:
            politica = self._gerente_cookies().get_accept_policy()
            return getattr(politica, "value_nick", str(politica)).upper().replace("-", "_")
        except Exception:
            return politica_cookies()

    def abrir_cookies(self):
        """Janela simples: buscar, ver por site, apagar um/site/todos e
        ligar/desligar terceiros. Valor do cookie nunca aparece."""
        if self._cookies_dialogo is not None:
            self._cookies_dialogo.present()
            return
        Gtk = self.Gtk
        dialogo = Gtk.Dialog(title="Cookies", transient_for=self.win, modal=False)
        dialogo.set_default_size(760, 480)
        self._cookies_dialogo = dialogo
        dialogo.connect("destroy", lambda *_: setattr(self, "_cookies_dialogo", None))
        caixa = dialogo.get_content_area()
        caixa.set_spacing(6)
        caixa.set_border_width(8)

        topo = Gtk.Box(spacing=6)
        busca = Gtk.Entry(placeholder_text="Buscar site ou nome do cookie")
        topo.pack_start(busca, True, True, 0)
        terceiros = Gtk.CheckButton(label="Cookies de terceiros")
        terceiros.set_active(terceiros_ligados(self._politica_cookies_atual()))
        terceiros.set_tooltip_text("Ligado mantem login Google/YouTube/Muse; desligado bloqueia terceiros")
        topo.pack_start(terceiros, False, False, 0)
        caixa.pack_start(topo, False, False, 0)

        # colunas: site, nome, caminho, expira, flags, indice do objeto vivo
        modelo = Gtk.ListStore(str, str, str, str, str, int)
        arvore = Gtk.TreeView(model=modelo)
        for i, titulo in enumerate(("Site", "Nome", "Caminho", "Expira", "Flags")):
            coluna = Gtk.TreeViewColumn(titulo, Gtk.CellRendererText(), text=i)
            coluna.set_resizable(True)
            arvore.append_column(coluna)
        rolagem = Gtk.ScrolledWindow()
        rolagem.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        rolagem.add(arvore)
        caixa.pack_start(rolagem, True, True, 0)
        status = Gtk.Label(label="Carregando cookies...", xalign=0)
        caixa.pack_start(status, False, False, 0)

        def selecionado():
            _modelo, it = arvore.get_selection().get_selected()
            if it is None:
                return None
            indice = modelo[it][5]
            return self._cookies[indice] if 0 <= indice < len(self._cookies) else None

        def redesenhar():
            grupos = filtrar_cookies(agrupar_cookies(self._cookies), busca.get_text())
            indices = {}
            for i, cookie in enumerate(self._cookies):
                r = resumir_cookie(cookie)
                indices.setdefault((r["dominio"], r["nome"], r["caminho"]), []).append(i)
            modelo.clear()
            total = 0
            for dominio, itens in grupos.items():
                for item in itens:
                    fila = indices.get((item["dominio"], item["nome"], item["caminho"]), [])
                    indice = fila.pop(0) if fila else -1
                    flags = " ".join(x for x, ok in (("Secure", item["seguro"]),
                                                     ("HttpOnly", item["http_only"])) if ok)
                    modelo.append([item["dominio"], item["nome"], item["caminho"],
                                   item["expira"], flags, indice])
                    total += 1
            status.set_text(f"{total} cookie(s) em {len(grupos)} site(s). Valor nunca e mostrado.")

        def confirmar(texto):
            pergunta = Gtk.MessageDialog(transient_for=dialogo, modal=True,
                                         message_type=Gtk.MessageType.QUESTION,
                                         buttons=Gtk.ButtonsType.OK_CANCEL, text=texto)
            resposta = pergunta.run()
            pergunta.destroy()
            return resposta == Gtk.ResponseType.OK

        def apagar_um(_b):
            cookie = selecionado()
            if cookie is None:
                return
            resumo = resumir_cookie(cookie)
            if not confirmar(f"Apagar cookie {resumo['nome']} de {resumo['dominio']}?"):
                return
            try:
                self._gerente_cookies().delete_cookie(
                    cookie, None, lambda *_: self._carregar_cookies(redesenhar))
            except Exception:
                self._carregar_cookies(redesenhar)

        def apagar_site(_b):
            cookie = selecionado()
            if cookie is None:
                return
            dominio = resumir_cookie(cookie)["dominio"]
            if not confirmar(f"Apagar todos os cookies de {dominio}? Login desse site cai."):
                return
            try:
                self._gerente_cookies().delete_cookies_for_domain(
                    dominio, None, lambda *_: self._carregar_cookies(redesenhar))
            except Exception:
                self._carregar_cookies(redesenhar)

        def limpar_todos(_b):
            if not confirmar("Limpar todos os cookies? Voce sai de Google, YouTube, Muse e afins."):
                return
            try:
                dados = self.contexto.get_website_data_manager()
                dados.clear(self.WebKit2.WebsiteDataTypes.COOKIES, 0, None,
                            lambda *_: self._carregar_cookies(redesenhar))
            except Exception:
                # reserva: apaga dominio a dominio do que esta listado
                for dominio in agrupar_cookies(self._cookies):
                    try:
                        self._gerente_cookies().delete_cookies_for_domain(dominio, None, None)
                    except Exception:
                        pass
                self.GLib.timeout_add(300, lambda: self._carregar_cookies(redesenhar) or False)

        def mudou_terceiros(botao):
            politica = politica_terceiros(botao.get_active())
            try:
                self._gerente_cookies().set_accept_policy(
                    getattr(self.WebKit2.CookieAcceptPolicy, politica))
                salvar_politica_cookies(politica)
                status.set_text("Terceiros ligados: login entre dominios mantem sessao."
                                if botao.get_active() else
                                "Terceiros desligados: alguns logins podem cair.")
            except Exception:
                status.set_text("Nao consegui mudar a politica de cookies.")

        terceiros.connect("toggled", mudou_terceiros)
        busca.connect("changed", lambda *_: redesenhar())
        rodape = Gtk.Box(spacing=6)
        for rotulo, acao in (("Apagar selecionado", apagar_um),
                             ("Apagar do site", apagar_site),
                             ("Limpar todos", limpar_todos),
                             ("Atualizar", lambda *_: self._carregar_cookies(redesenhar)),
                             ("Fechar", lambda *_: dialogo.destroy())):
            botao = Gtk.Button(label=rotulo)
            botao.connect("clicked", acao)
            rodape.pack_start(botao, False, False, 0)
        caixa.pack_start(rodape, False, False, 0)
        dialogo.show_all()
        self._carregar_cookies(redesenhar)

    def _carregar_cookies(self, pronto):
        """Lista cookies por dominio via WebsiteDataManager + get_cookies.
        So objetos vivos ficam em memoria; a UI recebe resumo sem valor."""
        gerente = self._gerente_cookies()
        achados, pendentes = [], [0]

        def terminou():
            if pendentes[0] <= 0:
                self._cookies = achados
                pronto()

        def buscar_dominio(dominio):
            pendentes[0] += 1
            def respondeu(_gerente, resultado):
                try:
                    achados.extend(gerente.get_cookies_finish(resultado) or [])
                except Exception:
                    pass
                pendentes[0] -= 1
                terminou()
            try:
                gerente.get_cookies(f"https://{dominio}/", None, respondeu)
            except Exception:
                pendentes[0] -= 1
                terminou()

        def dominios_prontos(dados, resultado):
            dominios = []
            try:
                for item in dados.fetch_finish(resultado) or []:
                    nome = dominio_cookie(item.get_name())
                    if nome:
                        dominios.append(nome)
            except Exception:
                pass
            if not dominios and self.view is not None:
                atual = dominio_cookie(urlsplit(self.view.get_uri() or "").hostname)
                if atual:
                    dominios = [atual]
            if not dominios:
                self._cookies = []
                pronto()
                return
            for dominio in sorted(set(dominios)):
                buscar_dominio(dominio)

        try:
            dados = self.contexto.get_website_data_manager()
            dados.fetch(self.WebKit2.WebsiteDataTypes.COOKIES, None, dominios_prontos)
        except Exception:
            atual = dominio_cookie(urlsplit(self.view.get_uri() or "").hostname) if self.view else ""
            if atual:
                buscar_dominio(atual)
            else:
                self._cookies = []
                pronto()

    # ── downloads visiveis (tipo Firefox) ──
    def _atualizar_botao_downloads(self):
        ativos = sum(1 for i in self._downloads if i.get("estado") == "baixando")
        rotulo = f"Downloads ({ativos})" if ativos else "Downloads"
        if self.botao_downloads.get_label() != rotulo:
            self.botao_downloads.set_label(rotulo)

    def _salvar_downloads(self):
        salvar_historico_downloads(self._downloads)
        self._atualizar_botao_downloads()

    def _agendar_downloads(self):
        """Progresso chega em rajada: redesenha a lista no maximo a cada
        250 ms, e so se a janela estiver aberta."""
        self._atualizar_botao_downloads()
        if self._downloads_dialogo is None or self._downloads_timer is not None:
            return
        def redesenhar():
            self._downloads_timer = None
            if self._downloads_redesenhar is not None:
                self._downloads_redesenhar()
            return False
        self._downloads_timer = self.GLib.timeout_add(250, redesenhar)

    @staticmethod
    def _abrir_caminho(caminho):
        try:
            subprocess.Popen(["xdg-open", str(caminho)], start_new_session=True)
            return True
        except Exception:
            return False

    def abrir_downloads(self):
        """Lista recente: nome, tamanho, progresso e estado; abrir arquivo
        ou pasta, cancelar o que baixa, limpar so o historico."""
        if self._downloads_dialogo is not None:
            self._downloads_dialogo.present()
            return
        Gtk = self.Gtk
        dialogo = Gtk.Dialog(title="Downloads", transient_for=self.win, modal=False)
        dialogo.set_name("downloads")
        dialogo.set_default_size(760, 440)
        self._downloads_dialogo = dialogo

        def fechou(*_):
            self._downloads_dialogo = None
            self._downloads_redesenhar = None
        dialogo.connect("destroy", fechou)
        caixa = dialogo.get_content_area()
        caixa.set_spacing(6)
        caixa.set_border_width(8)

        # colunas: nome, tamanho, progresso %, progresso texto, estado, indice
        modelo = Gtk.ListStore(str, str, int, str, str, int)
        arvore = Gtk.TreeView(model=modelo)
        arvore.append_column(Gtk.TreeViewColumn(
            "Nome", Gtk.CellRendererText(), text=0))
        arvore.append_column(Gtk.TreeViewColumn(
            "Tamanho", Gtk.CellRendererText(), text=1))
        arvore.append_column(Gtk.TreeViewColumn(
            "Progresso", Gtk.CellRendererProgress(), value=2, text=3))
        arvore.append_column(Gtk.TreeViewColumn(
            "Estado", Gtk.CellRendererText(), text=4))
        for coluna in arvore.get_columns():
            coluna.set_resizable(True)
        rolagem = Gtk.ScrolledWindow()
        rolagem.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        rolagem.add(arvore)
        caixa.pack_start(rolagem, True, True, 0)
        status = Gtk.Label(label="", xalign=0)
        caixa.pack_start(status, False, False, 0)
        botoes = {}

        def selecionado():
            _modelo, it = arvore.get_selection().get_selected()
            if it is None:
                return None
            indice = modelo[it][5]
            return self._downloads[indice] if 0 <= indice < len(self._downloads) else None

        redesenhando = [False]

        def redesenhar():
            if redesenhando[0]:  # clear/select disparam "changed": sem recursao
                return
            redesenhando[0] = True
            try:
                _redesenhar()
            finally:
                redesenhando[0] = False

        def _redesenhar():
            _modelo, it = arvore.get_selection().get_selected()
            caminho_antes = None
            if it is not None and 0 <= modelo[it][5] < len(self._downloads):
                caminho_antes = self._downloads[modelo[it][5]].get("caminho")
            modelo.clear()
            for i, item in enumerate(self._downloads):
                r = resumir_download(item)
                modelo.append([r["nome"], r["tamanho"], r["progresso_pct"],
                               r["progresso_texto"], r["estado_texto"], i])
                if caminho_antes and item.get("caminho") == caminho_antes:
                    arvore.get_selection().select_path(
                        self.Gtk.TreePath.new_from_indices([i]))
            ativos = sum(1 for i in self._downloads if i.get("estado") == "baixando")
            if not self._downloads:
                status.set_text(f"Nenhum download ainda. Arquivos vao para {pasta_downloads()}.")
            else:
                status.set_text(
                    f"{len(self._downloads)} download(s)"
                    + (f", {ativos} baixando" if ativos else "")
                    + f". Arquivos em {pasta_downloads()}.")
            item = selecionado()
            botoes["cancelar"].set_sensitive(
                bool(item and item.get("estado") == "baixando"))

        def abrir_arquivo(*_):
            item = selecionado()
            if item is None:
                status.set_text("Escolhe um download da lista primeiro.")
                return
            if item.get("estado") == "baixando":
                status.set_text("Ainda baixando: espera concluir para abrir.")
                return
            caminho = Path(item.get("caminho") or "")
            if not caminho.is_file():
                status.set_text("Esse arquivo nao esta mais la (movido ou apagado).")
                return
            if not pode_abrir(caminho):
                status.set_text("Isso pode executar codigo: nao abro daqui. Confira pela pasta.")
                return
            if not self._abrir_caminho(caminho):
                status.set_text("Nao consegui abrir o arquivo.")

        def abrir_pasta(*_):
            item = selecionado()
            pasta = (Path(item["caminho"]).parent if item and item.get("caminho")
                     else pasta_downloads())
            pasta.mkdir(parents=True, exist_ok=True)
            if not self._abrir_caminho(pasta):
                status.set_text("Nao consegui abrir a pasta.")

        def cancelar(*_):
            item = selecionado()
            objeto = (item or {}).get("_obj")
            if item is None or item.get("estado") != "baixando" or objeto is None:
                return
            item["estado"] = "cancelado"
            item["fim"] = time.time()
            try:
                objeto.cancel()
            except Exception:
                pass
            self._salvar_downloads()
            redesenhar()

        def remover(*_):
            item = selecionado()
            if item is None:
                return
            if item.get("estado") == "baixando":
                status.set_text("Cancela primeiro, depois remove da lista.")
                return
            self._downloads = [i for i in self._downloads if i is not item]
            self._salvar_downloads()
            redesenhar()

        def limpar(*_):
            if not self._downloads:
                return
            pergunta = Gtk.MessageDialog(
                transient_for=dialogo, modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.OK_CANCEL,
                text="Limpar a lista de downloads? Os arquivos ficam no disco.")
            resposta = pergunta.run()
            pergunta.destroy()
            if resposta != Gtk.ResponseType.OK:
                return
            # o que esta baixando continua na lista (e baixando)
            self._downloads = [i for i in self._downloads
                               if i.get("estado") == "baixando"]
            self._salvar_downloads()
            redesenhar()

        arvore.connect("row-activated", abrir_arquivo)
        arvore.get_selection().connect(
            "changed", lambda *_: botoes["cancelar"].set_sensitive(
                bool(selecionado() and selecionado().get("estado") == "baixando")))
        rodape = Gtk.Box(spacing=6)
        for chave, rotulo, acao in (("abrir", "Abrir arquivo", abrir_arquivo),
                                    ("pasta", "Abrir pasta", abrir_pasta),
                                    ("cancelar", "Cancelar", cancelar),
                                    ("remover", "Remover da lista", remover),
                                    ("limpar", "Limpar lista", limpar),
                                    ("fechar", "Fechar", lambda *_: dialogo.destroy())):
            botao = Gtk.Button(label=rotulo)
            botao.connect("clicked", acao)
            botoes[chave] = botao
            rodape.pack_start(botao, False, False, 0)
        caixa.pack_start(rodape, False, False, 0)
        self._downloads_redesenhar = redesenhar
        dialogo.show_all()
        redesenhar()

    def ativar(self, v):
        if self.view in self.partes:
            self._vista[self.view] = time.monotonic()  # saiu agora
        self.abas.ir(self.abas.itens.index(v))
        if v in self.suspensas:
            self.suspensas.discard(v)
            v.reload()
        self.pilha.set_visible_child(v)  # inativas ocultas: WebKit freia rAF/timers
        if mudo_inativa():
            for outra in self.partes:
                try:
                    outra.set_is_muted(outra is not v)
                except Exception:
                    pass
        if not self.pergunta_aberta:
            self.fechar_aviso()
        v.grab_focus()
        v.queue_draw()  # aba que volta nao pode mostrar quadro parcial
        self.estado(v)
        if v in self.travadas:
            self.travou(v, None)
        elif v in self._sem_resposta:  # travou enquanto estava em segundo plano
            self._confirmar_trava(v)
        self.oferecer_preencher(v)

    def fechar_aba(self, v):
        if v not in self.partes:
            return
        self.travadas.discard(v)
        self._sem_resposta.pop(v, None)
        self._favicons.pop(v, None)
        self.popups.esquecer(v)
        self.suspensas.discard(v)
        self.ligadas.discard(v)
        self._vista.pop(v, None)
        sobrou = self.abas.fechar(v)
        self.partes.pop(v)[0].destroy()
        if not sobrou:
            self.win.destroy()
            return
        self.ativar(self.abas.ativa)
        v.destroy()

    def redimensionou(self, _win, evento):
        # configure-event dispara tambem ao so mover a janela: sem mudanca de
        # tamanho nao ha quadro novo para repintar
        tamanho = (evento.width, evento.height)
        if tamanho == self._tamanho:
            return False
        self._tamanho = tamanho
        # resize sob compositor proprio pode deixar quadro parcial (linhas/
        # cursor quebrado); repinta a aba ativa quando a janela assenta
        if self._resize_timer is not None:
            self.GLib.source_remove(self._resize_timer)
        def repintar():
            self._resize_timer = None
            if self.view is not None:
                self.view.queue_draw()
            self.pilha.queue_draw()
            return False
        self._resize_timer = self.GLib.timeout_add(120, repintar)
        return False

    def recarregar_aba(self, v):
        """Recupera aba travada: mata so o processo web dela e recarrega.
        As outras abas e a janela nao sao tocadas."""
        self.travadas.discard(v)
        self._sem_resposta.pop(v, None)
        self._aviso_trava = False
        try:
            v.terminate_web_process()
        except Exception:
            pass
        self.GLib.timeout_add(150, lambda: v.reload() or False)
        v.grab_focus()
        self.estado(v)

    def travou(self, v, motivo):
        # processo web morreu (crash/memoria): o ultimo quadro fica congelado
        # e parece so "nao mexe". Marca a aba e oferece recuperar na hora.
        razoes = getattr(self.WebKit2, "WebProcessTerminationReason", None)
        pedido = getattr(razoes, "TERMINATED_BY_API", None)
        if pedido is not None and motivo == pedido:
            return  # fomos nos, no "Recarregar aba": nao avisar de novo
        self.travadas.add(v)
        self.estado(v)
        if v is self.view:
            self.avisar("O processo desta aba morreu e a pagina congelou.",
                        [("Recarregar aba", lambda: self.recarregar_aba(v))])
            self._aviso_trava = True  # depois do avisar(), que zera a marca

    def abrir_firefox(self, v):
        """Saida de emergencia: mesma pagina no Firefox, sem fechar a aba."""
        try:
            subprocess.Popen(["firefox", v.get_uri() or INICIAL],
                             start_new_session=True)
        except OSError:
            self.avisar("Firefox nao encontrado neste PC.")

    def responsivo(self, v, *_):
        try:
            responde = v.get_is_web_process_responsive()
        except Exception:
            return
        if responde:
            self._sem_resposta.pop(v, None)
            if self._aviso_trava and v is self.view:
                self.fechar_aviso()
            self.estado(v)
            return
        # parou de responder: marca a aba (⚠) e confirma em 2,5 s antes de
        # avisar -- engasgo curto de GC/animacao nao vira alarme, mas trava
        # de verdade (o Chess.com congelado com o relogio correndo) avisa
        # com recuperacao. Nunca recarrega sozinho: em bullet isso pode
        # custar a partida; a escolha e do Jacob, na hora.
        if v not in self._sem_resposta:
            self._sem_resposta[v] = time.monotonic()
            self.GLib.timeout_add(2500, self._confirmar_trava, v)
        self.estado(v)

    def _confirmar_trava(self, v):
        if v not in self._sem_resposta or v not in self.partes:
            return False  # voltou a responder (ou a aba fechou) a tempo
        if v is self.view and not self._aviso_trava:
            texto = ("O Chess.com parou de responder. Recarregar pode "
                     "reconectar na partida; no Firefox ela continua de la."
                     if eh_chess(v.get_uri()) else
                     "Esta aba nao esta respondendo.")
            self.avisar(texto,
                        [("Recarregar aba", lambda: self.recarregar_aba(v)),
                         ("Abrir no Firefox", lambda: self.abrir_firefox(v))])
            self._aviso_trava = True
        return False

    def falhou(self, v, _evento, _uri, erro):
        # cancelado (302) e download virando arquivo (102) nao sao falha
        if getattr(erro, "code", None) in (302, 102):
            return False
        if v is self.view:
            self.avisar("A pagina nao carregou.", [("Tentar de novo", v.reload)])
            return True
        return False

    def carregou(self, v, evento):
        if evento in (self.WebKit2.LoadEvent.COMMITTED, self.WebKit2.LoadEvent.FINISHED):
            self.travadas.discard(v)
        self.estado(v)
        if evento == self.WebKit2.LoadEvent.FINISHED and v is self.view:
            self.oferecer_preencher(v)

    # senhas

    def avisar(self, texto, acoes=()):
        self.fechar_aviso()
        rotulo = self.Gtk.Label(label=texto)
        rotulo.set_ellipsize(self.Pango.EllipsizeMode.END)
        self.aviso.pack_start(rotulo, False, False, 0)
        for nome, acao in (*acoes, ("Agora não" if acoes else "Ok", None)):
            def clicou(_b, acao=acao):
                self.fechar_aviso()
                if acao:
                    acao()
            self.aviso.pack_start(self.botao(nome, clicou), False, False, 0)
        self.aviso.show_all()

    def fechar_aviso(self):
        self.pergunta_aberta = self._aviso_trava = False
        for w in self.aviso.get_children():
            w.destroy()
        self.aviso.hide()

    def senha_enviada(self, _scripts, mensagem):
        try:
            d = json.loads(mensagem.get_js_value().to_string())
            url, usuario, senha = d["url"], d["usuario"], d["senha"]
        except (ValueError, KeyError, TypeError):
            return
        if not senhas.pode_oferecer(url, usuario, senha):
            return
        onde = senhas.origem(url)

        def salvar():
            self._no_cofre(("salvar", onde, usuario),
                           lambda: self.cofre.salvar(onde, usuario, senha))

        # site antes do usuario: nome comprido (a pagina escolhe) nao o esconde
        self.avisar(f"Salvar senha para {onde}? Usuario: {usuario[:60]}", [("Salvar", salvar)])
        self.pergunta_aberta = True

    def _no_cofre(self, chave, tarefa, pronto=None):
        """libsecret trancado espera o dialogo de desbloqueio: roda em
        thread e so o resultado volta para a thread do GTK."""
        if chave in self._cofre_ocupado:
            return
        self._cofre_ocupado.add(chave)

        def entregar(valor, erro):
            self._cofre_ocupado.discard(chave)
            if erro:
                self.avisar(erro)
            elif pronto:
                pronto(valor)
            return False

        def trabalhar():
            try:
                valor, erro = tarefa(), None
            except senhas.CofreIndisponivel as e:
                valor, erro = None, str(e)
            except Exception:  # mensagem original pode citar dado sensivel
                valor, erro = None, "Cofre de senhas falhou. Nada foi feito."
            self.GLib.idle_add(entregar, valor, erro)

        threading.Thread(target=trabalhar, daemon=True).start()

    def oferecer_preencher(self, v):
        if eh_chess(v.get_uri()):
            return  # nada de run_javascript disputando com a partida
        onde = senhas.origem(v.get_uri())
        if not onde or senhas.sessao_sem_senha(v.get_uri()):
            return  # Google/YouTube: sessao por cookie, nao senha guardada

        def ainda_vale():
            return v in self.partes and v is self.view and senhas.origem(v.get_uri()) == onde

        def oferecer(usuarios):
            # nao cobre uma pergunta de salvar que ainda esta aberta
            if usuarios and ainda_vale() and not self.aviso.get_visible():
                self.avisar(f"Senha salva para {onde}.",
                            [(f"Preencher {u}", lambda u=u: self.preencher(v, onde, u))
                             for u in usuarios[:3]])

        def respondeu(view, resultado):
            try:
                tem = view.run_javascript_in_world_finish(resultado).get_js_value().to_boolean()
            except Exception:
                return
            if tem and ainda_vale():
                self._no_cofre(("usuarios", onde), lambda: self.cofre.usuarios(onde), oferecer)

        v.run_javascript_in_world(senhas.TEM_CAMPO, MUNDO, None, respondeu)

    def preencher(self, v, onde, usuario):
        if senhas.origem(v.get_uri()) != onde:
            return

        def injetar(senha):  # a aba pode ter navegado enquanto o cofre abria
            if senha and v in self.partes and senhas.origem(v.get_uri()) == onde:
                v.run_javascript_in_world(senhas.script_preencher(onde, usuario, senha),
                                          MUNDO, None, None)

        self._no_cofre(("ler", onde, usuario), lambda: self.cofre.ler(onde, usuario), injetar)

    def botao(self, texto, acao):
        b = self.Gtk.Button(label=texto)
        b.set_can_focus(False)
        b.connect("clicked", acao)
        return b

    def estado(self, view=None, *_):
        # Chess.com/Muse disparam notify de titulo/progresso em rajada; sem
        # coalescer, cada um redesenhava todas as abas na thread da UI e a
        # pagina disputava com a propria barra. 50 ms junta a rajada e so a
        # aba que mudou (mais a ativa) e atualizada.
        if view in self.partes:
            self._sujas.add(view)
        if self._estado_timer is None:
            # Chess.com ativo: a UI espera 250 ms entre atualizacoes de
            # aba/barra -- quem tem prioridade e o processo do jogo, nao
            # o redesenho da nossa faixa no meio do bullet
            espera = 250 if (self.view is not None
                             and eh_chess(self.view.get_uri())) else 50
            self._estado_timer = self.GLib.timeout_add(espera, self._estado_agora)

    def _mostrar_favicon(self, icone, favicon):
        """Favicon reduzido a 16x16 uma unica vez; surface grande redesenhada
        a cada quadro da faixa custava caro em pagina pesada."""
        try:
            largura, altura = favicon.get_width(), favicon.get_height()
            pixbuf = self.Gdk.pixbuf_get_from_surface(favicon, 0, 0, largura, altura)
            if pixbuf is not None and (largura, altura) != (16, 16):
                pixbuf = pixbuf.scale_simple(16, 16, self.GdkPixbuf.InterpType.BILINEAR)
            if pixbuf is not None:
                icone.set_from_pixbuf(pixbuf)
                return
        except Exception:
            pass
        icone.set_from_surface(favicon)

    def _estado_agora(self):
        self._estado_timer = None
        sujas, self._sujas = self._sujas, set()
        if self.view is not None:
            sujas.add(self.view)
        for view in sujas:
            if view not in self.partes or view in self.suspensas:
                continue
            item, titulo, icone = self.partes[view]
            nome = view.get_title() or "nova aba"
            rotulo = ("⚠ " if view in self.travadas or view in self._sem_resposta
                      else "· " if view.is_loading() else "") + nome
            # set_text no Label: Button.set_label recria o filho e perde o
            # corte com "..." (a aba crescia com o titulo)
            texto = titulo.get_child()
            if texto.get_text() != rotulo:
                texto.set_text(rotulo)
                titulo.set_tooltip_text(nome)
            try:
                favicon = view.get_favicon()
            except Exception:
                favicon = None
            if self._favicons.get(view) is not favicon:
                self._favicons[view] = favicon
                if favicon is not None:
                    self._mostrar_favicon(icone, favicon)
                else:
                    icone.set_from_icon_name("text-html", self.Gtk.IconSize.MENU)
            classe = item.get_style_context()
            (classe.add_class if view is self.view else classe.remove_class)("ativa")
        # classe ativa de todas (troca de aba nao passa pelo notify da antiga),
        # mas so mexe no estilo de quem realmente mudou
        for view, (item, _titulo, _icone) in self.partes.items():
            classe = item.get_style_context()
            if classe.has_class("ativa") != (view is self.view):
                (classe.add_class if view is self.view else classe.remove_class)("ativa")
        v = self.view
        if v is None:
            return False
        carregando = v.is_loading()
        if not self.barra.has_focus() or self.barra_de is not v:
            if self.barra.get_text() != (v.get_uri() or ""):
                self.barra.set_text(v.get_uri() or "")
            self.barra_de = v
        # no Chess.com a fracao de progresso so redesenharia a barra a toa
        progresso = (v.get_estimated_load_progress()
                     if carregando and not eh_chess(v.get_uri()) else 0)
        if abs(self.barra.get_progress_fraction() - progresso) > 0.02:
            self.barra.set_progress_fraction(progresso)
        rotulo = "X" if carregando else "R"
        if self.recarregar.get_label() != rotulo:
            self.recarregar.set_label(rotulo)
        self.voltar.set_sensitive(v.can_go_back())
        self.avancar.set_sensitive(v.can_go_forward())
        titulo_janela = f"JBrowser - {v.get_title()}" if v.get_title() else "JBrowser"
        if self.win.get_title() != titulo_janela:
            self.win.set_title(titulo_janela)
        return False

    def ir(self, texto):
        if not texto.strip():
            return
        if texto.strip() == ":config":
            self.view.grab_focus()
            self.nova_aba("jbrowser://config")
            return
        url = normalizar(texto)
        self.view.grab_focus()
        if rota(url) == "web":
            self.view.load_uri(url)
        else:  # arquivo local, yt: e video do YouTube: motor proprio
            subprocess.Popen([sys.executable, str(AQUI / "jbrowser.py"), url], start_new_session=True)

    def tecla(self, _win, e):
        nome = self.Gdk.keyval_name(e.keyval)
        ctrl = e.state & self.Gdk.ModifierType.CONTROL_MASK
        alt = e.state & self.Gdk.ModifierType.MOD1_MASK
        if ctrl and nome in ("t", "T"):
            self.nova_aba()
        elif ctrl and nome in ("w", "W"):
            self.fechar_aba(self.view)
        elif ctrl and nome in ("Tab", "ISO_Left_Tab"):
            shift = e.state & self.Gdk.ModifierType.SHIFT_MASK
            self.abas.ciclar(-1 if shift else 1)
            self.ativar(self.view)
        elif alt and len(nome or "") == 1 and nome in "123456789":
            self.abas.ir(int(nome) - 1)
            self.ativar(self.view)
        elif ctrl and nome in ("l", "L"):
            self.barra.grab_focus()
            self.barra.select_region(0, -1)
        elif ctrl and e.state & self.Gdk.ModifierType.SHIFT_MASK and nome in ("k", "K"):
            self.abrir_cookies()
        elif ctrl and (nome in ("j", "J") or
                       (e.state & self.Gdk.ModifierType.SHIFT_MASK and nome in ("y", "Y"))):
            self.abrir_downloads()
        elif ctrl and nome in ("r", "R"):
            self.view.reload()
        elif ctrl and e.state & self.Gdk.ModifierType.SHIFT_MASK and nome in ("f", "F"):
            self.abrir_firefox(self.view)
        elif alt and nome == "Left":
            self.view.go_back()
        elif alt and nome == "Right":
            self.view.go_forward()
        elif nome == "Escape" and (self.view.is_loading() or self.barra.has_focus()):
            self.view.stop_loading()
            self.view.grab_focus()
            self.estado()
        else:
            return False
        return True

    def politica(self, _view, decisao, tipo):
        if tipo == self.WebKit2.PolicyDecisionType.RESPONSE and not decisao.is_mime_type_supported():
            decisao.download()
            return True
        return False

    def download(self, _contexto, baixando):
        """Cada download vira item visivel da lista (botao Downloads/Ctrl+J),
        com progresso ao vivo e historico ao reabrir. Nada de so print."""
        item = {"nome": "download", "caminho": "", "origem": "",
                "tamanho": None, "baixado": None, "progresso": None,
                "estado": "baixando", "inicio": time.time(), "fim": None,
                "erro": "", "_obj": baixando}
        try:
            item["origem"] = baixando.get_request().get_uri() or ""
        except Exception:
            pass
        self._downloads = adicionar_download(self._downloads, item)
        self._agendar_downloads()

        def atualizar_total():
            try:
                total = baixando.get_response().get_content_length()
                if total and total > 0:
                    item["tamanho"] = int(total)
            except Exception:
                pass

        ultimo = [0.0]

        def progresso(*_):
            if item["estado"] != "baixando":
                return
            # received-data dispara a cada bloco: stat() e redesenho no
            # maximo 4 vezes por segundo, senao disputa com a interface
            agora = time.monotonic()
            if agora - ultimo[0] < 0.25:
                return
            ultimo[0] = agora
            atualizar_total()
            try:
                fracao = baixando.get_estimated_progress()
                if fracao is not None and fracao >= 0:
                    item["progresso"] = min(1.0, float(fracao))
            except Exception:
                pass
            # baixado real: tamanho parcial no disco; sem arquivo ainda,
            # estima pela fracao do total conhecido
            try:
                parcial = Path(item["caminho"]).stat().st_size
                if parcial:
                    item["baixado"] = parcial
            except Exception:
                if item["tamanho"] and item["progresso"] is not None:
                    item["baixado"] = int(item["tamanho"] * item["progresso"])
            self._agendar_downloads()

        def escolher(d, sugerido):
            pasta = pasta_downloads()
            pasta.mkdir(parents=True, exist_ok=True)
            ocupados = {i.get("caminho") for i in self._downloads
                        if i is not item and i.get("estado") == "baixando"}
            destino = destino_livre(pasta, sugerido, ocupados)
            d.set_allow_overwrite(False)
            d.set_destination(destino.as_uri())
            item["nome"] = destino.name
            item["caminho"] = str(destino)
            atualizar_total()
            self._salvar_downloads()
            self._agendar_downloads()
            return True

        def terminou(*_):
            if item["estado"] == "baixando":
                item["estado"] = "concluido"
                item["progresso"] = 1.0
                item["fim"] = time.time()
                try:
                    item["tamanho"] = Path(item["caminho"]).stat().st_size
                    item["baixado"] = item["tamanho"]
                except Exception:
                    pass
            self._salvar_downloads()
            self._agendar_downloads()

        def falhou(_d, erro):
            if item["estado"] == "baixando":
                texto = str(erro or "")
                item["estado"] = ("cancelado" if "cancel" in texto.lower()
                                  else "falhou")
                item["erro"] = texto
                item["fim"] = time.time()
            self._salvar_downloads()
            self._agendar_downloads()

        baixando.connect("decide-destination", escolher)
        for sinal, acao in (("notify::estimated-progress", progresso),
                            ("received-data", progresso),
                            ("finished", terminou),
                            ("failed", falhou)):
            try:
                baixando.connect(sinal, acao)
            except Exception:
                pass  # sinal ausente em WebKit velho: lista ainda mostra o item


def main(url=None):
    preparar_ambiente()
    Janela(url).Gtk.main()
