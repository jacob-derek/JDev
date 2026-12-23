import unittest

from jcore.jmonitores import deslocamentos


class DeslocamentosTest(unittest.TestCase):
    def test_normalizacao_desloca_todos(self):
        # VGA arrastado para cima no JScreens: a normalização empurra o HDMI para y=350.
        antes = [(0, 0, 1600, 900), (1600, 0, 900, 1600)]
        depois = [(0, 350, 1600, 900), (1600, 0, 900, 1600)]
        self.assertEqual(deslocamentos(antes, depois), {0: (0, 0, 350), 1: (1, 0, 0)})

    def test_so_o_vga_andou(self):
        antes = [(0, 0, 1600, 900), (1600, 0, 900, 1600)]
        depois = [(0, 0, 1600, 900), (1600, 120, 900, 1600)]
        self.assertEqual(deslocamentos(antes, depois), {0: (0, 0, 0), 1: (1, 0, 120)})

    def test_ordem_trocada(self):
        antes = [(0, 0, 1600, 900), (1600, 0, 900, 1600)]
        depois = [(0, 0, 900, 1600), (900, 0, 1600, 900)]  # ordenado, como o JWM entrega
        self.assertEqual(deslocamentos(antes, depois), {0: (1, 900, 0), 1: (0, -1600, 0)})

    def test_quantidade_diferente_nao_casa(self):
        self.assertEqual(deslocamentos([(0, 0, 1600, 900)], [(0, 0, 1600, 900), (1600, 0, 900, 1600)]), {})
        self.assertEqual(deslocamentos([], []), {})


if __name__ == "__main__":
    unittest.main()


class PrenderNaUniaoTest(unittest.TestCase):
    # HDMI alinhado pelo meio do VGA em pé: sobra vazio acima e abaixo do HDMI.
    MONITORES = [(0, 350, 1600, 900), (1600, 0, 900, 1600)]

    def test_canto_superior_do_hdmi(self):
        from jcore.jmonitores import prender_na_uniao
        self.assertEqual(prender_na_uniao((0, 0, 800, 267), self.MONITORES), (0, 350, 800, 267))
        self.assertEqual(prender_na_uniao((0, 217, 800, 267), self.MONITORES), (0, 350, 800, 267))

    def test_atravessando_a_emenda_fica(self):
        from jcore.jmonitores import prender_na_uniao
        ret = (1400, 400, 600, 400)
        self.assertEqual(prender_na_uniao(ret, self.MONITORES), ret)

    def test_abaixo_do_hdmi(self):
        from jcore.jmonitores import prender_na_uniao
        self.assertEqual(prender_na_uniao((100, 1400, 800, 267), self.MONITORES),
                         (100, 1250 - 267, 800, 267))

    def test_dentro_nao_mexe(self):
        from jcore.jmonitores import prender_na_uniao
        ret = (215, 511, 800, 267)
        self.assertEqual(prender_na_uniao(ret, self.MONITORES), ret)
