"""Cursor proprio animado e com formas por contexto: nomes, animacao e fallback."""
import os
import shutil
import subprocess
import unittest

from tests import _paths

RAIZ = _paths.RAIZ


class TestCursorFormas(unittest.TestCase):
    def test_formas_e_animacao(self):
        fonte = (RAIZ / "tpc.c").read_text()
        for nome in ("TPC_CURSOR_FORMAS", "TPC_CURSOR_ANIM", "TPC_CURSOR_DESCONHECIDO"):
            self.assertIn(nome, fonte)
        # forma lida do nome do cursor via XFixes (evento + consulta inicial)
        self.assertIn("XFixesSelectCursorInput(d, raiz, XFixesDisplayCursorNotifyMask)", fonte)
        self.assertIn("XFixesGetCursorImage(d)", fonte)
        self.assertIn("xfixes_evento + 1", fonte)
        # contextos que o Jacob pediu: link, texto, pegar/pegando, selecionar/resize
        for nome in ('"hand2"', '"pointer"', '"xterm"', '"text"', '"grab"', '"grabbing"',
                     '"ew-resize"', '"ns-resize"', '"nwse-resize"', '"nesw-resize"',
                     '"wait"', '"progress"', '"not-allowed"', '"help"', '"crosshair"'):
            self.assertIn(nome, fonte)
        # pegar apertado vira pegando; clique esmaga; velocidade inclina
        self.assertIn("FORMA_PEGAR && cursor_pressionado", fonte)
        self.assertIn("XI_RAW_BUTTON_PRESS", fonte)
        self.assertIn("cursor_vel_x", fonte)
        # cursor sem nome conhecido: devolve o do X em vez de fingir seta
        self.assertIn("FORMA_DESCONHECIDA && cursor_oculto", fonte)
        self.assertIn("XFixesShowCursor(d, raiz)", fonte)
        # continua opt-in e desligavel
        self.assertIn("static int cursor_proprio = 0;", fonte)

    @unittest.skipUnless(shutil.which("gcc") and os.path.exists("/usr/include/X11/extensions/Xrender.h"),
                         "sem gcc/headers do X")
    def test_tpc_compila_sintaxe(self):
        r = subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-fsyntax-only", str(RAIZ / "tpc.c")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
