import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import senhas
from abas import Abas


class TestAbas(unittest.TestCase):
    def test_abrir_fechar_trocar(self):
        a = Abas()
        for x in "abc":
            a.abrir(x)
        a.ciclar(1)
        self.assertEqual(a.ativa, "a")
        a.ciclar(-1)
        self.assertEqual(a.ativa, "c")
        a.ir(8)
        self.assertEqual(a.ativa, "c")
        a.ir(1)
        a.fechar("a")
        self.assertEqual(a.ativa, "b")
        a.fechar("b")
        self.assertEqual(a.ativa, "c")
        self.assertFalse(a.fechar("c"))
        self.assertIsNone(a.ativa)


class TestSenhas(unittest.TestCase):
    def test_origem(self):
        base = senhas.origem("https://exemplo.test/login?x=1")
        self.assertEqual(base, "https://exemplo.test")
        self.assertEqual(senhas.origem("https://EXEMPLO.test:443/outra"), base)
        for outra in ("https://sub.exemplo.test", "https://exemplo.test:8443"):
            self.assertNotEqual(senhas.origem(outra), base)
        for recusada in ("http://exemplo.test", "file:///tmp/a.html", "", None, "https://x:abc"):
            self.assertIsNone(senhas.origem(recusada))
        self.assertEqual(senhas.origem("http://localhost:8000/x"), "http://localhost:8000")

    def test_oferecer(self):
        self.assertTrue(senhas.pode_oferecer("https://exemplo.test", "fulano", "senha-falsa"))
        self.assertFalse(senhas.pode_oferecer("https://exemplo.test", "", "senha-falsa"))
        self.assertFalse(senhas.pode_oferecer("https://exemplo.test", "fulano", ""))
        self.assertFalse(senhas.pode_oferecer("http://exemplo.test", "fulano", "senha-falsa"))
        # Google/YouTube mantem sessao por cookie: nunca oferecer salvar senha
        for url in ("https://accounts.google.com", "https://www.youtube.com",
                    "https://music.youtube.com", "https://youtu.be"):
            self.assertFalse(senhas.pode_oferecer(url, "fulano", "senha-falsa"), url)
            self.assertTrue(senhas.sessao_sem_senha(url), url)
        self.assertFalse(senhas.sessao_sem_senha("https://google.com.evil.test"))

    def test_sem_cofre(self):
        with mock.patch.dict(sys.modules, {"gi": None}), mock.patch("builtins.open") as abrir:
            with self.assertRaisesRegex(senhas.CofreIndisponivel, "xbps-query"):
                senhas.Cofre().salvar("https://exemplo.test", "fulano", "senha-falsa")
            abrir.assert_not_called()


if __name__ == "__main__":
    unittest.main()
