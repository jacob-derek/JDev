import os
import random
import sys
from unittest import mock
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jcore.jbirds as j


class T(unittest.TestCase):
    def test_sprites(self):
        for f in j.ASAS:
            self.assertEqual(len(f), j.ALT)
            self.assertTrue(all(len(r) == j.LARG for r in f))
            self.assertTrue(any("B" in r for r in f))

    def test_alpha(self):
        self.assertEqual(j.alpha_cortina(0), 1.0)
        self.assertEqual(j.alpha_cortina(j.FADE_FIM + 1), 0.0)
        v = [j.alpha_cortina(t / 10) for t in range(60)]
        self.assertTrue(all(a >= b for a, b in zip(v, v[1:], strict=False)))

    def test_bando(self):
        area = (0, 0, 1920, 1080)
        aves = j.bando(random.Random(1), area, 7)
        self.assertEqual(len(aves), 7)
        for a in aves:
            self.assertIsNone(a.pos(a.atraso - 0.1))
            self.assertLess(a.pos(a.atraso)[0], 0)
            self.assertIn(a.quadro(1.3), (0, 1, 2))
        self.assertTrue(any(a.saiu(6, area) for a in aves))

    def test_blocos_cobrem_tela(self):
        b = j.blocos(1366, 768)
        self.assertEqual(sum(w * h for _, _, w, h in b), 1366 * 768)
        self.assertEqual(len(set(b)), len(b))

    def test_retangulos_ave(self):
        area = (0, 0, 1920, 1080)
        a = j.bando(random.Random(2), area, 3)[0]
        t = a.atraso + 2.0
        rs = j.retangulos_ave(a, t, area, 1920, 1080)
        self.assertTrue(rs)
        for x, y, w, h in rs:
            self.assertTrue(0 <= x and 0 <= y and w > 0 and h > 0 and x + w <= 1920 and y + h <= 1080)
        self.assertEqual(j.retangulos_ave(a, a.atraso - 0.5, area, 1920, 1080), [])

    def test_passaram(self):
        area = (0, 0, 1920, 1080)
        aves = [(a, area, 0.0) for a in j.bando(random.Random(3), area, 5)]
        for a, _, _ in aves:
            a.periodo = 0.0
        self.assertFalse(j.passaram(aves, 0.5))
        self.assertTrue(j.passaram(aves, 30.0))

    def test_intro_so_na_abertura(self):
        # Recarga de tema usa a mesma cortina/bando, mas não repete a intro.
        os.environ["JBIRDS"] = "1"
        with mock.patch.object(j, "rodar") as rodar:
            self.assertEqual(j.main(["--recarga"]), 0)
            rodar.assert_called_once_with(sem_ui=False, abertura=False)
        with mock.patch.object(j, "rodar") as rodar:
            self.assertEqual(j.main([]), 0)
            rodar.assert_called_once_with(sem_ui=False, abertura=True)
        # Saída nem entra na cena: sem bando, sem intro.
        with mock.patch.object(j, "rodar") as rodar:
            self.assertEqual(j.main(["--saida"]), 0)
            rodar.assert_not_called()

    def test_tocar_intro_nunca_levanta(self):
        with mock.patch.dict(sys.modules, {"jcore.jsom": mock.Mock(tocar=lambda nome: nome == "intro")}):
            self.assertTrue(j._tocar_intro())

    def test_desligado(self):
        import os
        os.environ["JBIRDS"] = "0"
        self.assertEqual(j.main([]), 0)


if __name__ == "__main__":
    unittest.main()
