"""Cursor proprio do TPC: opt-in, fallback seguro e opcoes existem."""
import os
import shutil
import subprocess
import unittest

from tests import _paths

RAIZ = _paths.RAIZ


class TestCursorProprio(unittest.TestCase):
    def test_opt_in_e_fallback(self):
        fonte = (RAIZ / "tpc.c").read_text()
        for nome in ("TPC_CURSOR_PROPRIO", "TPC_CURSOR_COR", "TPC_CURSOR_HZ"):
            self.assertIn(nome, fonte)
        # padrao desligado: ninguem perde o cursor do X sem pedir
        self.assertIn("static int cursor_proprio = 0;", fonte)
        # oculta pelo XFixes (por cliente: se o TPC cai, o servidor desfaz)
        self.assertIn("XFixesHideCursor(d, raiz)", fonte)
        self.assertIn("XFixesShowCursor(d, raiz)", fonte)
        # sem XInput2/libXi ou sem XFixes >= 4, nunca oculta
        self.assertIn("cursor_proprio = 0; return;", fonte)
        self.assertIn("fmaj < 4", fonte)
        # sair limpo mostra o cursor de volta
        self.assertIn("sigaction(SIGTERM", fonte)

    @unittest.skipUnless(shutil.which("gcc") and os.path.exists("/usr/include/X11/extensions/Xrender.h"),
                         "sem gcc/headers do X")
    def test_tpc_compila_sintaxe(self):
        r = subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-fsyntax-only", str(RAIZ / "tpc.c")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
