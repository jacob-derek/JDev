#!/usr/bin/env python3
"""Modo web do JBrowser: janela, barra, atalhos e perfil sao nossos; o WebKitGTK so renderiza."""
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import jyt
import senhas
from abas import Abas

AQUI = Path(__file__).resolve().parent
# UA compativel com WebKit: alguns sites (Muse) barram navegador desconhecido
# como "audiencia nao liberada". A janela continua sendo o JBrowser.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.4 Safari/605.1.15")
INSTALAR = "sudo xbps-install -S python3-gobject libwebkit2gtk41"
MUNDO = "jbrowser"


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


def pasta_perfil():
    return Path.home() / ".local/share/jbrowser/webkit"


def carregar_gtk():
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


def destino_livre(pasta, nome):
    nome = Path(nome or "").name or "download"
    destino, n = pasta / nome, 1
    while destino.exists():
        destino = pasta / f"{Path(nome).stem} ({n}){Path(nome).suffix}"
        n += 1
    return destino


def aplicar_tema(Gtk, Gdk):
    """Cores do JDev na barra. Qualquer falha deixa o tema padrao do GTK."""
    try:
        raiz = next(p for p in AQUI.parents if (p / "jcore/jtheme.py").is_file())
        sys.path.insert(0, str(raiz))
        from jcore.jtheme import T
        estilo = Gtk.CssProvider()
        apagado = T.get("secondary", T["fg"])
        estilo.load_from_data(
            f"#barra, #abas, #aviso {{ background: {T['bg']}; padding: 2px 4px; color: {T['fg']}; }}"
            f"#barra button, #barra entry, #aviso button {{ background: {T['bg_alt']}; color: {T['fg']};"
            " border: none; box-shadow: none; }"
            f"#abas button {{ background: transparent; color: {apagado}; border: none; box-shadow: none;"
            " padding: 0 6px; min-height: 20px; min-width: 0; }"
            f"#abas .ativa button {{ background: {T['bg_alt']}; color: {T['fg']}; }}".encode())
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), estilo, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    except Exception:
        pass


def criar_contexto(WebKit2):
    perfil = pasta_perfil()
    perfil.mkdir(parents=True, exist_ok=True)
    perfil.chmod(0o700)
    dados = WebKit2.WebsiteDataManager(base_data_directory=str(perfil / "data"),
                                       base_cache_directory=str(perfil / "cache"))
    contexto = WebKit2.WebContext.new_with_website_data_manager(dados)
    cookies = contexto.get_cookie_manager()
    cookies.set_persistent_storage(str(perfil / "cookies.sqlite"), WebKit2.CookiePersistentStorage.SQLITE)
    cookies.set_accept_policy(WebKit2.CookieAcceptPolicy.NO_THIRD_PARTY)
    return contexto


def criar_ajustes(WebKit2):
    ajustes = WebKit2.Settings()
    ajustes.set_user_agent(UA)
    politica = {"never": "NEVER", "always": "ALWAYS", "ondemand": "ON_DEMAND"}.get(
        os.environ.get("JBROWSER_WEBKIT_HARDWARE", "").lower())
    if politica:
        ajustes.set_hardware_acceleration_policy(getattr(WebKit2.HardwareAccelerationPolicy, politica))
    return ajustes


class Janela:
    barra_de = None
    pergunta_aberta = False  # "salvar senha?" sobrevive a troca de aba

    def __init__(self, url):
        Gtk, Gdk, WebKit2 = carregar_gtk()
        self.Gtk, self.Gdk, self.WebKit2 = Gtk, Gdk, WebKit2
        if not Gtk.init_check()[0]:
            raise FaltaDependencia("Sem tela grafica (DISPLAY).")
        from gi.repository import Pango
        self.Pango = Pango
        aplicar_tema(Gtk, Gdk)
        self.contexto = criar_contexto(WebKit2)
        self.ajustes = criar_ajustes(WebKit2)
        self.abas, self.cofre = Abas(), senhas.Cofre()
        self.partes = {}  # view -> (caixa da aba, botao do titulo)

        self.scripts = WebKit2.UserContentManager()
        self.scripts.connect("script-message-received::jbsenha", self.senha_enviada)
        self.scripts.register_script_message_handler_in_world("jbsenha", MUNDO)
        self.scripts.add_script(WebKit2.UserScript.new_for_world(
            senhas.CAPTURA, WebKit2.UserContentInjectedFrames.TOP_FRAME,
            WebKit2.UserScriptInjectionTime.START, MUNDO, None, None))

        self.win = Gtk.Window(title="JBrowser")
        self.win.set_default_size(1200, 750)
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        topo = Gtk.Box(spacing=4, name="barra")
        self.voltar = self.botao("<", lambda *_: self.view.go_back())
        self.avancar = self.botao(">", lambda *_: self.view.go_forward())
        self.recarregar = self.botao("R", lambda *_: self.view.stop_loading()
                                     if self.view.is_loading() else self.view.reload())
        self.barra = Gtk.Entry()
        self.barra.connect("activate", lambda e: self.ir(e.get_text()))
        for w in (self.voltar, self.avancar, self.recarregar):
            topo.pack_start(w, False, False, 0)
        topo.pack_start(self.barra, True, True, 0)
        topo.pack_start(self.botao("+", lambda *_: self.nova_aba()), False, False, 0)
        self.aviso = Gtk.Box(spacing=6, name="aviso")
        self.pilha = Gtk.Stack()
        self.faixa = Gtk.Box(spacing=2, name="abas")
        caixa.pack_start(topo, False, False, 0)
        caixa.pack_start(self.aviso, False, False, 0)
        caixa.pack_start(self.pilha, True, True, 0)
        caixa.pack_start(self.faixa, False, False, 0)  # embaixo: o topo fica limpo
        self.win.add(caixa)
        self.win.connect("destroy", Gtk.main_quit)
        self.win.connect("key-press-event", self.tecla)
        self.contexto.connect("download-started", self.download)
        self.win.show_all()
        self.aviso.hide()
        self.nova_aba(url)

    @property
    def view(self):
        return self.abas.ativa

    def nova_aba(self, url=None, relacionada=None):
        W = self.WebKit2
        if relacionada:  # window.open precisa do mesmo processo da aba que abriu
            v = W.WebView.new_with_related_view(relacionada)
        else:
            v = W.WebView(web_context=self.contexto, user_content_manager=self.scripts)
        v.set_settings(self.ajustes)

        item = self.Gtk.Box()
        titulo = self.botao("nova aba", lambda *_: self.ativar(v))
        rotulo = titulo.get_child()
        rotulo.set_ellipsize(self.Pango.EllipsizeMode.END)
        rotulo.set_width_chars(4)
        rotulo.set_max_width_chars(20)
        fechar = self.botao("×", lambda *_: self.fechar_aba(v))
        for b in (titulo, fechar):
            b.connect("button-press-event", lambda _b, e: e.button == 2 and (self.fechar_aba(v) or True))
        item.pack_start(titulo, True, True, 0)
        item.pack_start(fechar, False, False, 0)
        item.show_all()
        self.partes[v] = (item, titulo)

        v.connect("notify::title", self.estado)
        v.connect("notify::uri", self.estado)
        v.connect("notify::is-loading", self.estado)
        v.connect("notify::estimated-load-progress", self.estado)
        v.connect("load-changed", self.carregou)
        v.connect("create", lambda pai, _acao: self.nova_aba(relacionada=pai))
        v.connect("close", self.fechar_aba)
        v.connect("permission-request", lambda _v, pedido: pedido.deny() or True)
        v.connect("decide-policy", self.politica)
        v.connect("web-process-terminated", self.travou)

        v.show()
        self.pilha.add(v)
        self.faixa.pack_start(item, False, False, 0)
        self.abas.abrir(v)
        self.faixa.reorder_child(item, self.abas.atual)
        self.ativar(v)
        if url:
            v.load_uri(url)
        elif not relacionada:
            self.barra.grab_focus()
        return v

    def ativar(self, v):
        self.abas.ir(self.abas.itens.index(v))
        self.pilha.set_visible_child(v)
        if not self.pergunta_aberta:
            self.fechar_aviso()
        v.grab_focus()
        self.estado()
        self.oferecer_preencher(v)

    def fechar_aba(self, v):
        if v not in self.partes:
            return
        sobrou = self.abas.fechar(v)
        self.partes.pop(v)[0].destroy()
        if not sobrou:
            self.win.destroy()
            return
        self.ativar(self.abas.ativa)
        v.destroy()

    def travou(self, v, _motivo):
        if v is self.view:
            self.avisar("A pagina desta aba travou.", [("Recarregar", v.reload)])

    def carregou(self, v, evento):
        self.estado()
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
        self.pergunta_aberta = False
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
            try:
                self.cofre.salvar(onde, usuario, senha)
            except senhas.CofreIndisponivel as e:
                self.avisar(str(e))

        self.avisar(f"Salvar senha de {usuario} para {onde}?", [("Salvar", salvar)])
        self.pergunta_aberta = True

    def oferecer_preencher(self, v):
        onde = senhas.origem(v.get_uri())
        if not onde:
            return

        def respondeu(view, resultado):
            try:
                tem = view.run_javascript_in_world_finish(resultado).get_js_value().to_boolean()
                usuarios = self.cofre.usuarios(onde) if tem else []
            except senhas.CofreIndisponivel as e:
                self.avisar(str(e))
                return
            except Exception:
                return
            # nao cobre uma pergunta de salvar que ainda esta aberta
            if usuarios and view is self.view and not self.aviso.get_visible():
                self.avisar(f"Senha salva para {onde}.",
                            [(f"Preencher {u}", lambda u=u: self.preencher(view, onde, u))
                             for u in usuarios[:3]])

        v.run_javascript_in_world(senhas.TEM_CAMPO, MUNDO, None, respondeu)

    def preencher(self, v, onde, usuario):
        if senhas.origem(v.get_uri()) != onde:
            return
        try:
            senha = self.cofre.ler(onde, usuario)
        except senhas.CofreIndisponivel as e:
            self.avisar(str(e))
            return
        if senha:
            v.run_javascript_in_world(senhas.script_preencher(onde, usuario, senha), MUNDO, None, None)

    def botao(self, texto, acao):
        b = self.Gtk.Button(label=texto)
        b.set_can_focus(False)
        b.connect("clicked", acao)
        return b

    def estado(self, *_):
        for view, (item, titulo) in self.partes.items():
            nome = view.get_title() or "nova aba"
            titulo.set_label(("· " if view.is_loading() else "") + nome)
            titulo.set_tooltip_text(nome)
            classe = item.get_style_context()
            (classe.add_class if view is self.view else classe.remove_class)("ativa")
        self.faixa.set_visible(len(self.abas.itens) > 1)
        v = self.view
        if v is None:
            return
        carregando = v.is_loading()
        if not self.barra.has_focus() or self.barra_de is not v:
            self.barra.set_text(v.get_uri() or "")
            self.barra_de = v
        self.barra.set_progress_fraction(v.get_estimated_load_progress() if carregando else 0)
        self.recarregar.set_label("X" if carregando else "R")
        self.voltar.set_sensitive(v.can_go_back())
        self.avancar.set_sensitive(v.can_go_forward())
        self.win.set_title(f"JBrowser - {v.get_title()}" if v.get_title() else "JBrowser")

    def ir(self, texto):
        if not texto.strip():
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
        elif ctrl and nome in ("r", "R"):
            self.view.reload()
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
        def escolher(d, sugerido):
            pasta = Path.home() / "Downloads"
            pasta.mkdir(exist_ok=True)
            destino = destino_livre(pasta, sugerido)
            d.set_allow_overwrite(False)
            d.set_destination(destino.as_uri())
            print(f"baixando para {destino}")
            return True

        baixando.connect("decide-destination", escolher)


def main(url):
    Janela(url).Gtk.main()
