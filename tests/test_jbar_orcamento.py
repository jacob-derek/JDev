"""JBar: divisão de espaço (relógio nunca espremido, ícones cedem primeiro) e forma das cápsulas."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import jcore.JBar as b
except ImportError:
    b = None

G, CW, WS, IW = 8, 200, 140, 30


@unittest.skipIf(b is None, "sem tkinter")
class TestOrcamento(unittest.TestCase):
    def orc(self, W=1280, dir_ini=1000, modos=(), n=20, ws=WS):
        return b.orcamento_barra(W, G, CW, dir_ini, ws, list(modos), IW, n)

    def test_relogio_centrado_e_independe_da_esquerda(self):
        for n in (0, 3, 40):
            self.assertEqual(self.orc(n=n)[0], (1280 - CW) // 2)

    def test_esquerda_nunca_passa_do_relogio(self):
        for n in range(0, 60):
            for W in (600, 900, 1280, 1920):
                cx, ic, m = b.orcamento_barra(W, G, CW, W - 300, WS, [60, 80], IW, n)
                if WS <= cx - 2 * G:                      # workspaces cabem: nada passa do relógio
                    self.assertLessEqual(G + b.largura_esquerda(WS, ic, IW), cx - G)
                else:                                     # senão só eles ficam
                    self.assertEqual((ic, m), (0, 0))

    def test_icones_cedem_antes_dos_modos(self):
        cx, ic, m = self.orc(W=900, dir_ini=820, modos=[60, 80], n=30)
        self.assertEqual(m, 2)
        self.assertLess(ic, 30)
        cx, ic2, m2 = self.orc(W=900, dir_ini=820, modos=[60, 80], n=0)
        self.assertEqual(m2, 2)

    def test_direita_larga_empurra_o_relogio_e_a_esquerda_encolhe(self):
        cx, ic, _ = self.orc(W=1000, dir_ini=500, n=30)
        self.assertEqual(cx, 500 - G - CW)
        self.assertLessEqual(G + b.largura_esquerda(WS, ic, IW), cx - G)

    def test_workspaces_ficam_mesmo_sem_espaco(self):
        cx, ic, m = self.orc(W=300, dir_ini=290, modos=[60], n=5)
        self.assertEqual((ic, m), (0, 0))

    def test_sem_workspaces_icones_tem_a_propria_pilula(self):
        self.assertEqual(b.largura_esquerda(0, 0, IW), 0)
        self.assertEqual(b.largura_esquerda(0, 2, IW), 68)

    def test_relogio_a_direita_encosta_nos_modulos(self):
        cx, ic, _ = b.orcamento_barra(1000, G, CW, 800, WS, [], IW, 30, relogio="direita")
        self.assertEqual(cx, 800 - G - CW)
        self.assertLessEqual(G + b.largura_esquerda(WS, ic, IW), cx - G)

    def test_forma_da_capsula(self):
        f = b.faixas_capsula(10, 5, 110, 39, raio=14)  # raio explícito: acme/carbon têm canto 0
        self.assertEqual(len(f), 34)
        self.assertGreater(f[17][2], f[0][2])           # meio mais largo que a ponta
        self.assertTrue(all(x >= 10 and x + w <= 110 for x, _y, w, _h in f))
        self.assertEqual(b.faixas_capsula(10, 5, 110, 39, raio=0), [(10, 5, 100, 34)])


if __name__ == "__main__":
    unittest.main()
