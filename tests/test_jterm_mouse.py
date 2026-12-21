"""Mouse reporting do JTerm (modos ?1000/?1002/?1003 + SGR ?1006), sem abrir janela."""
import unittest

from tests import _paths  # noqa: F401

try:
    import jcore.JTerm as JTerm
except Exception:  # sem pyte/tkinter no ambiente de teste
    JTerm = None


class Evento:
    def __init__(self, x=0, y=0, state=0):
        self.x, self.y, self.state = x, y, state


@unittest.skipUnless(JTerm is not None, "JTerm não importável (pyte/tkinter)")
class TestMouseReporting(unittest.TestCase):
    def pane(self, modos):
        t = JTerm.PtyPane.__new__(JTerm.PtyPane)
        t.screen = type("Scr", (), {"mode": set(modos)})()
        t.enviado = []
        t.send = t.enviado.append
        t.text = type("Txt", (), {"focus_set": lambda s: None})()
        t._pos_from_event = lambda x, y: (5, 9)     # linha absoluta 5, coluna 9
        t._abs_base = lambda: 5                     # linha visível 0
        t._mouse_down = None
        t._mouse_cell = None
        return t

    def test_press_e_release_sgr(self):
        t = self.pane({JTerm.MODE_MOUSE_BTN, JTerm.MODE_MOUSE_SGR})
        t.on_press(Evento())
        t.on_release(Evento())
        self.assertEqual(t.enviado, ["\x1b[<0;10;1M", "\x1b[<0;10;1m"])

    def test_duplo_clique_nao_duplica_o_press(self):
        # O Tk dispara <Button-1>, release, <Button-1>, <Double-Button-1>.
        t = self.pane({JTerm.MODE_MOUSE_BTN, JTerm.MODE_MOUSE_SGR})
        t.on_press(Evento())
        t.on_release(Evento())
        t.on_press(Evento())
        t.on_double(Evento())
        t.on_release(Evento())
        self.assertEqual(
            t.enviado,
            ["\x1b[<0;10;1M", "\x1b[<0;10;1m", "\x1b[<0;10;1M", "\x1b[<0;10;1m"],
        )

    def test_modo_1000_nao_manda_movimento(self):
        t = self.pane({JTerm.MODE_MOUSE_BTN, JTerm.MODE_MOUSE_SGR})
        t.on_press(Evento())
        t.mouse_motion(Evento(), 0)
        self.assertEqual(t.enviado, ["\x1b[<0;10;1M"])

    def test_modo_1002_manda_drag(self):
        t = self.pane({JTerm.MODE_MOUSE_DRAG, JTerm.MODE_MOUSE_SGR})
        t.on_press(Evento())
        t._pos_from_event = lambda x, y: (6, 10)
        t.mouse_motion(Evento(), 0)
        self.assertEqual(t.enviado[-1], "\x1b[<32;11;2M")

    def test_shift_forca_selecao_do_terminal(self):
        t = self.pane({JTerm.MODE_MOUSE_BTN, JTerm.MODE_MOUSE_SGR})
        self.assertFalse(t.mouse_app(Evento(state=0x1)))
        self.assertTrue(t.mouse_app(Evento(state=0)))

    def test_roda_vira_botao_64_65(self):
        t = self.pane({JTerm.MODE_MOUSE_BTN, JTerm.MODE_MOUSE_SGR})
        t.mouse_send(64, Evento())
        t.mouse_send(65, Evento())
        self.assertEqual(t.enviado, ["\x1b[<64;10;1M", "\x1b[<65;10;1M"])


if __name__ == "__main__":
    unittest.main()
