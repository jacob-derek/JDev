import json
import unittest

import extras


class Extras(unittest.TestCase):
    def test_acoes_pedem_token(self):
        cfg = dict(extras.PADRAO)
        base = "jbrowser://config?k=bloqueador&v=0&t="
        self.assertIsNone(extras.aplicar_acao(base + "errado", cfg, "abc"))
        self.assertTrue(cfg["bloqueador"])
        self.assertEqual(extras.aplicar_acao(base + "abc", cfg, "abc"), "mudou")
        self.assertFalse(cfg["bloqueador"])

    def test_regras_e_suspensao(self):
        self.assertTrue(all(r["trigger"]["load-type"] == ["third-party"] for r in json.loads(extras.regras())))
        ok = lambda url="https://a.com", ativa=False: extras.pode_suspender(3600, 30, url, ativa, False, False)
        self.assertTrue(ok())
        self.assertFalse(ok(ativa=True))
        self.assertFalse(ok("https://www.chess.com/play"))


if __name__ == "__main__":
    unittest.main()
