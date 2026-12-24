import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jweb


def rota(texto, forcar=None):
    return jweb.rota(jweb.normalizar(texto), forcar)


class Testes(unittest.TestCase):
    def test_rotas(self):
        self.assertEqual(rota("https://lichess.org"), "web")
        self.assertEqual(rota("lichess.org"), "web")
        for local in ("file:///tmp/a.html", "/tmp/a", "./LEIAME.md", "yt:slipknot",
                      "yt slipknot", "https://youtu.be/abc"):
            self.assertEqual(rota(local), "proprio", local)
        self.assertEqual(rota("https://example.com", "proprio"), "proprio")
        self.assertEqual(rota("file:///tmp/a.html", "web"), "web")

    def test_normalizar(self):
        self.assertEqual(jweb.normalizar("lichess.org"), "https://lichess.org")
        self.assertEqual(jweb.normalizar("localhost:8000"), "http://localhost:8000")
        self.assertEqual(jweb.normalizar("abertura siciliana"),
                         "https://duckduckgo.com/?q=abertura+siciliana")

    def test_perfil(self):
        self.assertEqual(jweb.pasta_perfil(), Path.home() / ".local/share/jbrowser/webkit")

    def test_sem_dependencia(self):
        with mock.patch.dict(sys.modules, {"gi": None}):
            with self.assertRaisesRegex(jweb.FaltaDependencia, "xbps-install"):
                jweb.carregar_gtk()
            self.assertIn("xbps-install", jweb.abrir("https://lichess.org"))


if __name__ == "__main__":
    unittest.main()
