"""JDock: geometria do L e achar o terminal de cada programa (sem X)."""
import os
import sys
import unittest
import importlib
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import jcore.JDock as d
except ImportError:
    d = None


@unittest.skipIf(d is None, "sem tkinter")
class TestDock(unittest.TestCase):
    def test_fechado_so_o_canto(self):
        h = d.C * 10
        rets = d.retangulos(0, 4, 3, h)
        self.assertEqual(d.celula_em(5, h - 5, rets, h), ("canto", 0))
        self.assertIsNone(d.celula_em(d.C + 5, h - 5, rets, h))
        self.assertIsNone(d.celula_em(5, h - d.C - 5, rets, h))

    def test_aberto_em_l(self):
        h, c = d.C * 10, d.C
        rets = d.retangulos(1, 4, 2, h)
        self.assertEqual(d.celula_em(5, h - c - 5, rets, h), ("ws", 3))
        self.assertEqual(d.celula_em(5, h - 5 * c + 5, rets, h), ("ws", 0))
        self.assertEqual(d.celula_em(2 * c + 5, h - 5, rets, h), ("prog", 1))
        self.assertIsNone(d.celula_em(c + 5, h - c - 5, rets, h))     # o vão do L

    def test_sem_programas_nao_ha_braco_lateral(self):
        h = d.C * 10
        self.assertIsNone(d.celula_em(d.C + 5, h - 5, d.retangulos(1, 4, 0, h), h))

    def test_terminal_pelo_pid_antes_do_windowid(self):
        janelas = {10: (500, 0), 20: (900, 2)}
        pais = {700: 600, 600: 500}
        prog = {"pid": 700, "windowid": "20"}
        self.assertEqual(d.janela_do_programa(prog, janelas, lambda p: pais.get(p, 1)), 10)
        self.assertEqual(d.janela_do_programa({"pid": 3, "windowid": "20"}, janelas, lambda p: 1), 20)
        self.assertIsNone(d.janela_do_programa({"pid": 3}, janelas, lambda p: 1))

    def test_uniao_sem_duplicar(self):
        janelas = {10: (500, 0, "xterm xterm", ""), 11: (501, 1, "jterm jterm", ""),
                   12: (502, 0, "jrun jrun", "")}
        itens = d.unir([{"name": "jcode", "pid": 500}], janelas, lambda p: 1)
        self.assertEqual([(i[0], i[3]) for i in itens], [("codigo", 10), ("term", 11)])

    def test_monitor_primario_ou_o_primeiro(self):
        a = " 0: +VGA-1 1024/270x768/200+0+0  VGA-1\n"
        b = " 1: +*HDMI-1 1920/510x1080/290+1024+0  HDMI-1\n"
        self.assertEqual(d.monitor_primario("Monitors: 2\n" + a + b), (1024, 0, 1920, 1080))
        self.assertEqual(d.monitor_primario("Monitors: 1\n" + a), (0, 0, 1024, 768))
        self.assertIsNone(d.monitor_primario(""))

    def test_easing(self):
        self.assertEqual((d.suavizar(0), d.suavizar(1), d.suavizar(2)), (0, 1, 1))
        self.assertGreater(d.suavizar(0.5), 0.8)

    def test_carregar_tema_recarrega_modulo_do_pacote(self):
        import jcore.jtheme as tema
        with mock.patch.object(importlib, "reload", wraps=importlib.reload) as recarregar:
            d.carregar_tema()
        recarregar.assert_called_once_with(tema)


if __name__ == "__main__":
    unittest.main()
