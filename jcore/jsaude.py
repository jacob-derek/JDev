"""Saúde do PC para a gatinha: temperatura da CPU, RAM e disco. Sem Tk."""
from __future__ import annotations

import glob
import os

# (liga, desliga): a folga evita a gata piscando entre um estado e outro
LIMITES = {"quente": (80, 75), "agitada": (80, 75), "gorda": (85, 83)}


def temperatura(base: str = "/sys/class/hwmon") -> float | None:
    """Maior leitura do coretemp/k10temp (o acpitz mede a placa, não a CPU)."""
    lidas = []
    for pasta in glob.glob(f"{base}/hwmon*"):
        try:
            with open(f"{pasta}/name") as arq:
                if arq.read().strip() not in ("coretemp", "k10temp", "zenpower"):
                    continue
            for nome in glob.glob(f"{pasta}/temp*_input"):
                with open(nome) as arq:
                    lidas.append(int(arq.read()) / 1000)
        except (OSError, ValueError):
            pass
    return max(lidas, default=None)


def ram(caminho: str = "/proc/meminfo") -> float | None:
    try:
        with open(caminho) as arq:
            v = {linha.split(":")[0]: int(linha.split()[1]) for linha in arq}
        return 100 * (1 - v["MemAvailable"] / v["MemTotal"])
    except (OSError, ValueError, KeyError, IndexError, ZeroDivisionError):
        return None


def disco(caminho: str | None = None) -> float | None:
    """Uso do disco onde fica a home, como o `df` mostra."""
    try:
        s = os.statvfs(caminho or os.path.expanduser("~"))
        usado = s.f_blocks - s.f_bfree
        return 100 * usado / (usado + s.f_bavail)
    except (OSError, ZeroDivisionError):
        return None


def atualizar(gato, leituras: dict | None = None) -> None:
    leituras = leituras or {"quente": temperatura(), "agitada": ram(), "gorda": disco()}
    for nome, valor in leituras.items():
        liga, desliga = LIMITES[nome]
        if valor is not None:
            setattr(gato, nome, valor >= (desliga if getattr(gato, nome) else liga))
