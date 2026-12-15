"""jprotege - trava de segurança do JFiles para apagar (só biblioteca padrão, testada em tests/).

eh_protegido(p, base): True se apagar `p` seria desastroso: a raiz, as pastas de primeiro nível (/etc, /usr,
/home...), a home, a pasta que o JFiles está mostrando, o diretório atual e qualquer pasta que contenha esses.
Atalho simbólico não conta: apagar o link não toca no alvo. Na dúvida (erro ao resolver), protege.
medir(lista, limite_s): (bytes, itens, completo) com limite de tempo, para a confirmação de apagar mostrar o tamanho.
"""
from __future__ import annotations

import os
import time
from pathlib import Path


def eh_protegido(p, base=None) -> bool:
    try:
        p = Path(p)
        if p.is_symlink():
            return False
        r = p.resolve()
        topo = Path(r.anchor)
        if r == topo or r.parent == topo:
            return True
        casa = Path.home().resolve()
        if r == casa or r in casa.parents:
            return True
        for ref in (base, Path.cwd()):
            if ref is None:
                continue
            ref = Path(ref).resolve()
            if r == ref or r in ref.parents:
                return True
        return False
    except (OSError, RuntimeError):
        return True


def medir(lista, limite_s: float = 1.0):
    """(bytes, itens, completo). `completo` é False se o limite de tempo estourou (valores são "pelo menos")."""
    fim = time.monotonic() + limite_s
    total = itens = 0
    for p in lista:
        p = Path(p)
        try:
            if p.is_symlink() or not p.is_dir():
                total += p.lstat().st_size
                itens += 1
                continue
        except OSError:
            continue
        for raiz, dirs, arqs in os.walk(p, followlinks=False):
            for nome in dirs + arqs:
                itens += 1
                try:
                    total += os.lstat(os.path.join(raiz, nome)).st_size
                except OSError:
                    pass
            if time.monotonic() > fim:
                return total, itens, False
    return total, itens, True
