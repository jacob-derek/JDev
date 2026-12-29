"""Motion blur falso do mouse no TPC: compila e as opcoes existem."""
import os
import shutil
import subprocess
import unittest

from tests import _paths

RAIZ = _paths.RAIZ


class TestMouseBlur(unittest.TestCase):
    def test_opcoes_e_fallback_sem_xi(self):
        fonte = (RAIZ / "tpc.c").read_text()
        for nome in ("TPC_MOUSE_BLUR", "TPC_MOUSE_BLUR_INTENSIDADE", "TPC_MOUSE_BLUR_MS"):
            self.assertIn(nome, fonte)
        # sem libXi/XInput2 o efeito desliga sozinho, sem derrubar o compositor
        self.assertIn('dlopen("libXi.so.6"', fonte)
        self.assertIn("XI_RAW_MOTION", fonte)

    @unittest.skipUnless(shutil.which("gcc") and os.path.exists("/usr/include/X11/extensions/Xrender.h"),
                         "sem gcc/headers do X")
    def test_tpc_compila_sintaxe(self):
        r = subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-fsyntax-only", str(RAIZ / "tpc.c")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
