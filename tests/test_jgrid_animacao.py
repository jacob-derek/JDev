"""Regressão: animação do jgrid não pode fechar o terminal.

Cenário real (2026-12-28): digitar um comando longo e dar Enter; a saída move o
cursor para longe dentro dos 70 ms do deslize, o retângulo da animação vira
quase a tela e o PutImage único estoura o tamanho máximo de pedido do X11
(struct.error 'H'), matando o laço do JTerm e fechando a janela.
"""
import time
import unittest
from types import SimpleNamespace

from tests import _paths  # noqa: F401
from jcore.jgrid import Grade, Pintor
from PIL import Image


def grade_fake(colunas=88, linhas=30):
    g = Grade.__new__(Grade)
    g.p = Pintor(colunas, linhas, 12, "#a9b1d6", "#1a1b26", 8)
    g.animar = True
    g._rol = g._queda = g._desliza = g._cur_ant = None
    g._rol_pend, g._sobras, g._recopiar, g._acorda = 0, (), False, False
    g._ultimo = 0.0
    g._fechada = False
    g._fila, g._timers = [], []
    g.gc = object()
    g._depth = 24
    g.X = SimpleNamespace(ZPixmap=2)
    g.d = SimpleNamespace(display=SimpleNamespace(info=SimpleNamespace(max_request_length=65535)),
                          pending_events=lambda: False, flush=lambda: None)
    g.enviados = []

    class Pix:
        def put_image(self, gc, x, y, w, h, fmt, depth, pad, dados):
            # o X11 real recusaria: comprimento do pedido é CARD16 (unidades de 4 bytes)
            assert len(dados) + 64 <= 65535 * 4, f"PutImage grande demais: {w}x{h}"
            g.enviados.append((x, y, w, h))
    g.pix = Pix()
    return g


class TestDeslizeLonge(unittest.TestCase):
    def test_cursor_fugiu_cancela_deslize(self):
        g = grade_fake()
        g.p.desenhar_linha(19, [((g.p.fg, g.p.bg, False, False, False, False), "prompt ")])
        g.p.cursor_pos = (0, 19, "block")
        g._desliza = ((73, 11), time.monotonic())   # Enter + saída: cursor foi de (73,11) p/ (0,19)
        g._sobrepor()                               # não pode levantar nem mandar retângulo gigante
        self.assertIsNone(g._desliza)
        self.assertEqual(g.enviados, [])

    def test_deslize_vizinho_continua(self):
        g = grade_fake()
        g.p.desenhar_linha(5, [((g.p.fg, g.p.bg, False, False, False, False), "abc")])
        g.p.cursor_pos = (4, 5, "block")
        g._desliza = ((3, 5), time.monotonic())
        novos = g._sobrepor()
        self.assertTrue(novos)
        self.assertTrue(g.enviados)


class TestPoeFatiado(unittest.TestCase):
    def test_imagem_grande_vai_em_fatias(self):
        g = grade_fake()
        g._poe(Image.new("RGB", (740, 171), "#112233"), 8, 217)   # o tamanho exato do crash
        self.assertGreater(len(g.enviados), 1)
        self.assertEqual(sum(h for _x, _y, _w, h in g.enviados), 171)


class TestPassoNaoMorre(unittest.TestCase):
    def test_flush_que_levanta_desliga_animacao_e_segue(self):
        g = grade_fake()
        g._desliza = ((1, 1), time.monotonic())

        def explode():
            raise RuntimeError("animação quebrou")
        g._flush = explode
        g.passo()                                   # não pode propagar (fecharia a janela)
        self.assertFalse(g.animar)
        self.assertIsNone(g._desliza)


if __name__ == "__main__":
    unittest.main()
