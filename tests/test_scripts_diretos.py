"""Scripts rodados direto: jwall, jterm_diag e jrelogio sem display."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def tem(*modulos):
    return all(importlib.util.find_spec(m) for m in modulos)


def rodar(script, cwd=RAIZ):
    with tempfile.TemporaryDirectory() as casa:       # não lê o tema/wallpaper nem grava cache do usuário
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "PYTHONPATH", "JWM_WALLPAPER", "JTHEME")}
        env.update(HOME=casa, XDG_CONFIG_HOME=casa, XDG_CACHE_HOME=casa)
        return subprocess.run([sys.executable, script], cwd=cwd, env=env, capture_output=True, text=True, timeout=60)


class TestScriptsDiretos(unittest.TestCase):
    def test_jwall_da_raiz_e_de_dentro_do_jcore(self):
        for script, cwd in (("jcore/jwall.py", RAIZ), ("jwall.py", RAIZ / "jcore")):
            r = rodar(script, cwd)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("imagem:", r.stdout)

    @unittest.skipUnless(tem("tkinter"), "sem tkinter")
    def test_jrelogio_sem_display(self):
        r = rodar("tools/jrelogio.py")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("sem interface gráfica", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    @unittest.skipUnless(tem("PIL"), "sem Pillow")
    def test_jterm_diag_sem_display(self):
        r = rodar("jterm_diag.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("fonte do glifo", r.stdout)


if __name__ == "__main__":
    unittest.main()
