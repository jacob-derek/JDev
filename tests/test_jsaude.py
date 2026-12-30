import unittest

from jcore import jcatsprite as jcat, jgata_hd, jsaude


class Saude(unittest.TestCase):
    def test_folga_entre_ligar_e_desligar(self):
        g = jcat.Gato()
        for valor, esperado in ((79, False), (81, True), (77, True), (74, False)):
            jsaude.atualizar(g, {"quente": valor, "agitada": None, "gorda": None})
            self.assertEqual(g.quente, esperado)

    def test_quadros_cabem_na_largura(self):
        g = jcat.Gato()
        g.gorda = g.quente = True
        for estado in ("anda", "senta", "dorme", "pega"):
            for g.dir in (1, -1):
                g.estado = estado
                self.assertTrue(all(0 <= x < g.largura for x, _, _ in g.pixels()))

    def test_gata_detalhada_cabe_na_barra(self):
        g = jgata_hd.GataHD()
        g.gorda = g.quente = True
        g.t_coracao = 2
        for g.estado in ("anda", "senta", "dorme", "pega"):
            for g.fase in range(jgata_hd.ANIM[g.estado][0]):
                self.assertTrue(all(0 <= x < g.largura and 0 <= y < jgata_hd.ALT for x, y, _ in g.pixels()))


if __name__ == "__main__":
    unittest.main()
