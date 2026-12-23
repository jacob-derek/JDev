"""jalbuns - playlists/albuns do YouTube e a biblioteca salva do JPlayer (sem tela).

Guarda so metadados em $XDG_DATA_HOME/jplayer/albuns.json; o audio nunca e baixado.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

MAX_FAIXAS = 200
ID_RE = re.compile(r"[A-Za-z0-9_-]{6,64}")
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


def link_youtube(texto):
    """Link do YouTube normalizado, ou None se o texto for uma busca comum."""
    texto = texto.strip()
    if " " in texto:
        return None
    if "://" not in texto:
        texto = "https://" + texto
    try:
        u = urlparse(texto)
        host = (u.hostname or "").lower()
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or host not in HOSTS or u.path in ("", "/"):
        return None
    lista = parse_qs(u.query).get("list", [""])[0]
    # "Mix" (RD...) so existe junto do video; as outras listas abrem pela pagina da playlist
    if ID_RE.fullmatch(lista) and not lista.startswith("RD"):
        return f"https://www.youtube.com/playlist?list={lista}"
    return texto


def _artista(e):
    nome = e.get("channel") or e.get("uploader") or ""
    return nome.removesuffix(" - Topic")


def interpretar(dados, url):
    """JSON do yt-dlp (playlist ou video unico) -> album."""
    entradas = dados.get("entries") if "entries" in dados else [dados]
    faixas = []
    for e in entradas or []:
        if not e or not ID_RE.fullmatch(str(e.get("id") or "")):
            continue
        titulo = e.get("title") or e["id"]
        if titulo in ("[Private video]", "[Deleted video]"):
            continue
        faixas.append({"id": e["id"], "titulo": titulo, "artista": _artista(e),
                       "duracao": float(e.get("duration") or 0)})
    if not faixas:
        raise RuntimeError("nenhuma faixa disponivel nesse link")
    titulo = (dados.get("title") or faixas[0]["titulo"]).removeprefix("Album - ")
    artistas = {f["artista"] for f in faixas}
    artista = artistas.pop() if len(artistas) == 1 else "varios artistas"
    return {"id": str(dados.get("id") or faixas[0]["id"]), "titulo": titulo, "artista": artista,
            "url": url, "faixas": faixas}


def ler_link(url):
    """Le os metadados com yt-dlp (nada e baixado)."""
    if not shutil.which("yt-dlp"):
        raise RuntimeError("yt-dlp nao encontrado: sudo xbps-install -S yt-dlp")
    cmd = ["yt-dlp", "--flat-playlist", "--no-warnings", "--playlist-end", str(MAX_FAIXAS), "-J", "--", url]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if r.returncode != 0:
        erro = (r.stderr or "").strip().splitlines()
        raise RuntimeError(erro[-1][:120] if erro else "yt-dlp falhou")
    return interpretar(json.loads(r.stdout), url)


def _pasta(variavel, padrao):
    return Path(os.environ.get(variavel) or Path.home() / padrao) / "jplayer"


def pasta_capas():
    return _pasta("XDG_CACHE_HOME", ".cache") / "capas"


def _gravar(caminho, dados):
    """Grava de forma atomica: queda no meio nunca deixa arquivo pela metade."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=caminho.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(dados)
        os.replace(tmp, caminho)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def capa(video_id, baixar):
    """Miniatura do video, guardada em cache. `baixar(url)` devolve bytes ou None."""
    if not ID_RE.fullmatch(video_id):
        return None
    arquivo = pasta_capas() / f"{video_id}.jpg"
    try:
        return arquivo.read_bytes()
    except OSError:
        pass
    dados = baixar(f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg")
    if dados:
        try:
            _gravar(arquivo, dados)
        except OSError:
            pass
    return dados


class Biblioteca:
    def __init__(self, arquivo=None):
        self.arquivo = Path(arquivo) if arquivo else _pasta("XDG_DATA_HOME", ".local/share") / "albuns.json"
        self.albuns = []
        self.erro = ""       # arquivo ilegivel: nao grava por cima
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
            self.albuns = [a for a in dados["albuns"]
                           if all(k in a for k in ("id", "titulo", "artista", "url")) and a.get("faixas")]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self.erro = f"nao consegui ler {self.arquivo}; arquivo mantido como esta"

    def _salvar(self):
        if self.erro:
            raise RuntimeError(self.erro)
        texto = json.dumps({"versao": 1, "albuns": self.albuns}, ensure_ascii=False, indent=1)
        _gravar(self.arquivo, texto.encode("utf-8"))

    def guardar(self, album):
        """Adiciona, ou atualiza o de mesmo id sem mudar a posicao. True se era novo."""
        antes = list(self.albuns)
        i = next((i for i, a in enumerate(self.albuns) if a["id"] == album["id"]), None)
        if i is None:
            self.albuns.append(album)
        else:
            self.albuns[i] = album
        try:
            self._salvar()
        except Exception:
            self.albuns = antes
            raise
        return i is None

    def remover(self, album_id):
        antes = list(self.albuns)
        self.albuns = [a for a in self.albuns if a["id"] != album_id]
        try:
            self._salvar()
        except Exception:
            self.albuns = antes
            raise
