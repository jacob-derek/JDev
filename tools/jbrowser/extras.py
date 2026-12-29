"""Configuracoes (:config), lista do bloqueador e regra de suspensao. Sem GTK."""
import html
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

BASE = Path.home() / ".local/share/jbrowser"
EXTRA = Path.home() / ".config/jbrowser/bloqueio.txt"  # um dominio por linha
PADRAO = {"bloqueador": True, "suspender_min": 30, "tema_pc": False, "escuro_sites": False}
TEMPOS = (0, 5, 15, 30, 60)
# so anuncio/rastreio; nada de dominio usado em login Google/YouTube
DOMINIOS = """doubleclick.net googlesyndication.com googleadservices.com google-analytics.com
googletagservices.com adservice.google.com amazon-adsystem.com adnxs.com adsrvr.org criteo.com
criteo.net taboola.com outbrain.com pubmatic.com rubiconproject.com openx.net casalemedia.com
scorecardresearch.com quantserve.com hotjar.com moatads.com popads.net""".split()


def carregar(arquivo=None):
    cfg = dict(PADRAO)
    try:
        dados = json.loads(Path(arquivo or BASE / "config.json").read_text())
        cfg.update({k: v for k, v in dados.items() if k in PADRAO and type(v) is type(PADRAO[k])})
    except (OSError, ValueError, AttributeError):
        pass
    return cfg


def salvar(cfg, arquivo=None):
    arquivo = Path(arquivo or BASE / "config.json")
    try:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        arquivo.write_text(json.dumps(cfg))
    except OSError:
        pass


def regras(extra=None):
    """Regras no formato do WebKit: bloqueia so como terceiro."""
    dominios = list(DOMINIOS)
    try:
        for linha in Path(extra or EXTRA).read_text().splitlines():
            d = linha.strip().lower()
            if d and all(c.isascii() and (c.isalnum() or c in ".-") for c in d):
                dominios.append(d)
    except (OSError, UnicodeError):
        pass
    return json.dumps([{"trigger": {"url-filter": r"^https?://([^/:]+\.)?" + d.replace(".", r"\.") + "[/:]",
                                    "load-type": ["third-party"]},
                        "action": {"type": "block"}} for d in dict.fromkeys(dominios)])


def aplicar_acao(url, cfg, token):
    """Le jbrowser://config?... Devolve 'limpar', 'confirmar', 'mudou' ou None.
    Sem o token da sessao nada acontece."""
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    if q.get("t") != token:
        return None
    if q.get("acao") in ("limpar", "confirmar"):
        return q["acao"]
    chave, valor = q.get("k"), q.get("v", "")
    if chave == "suspender_min" and valor.isdigit() and int(valor) in TEMPOS:
        cfg[chave] = int(valor)
    elif chave in PADRAO and isinstance(PADRAO[chave], bool) and valor in ("0", "1"):
        cfg[chave] = valor == "1"
    else:
        return None
    return "mudou"


def pagina(cfg, token, tema, acao=None):
    def link(rotulo, consulta, ativo=False):
        return (f'<a class="{"on" if ativo else ""}" href="jbrowser://config?'
                f'{html.escape(consulta)}&amp;t={token}">{rotulo}</a>')

    def chave(titulo, nome):
        return (f"<p><span>{titulo}</span>{link('ligado', f'k={nome}&v=1', cfg[nome])}"
                f"{link('desligado', f'k={nome}&v=0', not cfg[nome])}</p>")

    tempos = "".join(link(f"{m} min" if m else "nunca", f"k=suspender_min&v={m}",
                          cfg["suspender_min"] == m) for m in TEMPOS)
    if acao == "confirmar":
        limpar = "Apagar cache e lista de downloads? " + link("sim, limpar", "acao=limpar")
    else:
        limpar = link("limpar historico", "acao=confirmar")
    aviso = "<p>Limpo. Logins e arquivos baixados continuam.</p>" if acao == "limpar" else ""
    cor = lambda k, d: tema.get(k, d)
    return (
        "<!doctype html><meta charset=utf-8><title>config</title><style>"
        f"body{{background:{cor('bg', '#1a1b26')};color:{cor('fg', '#a9b1d6')};font-family:monospace;"
        "max-width:44em;margin:3em auto;padding:0 1em;letter-spacing:.02em;line-height:2}"
        "p{display:flex;gap:1em;flex-wrap:wrap}span{flex:1}a{color:inherit;text-decoration:none;opacity:.6}"
        f"a.on{{opacity:1;color:{cor('focus', '#b04a67')};text-decoration:underline}}</style><h2>:config</h2>"
        + chave("Bloqueador de anuncios", "bloqueador")
        + f"<p><span>Suspender aba parada</span>{tempos}</p>"
        + chave("Sites seguem o tema do JDev", "tema_pc")
        + chave("Pedir modo escuro aos sites", "escuro_sites")
        + f"<p><span>Historico</span>{limpar}</p>{aviso}")


def pode_suspender(parada_s, minutos, url, ativa, ocupada, ligada):
    """`ocupada`: carregando ou tocando. `ligada`: divide processo com outra
    aba (popup). Chess.com fica de fora: derrubaria a partida."""
    host = (urlsplit(url or "").hostname or "").lower()
    return bool(minutos and not (ativa or ocupada or ligada) and url
                and url.startswith(("http://", "https://"))
                and host != "chess.com" and not host.endswith(".chess.com")
                and parada_s >= minutos * 60)
