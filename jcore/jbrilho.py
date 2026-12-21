"""jbrilho - brilho dos monitores pelo xrandr (por saída), sem dependências.

Funciona em qualquer monitor (VGA, HDMI, DP) porque mexe no gama da saída, não no painel: serve
para PC de mesa, onde não existe /sys/class/backlight. O valor de cada saída fica gravado em
~/.config/jdev/brilho.json e é reaplicado no começo da sessão (`python3 jcore/jbrilho.py restaurar`).

Brilho em porcentagem: 100 = normal, mínimo MINIMO (abaixo disso a tela some e o usuário se perde).
Uso: python3 jcore/jbrilho.py [valor|+n|-n] [saida]
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

MINIMO, MAXIMO, PASSO = 20, 100, 10

_RE_SAIDA = re.compile(r"^(\S+) connected\b(.*)$")
_RE_GEOM = re.compile(r"\b\d+x\d+\+\d+\+\d+\b")
_RE_BRILHO = re.compile(r"^\s+Brightness:\s*([0-9]*\.?[0-9]+)\s*$")
_RE_NOME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


@dataclass
class Saida:
    nome: str
    brilho: int          # porcentagem (100 = normal)
    primaria: bool = False


def _limitar(valor) -> int:
    return max(MINIMO, min(MAXIMO, int(round(valor))))


def interpretar_saidas(texto: str) -> list[Saida]:
    """Lê a saída de `xrandr --verbose`: só as saídas ligadas (com geometria) e seu brilho."""
    saidas: list[Saida] = []
    atual: Saida | None = None
    for linha in texto.splitlines():
        m = _RE_SAIDA.match(linha)
        if m:
            resto = m.group(2)
            if _RE_GEOM.search(resto):
                atual = Saida(m.group(1), 100, "primary" in resto.split())
                saidas.append(atual)
            else:
                atual = None
            continue
        if atual is not None:
            b = _RE_BRILHO.match(linha)
            if b:
                try:
                    atual.brilho = max(0, min(200, int(round(float(b.group(1)) * 100))))
                except ValueError:
                    pass
                atual = None
    return saidas


def listar() -> list[Saida]:
    try:
        r = subprocess.run(["xrandr", "--verbose"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return []
    return interpretar_saidas(r.stdout) if r.returncode == 0 else []


def interpretar_valor(texto: str, atual: int) -> int | None:
    """'70', '70%', '0.7', '+10', '-10' (relativo ao atual), 'max', 'min'. None se for inválido."""
    t = (texto or "").strip().lower().rstrip("%")
    if t in ("max", "maximo", "máximo"):
        return MAXIMO
    if t in ("min", "minimo", "mínimo"):
        return MINIMO
    try:
        if t[:1] in "+-" and len(t) > 1:
            return _limitar(atual + float(t))
        v = float(t)
    except ValueError:
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    if "." in t and v <= 1:
        v *= 100
    return _limitar(v)


def definir(nome: str, valor) -> bool:
    """Aplica o brilho (em %) à saída. True se o xrandr aceitou."""
    if not _RE_NOME.match(nome or ""):
        return False
    v = _limitar(valor)
    try:
        r = subprocess.run(["xrandr", "--output", nome, "--brightness", f"{v / 100:.2f}"],
                           capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


# ── persistência ──────────────────────────────────────────────────────────────────
def _arquivo() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "jdev" / "brilho.json"


def carregar() -> dict[str, int]:
    try:
        dados = json.loads(_arquivo().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(dados, dict):
        return {}
    return {k: _limitar(v) for k, v in dados.items()
            if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)}


def gravar(nome: str, valor) -> bool:
    dados = carregar()
    dados[nome] = _limitar(valor)
    arq = _arquivo()
    try:
        arq.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=arq.parent, prefix=".brilho.")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dados, f)
        os.replace(tmp, arq)
    except OSError:
        return False
    return True


def aplicar(nome: str, valor) -> bool:
    """Define e grava (só grava se o xrandr aceitou)."""
    return definir(nome, valor) and gravar(nome, valor)


def restaurar() -> int:
    """Reaplica o brilho gravado às saídas ligadas. Devolve quantas foram ajustadas."""
    salvo = carregar()
    n = 0
    for s in listar():
        if s.nome in salvo and salvo[s.nome] != s.brilho and definir(s.nome, salvo[s.nome]):
            n += 1
    return n


def principal(argv: list[str]) -> int:
    if argv[:1] == ["restaurar"]:
        restaurar()
        return 0
    saidas = listar()
    if not saidas:
        print("jbrilho: nenhum monitor ligado (ou xrandr indisponível)", file=sys.stderr)
        return 1
    if not argv:
        for s in saidas:
            print(f"{s.nome}: {s.brilho}%")
        return 0
    alvo = next((s for s in saidas if len(argv) > 1 and s.nome == argv[1]), None) \
        or (None if len(argv) > 1 else next((s for s in saidas if s.primaria), saidas[0]))
    if alvo is None:
        print(f"jbrilho: saída desconhecida: {argv[1]}", file=sys.stderr)
        return 1
    v = interpretar_valor(argv[0], alvo.brilho)
    if v is None:
        print(f"jbrilho: valor inválido: {argv[0]}", file=sys.stderr)
        return 1
    if not aplicar(alvo.nome, v):
        print("jbrilho: o xrandr recusou", file=sys.stderr)
        return 1
    print(f"{alvo.nome}: {v}%")
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
