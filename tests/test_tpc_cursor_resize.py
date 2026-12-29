"""Cursor acompanha o resize do JWM (Super+botao direito), nao so o mover (Super+esquerdo)."""
import os
import shutil
import subprocess
import unittest

from tests import _paths

RAIZ = _paths.RAIZ


class TestCursorResize(unittest.TestCase):
    def test_qualquer_botao_conta_como_arrasto(self):
        fonte = (RAIZ / "tpc.c").read_text()
        # resize no JWM e Super+direito (Button3): so olhar Button1 congelava o cursor
        self.assertIn("Button1Mask | Button2Mask | Button3Mask", fonte)
        self.assertIn("Button4Mask | Button5Mask", fonte)
        self.assertNotIn("int apertado = (mascara & Button1Mask) != 0;", fonte)

    def test_vigia_descobre_aperto_sem_evento_bruto(self):
        fonte = (RAIZ / "tpc.c").read_text()
        # se o evento bruto do aperto se perder no grab, polling de 100 ms descobre
        self.assertIn("cursor_proprio && agora - mouse_amostra_t >= 0.1", fonte)
        self.assertIn("else if (cursor_proprio) espera = 0.1;", fonte)
        # arrastando, continua na grade rapida do cursor
        self.assertIn("else if (cursor_arrastando()) espera = quadro_cursor_s;", fonte)

    def test_fofo_e_lichess_intactos(self):
        fonte = (RAIZ / "tpc.c").read_text()
        self.assertIn('{"none", FORMA_SETA}', fonte)
        self.assertIn("somar_dano(x - 28, y - 28, 56, 56)", fonte)

    @unittest.skipUnless(shutil.which("gcc") and os.path.exists("/usr/include/X11/extensions/Xrender.h"),
                         "sem gcc/headers do X")
    def test_tpc_compila_sintaxe(self):
        r = subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-fsyntax-only", str(RAIZ / "tpc.c")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
