import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jcore.jbye as b


class T(unittest.TestCase):
    def test_blocos_cobrem_tudo(self):
        for w, h in ((1920, 1080), (1366, 768), (100, 50)):
            bl = b.blocos(w, h)
            self.assertEqual(sum(bw * bh for _x, _y, bw, bh in bl), w * h)
            self.assertEqual(len(set(bl)), len(bl))
            self.assertTrue(all(x + bw <= w and y + bh <= h for x, y, bw, bh in bl))

    def test_fatias(self):
        bl = b.blocos(1920, 1080)
        f = b.fatias(bl, 27)
        self.assertEqual(sum(len(p) for p in f), len(bl))
        self.assertLessEqual(len(f), 28)

    def test_sprites_inteiros_e_com_cor(self):
        for nome, sprite in b.BICHOS.items():
            self.assertEqual(len(sprite), 15, nome)
            for linha in sprite:
                self.assertEqual(len(linha), 16, (nome, linha))
                for ch in linha:
                    if ch != ".":
                        self.assertIn(ch, b.CORES, (nome, ch))

    def test_gatinha_e_a_da_jbar(self):
        import jcore.jcatsprite as jcatsprite
        traducao = str.maketrans({"G": "g", "K": "k", "M": "m", "C": "c", "W": "w",
                                  "F": "f", "Y": "y", "N": "n", "P": "d", "Z": "."})
        esperado = ["." * 16] * 3 + [linha.translate(traducao)
                                     for linha in jcatsprite.GATINHA_DORME_A]
        self.assertEqual(b.BICHOS["gatinha"], esperado)
        usadas = {ch for linha in jcatsprite.GATINHA_DORME_A for ch in linha} - {".", "Z"}
        for letra in usadas:
            chave = letra.translate(traducao)
            self.assertEqual(b.CORES[chave], jcatsprite.CORES_GATINHA[letra], letra)

    def test_fonte_completa(self):
        for txt in ("BOA NOITE", "ATE LOGO", "SAIR", "REINICIAR", "DESLIGAR", "CANCELAR", "ENCERRANDO...",
                    "REINICIANDO...", "DESLIGANDO...", "NAO FOI POSSIVEL"):
            for c in txt:
                self.assertIn(c, b.FONTE, f"{c!r} em {txt!r}")
        for c, g in b.FONTE.items():
            self.assertEqual(len(g), 7)
            self.assertEqual(len({len(r) for r in g}), 1, c)

    def test_layout_e_hit(self):
        lay = b.layout(0, 0, 1920, 1080, 8)
        self.assertEqual([n for n, *_ in lay["botoes"]], b.OPCOES)
        for i, (_n, x, y, w, h) in enumerate(lay["botoes"]):
            self.assertEqual(b.opcao_em(lay["botoes"], x + w // 2, y + h // 2), i)
            self.assertTrue(0 <= x and x + w <= 1920 and 0 <= y and y + h <= 1080)
        self.assertIsNone(b.opcao_em(lay["botoes"], 5, 5))

    def test_teclas(self):
        self.assertEqual(b.tecla(0xff51), ("mover", -1))
        self.assertEqual(b.tecla(0xff53), ("mover", 1))
        self.assertEqual(b.tecla(0xff0d), ("ok",))
        self.assertEqual(b.tecla(0xff1b), ("cancelar",))
        self.assertEqual(b.tecla(ord("c")), ("ir", 3))
        self.assertEqual(b.tecla(ord("S")), ("ir", 0))
        self.assertIsNone(b.tecla(ord("x")))
        self.assertEqual(b.mover(0, -1), 3)

    def test_comandos_e_pid(self):
        self.assertEqual(b.comandos("reboot", {})[0], ["loginctl", "reboot"])
        self.assertEqual(b.comandos("poweroff", {"JBYE_POWEROFF_CMD": "doas poweroff"}), [["doas", "poweroff"]])
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            with open(p, "w") as f:
                json.dump({"pid": os.getpid()}, f)
            self.assertEqual(b.pid_do_jwm(p), os.getpid())
            with open(p, "w") as f:
                json.dump({"pid": 999999}, f)
            self.assertIsNone(b.pid_do_jwm(p))
            self.assertIsNone(b.pid_do_jwm(os.path.join(d, "nada.json")))

    def test_teste_nao_executa(self):
        self.assertTrue(b.executar("SAIR", True))
        self.assertTrue(b.executar("REINICIAR", True))

    def test_cores_acompanham_o_jtheme(self):
        from types import SimpleNamespace
        tema = SimpleNamespace(DESK_BG="#101010", PILL_BG="#202020", FOCUS="#ff0000",
                               ON_ACCENT="#ffffff", FG="#eeeeee", DIM="#888888", CYAN="#00ffff")
        cores = b.cores_do_tema(tema)
        self.assertEqual(cores["bg"], "#101010")
        self.assertEqual(cores["caixa"], "#202020")
        self.assertEqual(cores["sel"], "#ff0000")
        self.assertEqual(cores["sel_texto"], "#ffffff")
        self.assertEqual(cores["texto"], "#eeeeee")
        self.assertEqual(cores["fraco"], "#888888")
        self.assertEqual(cores["zz"], "#00ffff")
        # o desenho nao e tema: bichinhos e lua mantem as cores proprias
        self.assertEqual(cores["lua"], b.CORES["lua"])
        self.assertEqual(cores["M"], b.CORES["M"])

    def test_cores_com_tema_quebrado_usa_a_base(self):
        from types import SimpleNamespace
        cores = b.cores_do_tema(SimpleNamespace(DESK_BG="vermelho", FOCUS=None))
        self.assertEqual(cores["bg"], b.CORES["bg"])
        self.assertEqual(cores["sel"], b.CORES["sel"])

    def test_saudacao(self):
        self.assertEqual(b.saudacao(22), "BOA NOITE")
        self.assertEqual(b.saudacao(14), "ATE LOGO")


if __name__ == "__main__":
    unittest.main()
