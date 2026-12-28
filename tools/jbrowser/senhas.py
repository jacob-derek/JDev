"""Senhas no cofre do sistema (Secret Service via libsecret). Nada e gravado em arquivo por aqui."""
import json
from urllib.parse import urlsplit

# unica excecao ao https: servidor de desenvolvimento no proprio PC
LOCAIS = ("localhost", "127.0.0.1", "::1")


class CofreIndisponivel(Exception):
    pass


def origem(url):
    """Origem exata (esquema://host[:porta]) onde senha e permitida, ou None."""
    try:
        p = urlsplit(url or "")
        host, porta = p.hostname, p.port
    except ValueError:
        return None
    if not host or not (p.scheme == "https" or (p.scheme == "http" and host in LOCAIS)):
        return None
    if ":" in host:
        host = f"[{host}]"
    if porta and porta != {"https": 443, "http": 80}[p.scheme]:
        host += f":{porta}"
    return f"{p.scheme}://{host}"


# Login Google/YouTube se mantem por cookie de sessao persistente no
# perfil do JBrowser, nao por senha guardada: nunca oferecer salvar aqui.
_SESSAO_SEM_SENHA = ("google.com", "youtube.com", "youtu.be",
                     "google.com.br", "youtube-nocookie.com")


def sessao_sem_senha(url):
    try:
        host = (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return False
    return any(host == dominio or host.endswith("." + dominio)
               for dominio in _SESSAO_SEM_SENHA)


def pode_oferecer(url, usuario, senha):
    return bool(origem(url) and usuario and senha
                and not sessao_sem_senha(url))


class Cofre:
    def _secret(self):
        try:
            import gi
            gi.require_version("Secret", "1")
            from gi.repository import Secret
        except (ImportError, ValueError):
            raise CofreIndisponivel("libsecret nao encontrada. No Void, procure: xbps-query -Rs secret") from None
        texto = Secret.SchemaAttributeType.STRING
        return Secret, Secret.Schema.new("dev.jdev.jbrowser.Login", Secret.SchemaFlags.NONE,
                                         {"origem": texto, "usuario": texto})

    def _chamar(self, funcao):
        Secret, esquema = self._secret()
        try:
            return funcao(Secret, esquema)
        except Exception:  # a mensagem original nao e repassada de proposito
            raise CofreIndisponivel("Cofre de senhas indisponivel ou trancado. Nada foi salvo.") from None

    def usuarios(self, onde):
        def buscar(Secret, esquema):
            itens = Secret.password_search_sync(esquema, {"origem": onde}, Secret.SearchFlags.ALL, None)
            return sorted(i.get_attributes()["usuario"] for i in itens)
        return self._chamar(buscar)

    def ler(self, onde, usuario):
        return self._chamar(lambda S, e: S.password_lookup_sync(e, {"origem": onde, "usuario": usuario}, None))

    def salvar(self, onde, usuario, senha):
        def gravar(S, e):
            if not S.password_store_sync(e, {"origem": onde, "usuario": usuario}, S.COLLECTION_DEFAULT,
                                         f"JBrowser: {usuario} em {onde}", senha, None):
                raise RuntimeError
        self._chamar(gravar)


# Roda num mundo JS isolado: a pagina nao enxerga nem chama este codigo.
_CAMPOS = r"""
function jbCampos(raiz) {
  const senhas = [...raiz.querySelectorAll('input[type=password]')]
    .filter(c => !c.disabled && c.getClientRects().length);
  if (!senhas.length) return null;
  const senha = senhas[0];
  const todos = [...(senha.form || document).querySelectorAll('input')];
  const usuario = todos.slice(0, todos.indexOf(senha)).reverse()
    .find(c => ['text', 'email', 'tel'].includes(c.type) && !c.disabled && c.getClientRects().length);
  return { senha, usuario, senhas };
}
"""

CAPTURA = _CAMPOS + r"""
document.addEventListener('submit', ev => {
  if (!ev.isTrusted) return;
  const c = jbCampos(ev.target);
  // troca de senha (valores diferentes) fica de fora
  if (!c || !c.usuario || new Set(c.senhas.map(s => s.value).filter(v => v)).size !== 1) return;
  window.webkit.messageHandlers.jbsenha.postMessage(JSON.stringify(
    { url: location.origin, usuario: c.usuario.value, senha: c.senha.value }));
}, true);
"""

TEM_CAMPO = _CAMPOS + "jbCampos(document) !== null;"


def script_preencher(onde, usuario, senha):
    dados = json.dumps([onde, usuario, senha])
    return "(() => {" + _CAMPOS + f"""
  const [onde, usuario, senha] = {dados};
  if (location.origin !== onde) return;
  const c = jbCampos(document);
  if (!c) return;
  for (const [campo, valor] of [[c.usuario, usuario], [c.senha, senha]]) {{
    if (!campo) continue;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(campo, valor);
    campo.dispatchEvent(new Event('input', {{ bubbles: true }}));
    campo.dispatchEvent(new Event('change', {{ bubbles: true }}));
  }}
}})();"""
