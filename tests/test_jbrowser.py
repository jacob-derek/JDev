"""Traz para a suíte os testes que moram em tools/jbrowser (lá eles também rodam na mão)."""
import unittest
from pathlib import Path

PASTA = Path(__file__).resolve().parent.parent / "tools" / "jbrowser"


def load_tests(loader, tests, pattern):
    # Loader novo: descobrir com outra raiz no mesmo loader atrapalharia o resto da suíte.
    tests.addTests(unittest.TestLoader().discover(str(PASTA), top_level_dir=str(PASTA)))
    return tests
