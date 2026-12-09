"""
jicons - ícones usados pelo JFiles e pelo JShell, escolhidos conforme o terminal.

  JICONES=nerd    glifos Nerd Font (BMP, 1 célula): o JTerm sabe desenhá-los (é o padrão dentro dele)
  JICONES=emoji   emojis coloridos (📁 📄): bons em terminais modernos, mas fora do BMP, o que
                  o Tk (JTerm) pode não desenhar ou desenhar com a largura errada
  JICONES=ascii   [D] / [F]: para o console puro (TERM=linux), que não tem fonte de emoji

Sem JICONES definido: TERM=linux -> ascii; senão -> emoji. O JTerm define JICONES=nerd para os
programas que roda, a menos que você já tenha exportado outro valor (ex.: export JICONES=ascii).
"""
import os

_CONJUNTOS = {
    #          pasta        pasta aberta  arquivo      link
    "emoji": ("📁",        "📂",         "📄",        "🔗"),
    "nerd":  ("\uf07b",    "\uf07c",     "\uf15b",    "\uf0c1"),
    "ascii": ("[D]",       "[D]",        "[F]",       "->"),
}


def _modo() -> str:
    pedido = (os.environ.get("JICONES") or "").strip().lower()
    if pedido in _CONJUNTOS:
        return pedido
    return "ascii" if os.environ.get("TERM") == "linux" else "emoji"


MODO = _modo()
PASTA, PASTA_ABERTA, ARQUIVO, LINK = _CONJUNTOS[MODO]


# Ícones por tipo de arquivo, no espírito do eza: cada extensão tem cara própria.
# Só no modo nerd os glifos mudam; emoji/ascii mantêm o conjunto simples.
_POR_EXTENSAO_NERD = {
    ".py": "\ue73c", ".js": "\ue74e", ".ts": "\ue628", ".html": "\uf13b", ".css": "\ue749",
    ".json": "\ue60b", ".md": "\uf48a", ".txt": "\uf15c", ".pdf": "\uf1c1",
    ".png": "\uf1c5", ".jpg": "\uf1c5", ".jpeg": "\uf1c5", ".gif": "\uf1c5",
    ".svg": "\uf1c5", ".webp": "\uf1c5", ".ico": "\uf1c5",
    ".mp3": "\uf1c7", ".wav": "\uf1c7", ".flac": "\uf1c7", ".ogg": "\uf1c7",
    ".mp4": "\uf1c8", ".mkv": "\uf1c8", ".webm": "\uf1c8", ".mov": "\uf1c8",
    ".zip": "\uf1c6", ".tar": "\uf1c6", ".gz": "\uf1c6", ".xz": "\uf1c6",
    ".7z": "\uf1c6", ".rar": "\uf1c6",
    ".sh": "\uf489", ".bash": "\uf489", ".zsh": "\uf489",
    ".c": "\ue61e", ".h": "\ue61e", ".cpp": "\ue61d", ".rs": "\ue7a8",
    ".go": "\ue627", ".java": "\ue738", ".lua": "\ue620",
    ".toml": "\ue615", ".yaml": "\ue615", ".yml": "\ue615", ".ini": "\ue615",
    ".conf": "\ue615", ".cfg": "\ue615", ".env": "\uf023",
    ".db": "\uf1c0", ".sqlite": "\uf1c0", ".sql": "\uf1c0",
    ".ttf": "\uf031", ".otf": "\uf031", ".woff": "\uf031", ".woff2": "\uf031",
    ".iso": "\uf0c8", ".img": "\uf0c8",
}
_POR_NOME_NERD = {
    ".gitignore": "\uf1d3", ".gitmodules": "\uf1d3", "license": "\uf0e3",
    "licence": "\uf0e3", "readme.md": "\uf48a", "makefile": "\ue615",
    "dockerfile": "\uf308", "requirements.txt": "\ue73c",
    "package.json": "\ue74e", "cargo.toml": "\ue7a8",
}
_PASTAS_NERD = {
    ".git": "\uf1d3", "downloads": "\uf019", "documents": "\uf02d",
    "pictures": "\uf03e", "music": "\uf001", "videos": "\uf03d",
    "desktop": "\uf108", "home": "\uf015", ".config": "\ue615",
    "node_modules": "\ue74e", "__pycache__": "\ue73c", "tests": "\uf0c3",
    "test": "\uf0c3", "src": "\uf121", "docs": "\uf02d",
}


def icone(nome: str, tipo: str = "f") -> str:
    """Ícone do item: tipo 'd' pasta, 'l' link, senão arquivo pela extensão/nome."""
    if MODO != "nerd":
        return PASTA if tipo == "d" else LINK if tipo == "l" else ARQUIVO
    baixo = nome.lower()
    if tipo == "d":
        return _PASTAS_NERD.get(baixo, PASTA)
    if tipo == "l":
        return LINK
    if baixo in _POR_NOME_NERD:
        return _POR_NOME_NERD[baixo]
    _, _, ext = baixo.rpartition(".")
    return _POR_EXTENSAO_NERD.get("." + ext, ARQUIVO) if ext else ARQUIVO
