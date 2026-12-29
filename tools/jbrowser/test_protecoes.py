import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import jweb


class Protecoes(unittest.TestCase):
    def test_nome_e_origem(self):
        self.assertEqual(jweb.nome_seguro("../../.bashrc"), "bashrc")
        self.assertEqual(jweb.nome_seguro("foto\u202egpj.exe"), "fotogpj.exe")
        self.assertLessEqual(len(jweb.nome_seguro("é" * 500 + ".pdf").encode()), 212)
        self.assertEqual(jweb.origem_sem_segredo("https://u:s@a.com/f.zip?token=x#y"),
                         "https://a.com/f.zip")
        self.assertEqual(jweb.origem_sem_segredo("data:text/plain,segredo"), "data:")

    def test_abrir_e_destino(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ok, script, app = d / "a.pdf", d / "b.txt", d / "c.desktop"
            ok.write_bytes(b"%PDF")
            script.write_text("#!/bin/sh\n")
            app.write_text("[Desktop Entry]")
            self.assertEqual([jweb.pode_abrir(p) for p in (ok, script, app)], [True, False, False])
            os.chmod(ok, 0o755)
            self.assertFalse(jweb.pode_abrir(ok))
            self.assertEqual(jweb.destino_livre(d, "z.bin", {str(d / "z.bin")}).name, "z (1).bin")

    def test_popups(self):
        limite = jweb.LimitePopups()
        self.assertEqual([limite.permitir("a", False, 0) for _ in range(4)], [True, True, True, False])
        self.assertTrue(limite.permitir("a", True, 0))
        self.assertTrue(limite.permitir("a", False, 11))

    def test_cookies_e_sandbox(self):
        with tempfile.TemporaryDirectory() as d:
            arq = Path(d) / "p"
            self.assertEqual(jweb.politica_cookies_salva({}, arq), "ALWAYS")
            jweb.salvar_politica_cookies("NO_THIRD_PARTY", arq)
            self.assertEqual(jweb.politica_cookies_salva({}, arq), "NO_THIRD_PARTY")
            self.assertEqual(jweb.politica_cookies_salva({"JBROWSER_COOKIES": "terceiros"}, arq), "ALWAYS")
        roda = lambda *a, **k: SimpleNamespace(returncode=0)
        self.assertTrue(jweb.usar_sandbox({}, lambda n: n, roda))
        self.assertFalse(jweb.usar_sandbox({"JBROWSER_SANDBOX": "0"}, lambda n: n, roda))
        self.assertFalse(jweb.usar_sandbox({}, lambda n: None, roda))


if __name__ == "__main__":
    unittest.main()
