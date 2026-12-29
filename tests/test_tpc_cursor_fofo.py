"""Cursor fofo que nunca some (Lichess) e acompanha o grab de mover/redimensionar."""
import os
import shutil
import subprocess
import unittest

from tests import _paths

RAIZ = _paths.RAIZ


class TestCursorFofo(unittest.TestCase):
    def test_nunca_some(self):
        fonte = (RAIZ / "tpc.c").read_text()
        # padrao: cursor sem nome conhecido vira a nossa seta, nao devolve o nativo
        # (app com cursor invisivel, tipo o Lichess, fazia o mouse sumir)
        self.assertIn("static int cursor_desconhecido_nativo = 0;", fonte)
        self.assertIn('strcmp(getenv("TPC_CURSOR_DESCONHECIDO"), "nativo") == 0', fonte)
        # nome explicito de cursor invisivel tambem vira seta
        self.assertIn('{"none", FORMA_SETA}', fonte)
        self.assertIn('{"blank", FORMA_SETA}', fonte)

    def test_acompanha_grab(self):
        fonte = (RAIZ / "tpc.c").read_text()
        # durante grab o evento bruto pode nao chegar: posicao consultada direto
        self.assertIn("static int cursor_arrastando(void)", fonte)
        self.assertIn("cursor_pressionado || cursor_forma == FORMA_MOVER", fonte)
        self.assertIn("cursor_forma >= FORMA_REDIM_H && cursor_forma <= FORMA_DIAG2", fonte)
        self.assertIn("int forcada = cursor_arrastando()", fonte)
        # o laco acorda sozinho no grab, mesmo sem dano na tela
        self.assertIn("else if (cursor_arrastando()) espera = quadro_cursor_s;", fonte)
        self.assertIn("cursor_anim_rapido || cursor_arrastando()", fonte)

    def test_formas_fofas(self):
        fonte = (RAIZ / "tpc.c").read_text()
        # seta gorda e redonda, no tamanho da maozinha de link
        self.assertIn("{{4,2},{4,27},{11,20},{15,30},{20,28},{16,18},{26,18}}", fonte)
        self.assertIn("{4, 2}, {13, 4}", fonte)  # hotspot na ponta da seta nova
        # caixa de pintura maior: forma fofa nao corta na borda
        self.assertIn("somar_dano(x - 28, y - 28, 56, 56)", fonte)
        self.assertIn("mouse_x - 28, mouse_y - 28, 56, 56", fonte)

    @unittest.skipUnless(shutil.which("gcc") and os.path.exists("/usr/include/X11/extensions/Xrender.h"),
                         "sem gcc/headers do X")
    def test_tpc_compila_sintaxe(self):
        r = subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-fsyntax-only", str(RAIZ / "tpc.c")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
