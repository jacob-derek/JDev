#!/usr/bin/env python3
"""Teste do protocolo de seleção do jgrid (CLIPBOARD/PRIMARY) contra um cliente X externo.
Precisa de $DISPLAY (sem ele a classe é pulada); abre uma janelinha do jgrid por ~2 s.
NÃO simula teclado nem mouse.
Uso: python3 test_jgrid_selecao.py"""
import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from Xlib import X, Xatom, display  # noqa: E402
    from Xlib.protocol import event as xevent  # noqa: E402
except ImportError:
    X = Xatom = display = xevent = None
from jcore.jgrid import Grade  # noqa: E402


def display_disponivel():
    """Pula também DISPLAY definido mas inválido, e ambientes sem python-xlib."""
    if not os.environ.get("DISPLAY") or display is None:
        return False
    d = None
    try:
        d = display.Display()
        return True
    except Exception:
        return False
    finally:
        if d is not None:
            d.close()


class Externo:
    """Um 'Firefox': cliente X separado que pede e serve seleções."""

    def __init__(self):
        self.d = display.Display()
        self.w = self.d.screen().root.create_window(0, 0, 1, 1, 0, self.d.screen().root_depth,
                                                    X.InputOutput, X.CopyFromParent)
        self.UT = self.d.intern_atom("UTF8_STRING")
        self.TG = self.d.intern_atom("TARGETS")

    def pede(self, sel, espera=1.0):
        a, p = self.d.intern_atom(sel), self.d.intern_atom("PEDIDO")
        t0 = time.monotonic()
        self.w.convert_selection(a, self.UT, p, X.CurrentTime)
        self.d.flush()
        while time.monotonic() - t0 < espera:
            while self.d.pending_events():
                ev = self.d.next_event()
                if ev.type == X.SelectionNotify:
                    if ev.property == X.NONE:
                        return None, time.monotonic() - t0
                    r = self.w.get_full_property(p, X.AnyPropertyType)
                    return (bytes(r.value).decode() if r else None), time.monotonic() - t0
            time.sleep(0.005)
        return "TIMEOUT", espera

    def toma(self, sel, texto):
        self.w.set_selection_owner(self.d.intern_atom(sel), X.CurrentTime)
        self.d.sync()
        self.texto = texto

    def serve(self, segundos=0.6):
        fim = time.monotonic() + segundos
        while time.monotonic() < fim:
            while self.d.pending_events():
                ev = self.d.next_event()
                if ev.type == X.SelectionRequest:
                    ok = False
                    if ev.target == self.TG:
                        ev.requestor.change_property(ev.property, Xatom.ATOM, 32, [self.TG, self.UT])
                        ok = True
                    elif ev.target == self.UT:
                        ev.requestor.change_property(ev.property, self.UT, 8, self.texto.encode())
                        ok = True
                    ev.requestor.send_event(xevent.SelectionNotify(
                        time=ev.time, requestor=ev.requestor, selection=ev.selection,
                        target=ev.target, property=ev.property if ok else X.NONE))
                    self.d.flush()
            time.sleep(0.005)

    def fechar(self):
        try:
            self.w.destroy()
            self.d.sync()
        finally:
            self.d.close()


@unittest.skipUnless(display_disponivel(), "sem um $DISPLAY X acessível e python-xlib")
class Selecao(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = Grade("teste selecao", 30, 5)
        cls.perdidas = []
        cls.perdida = threading.Event()
        cls.g.ligar("selecao_perdida", lambda e: (cls.perdidas.append(e.nome), cls.perdida.set()))
        cls.thread = threading.Thread(target=cls.g.executar, daemon=True)
        cls.thread.start()
        pronto = threading.Event()
        cls.g.depois(0, pronto.set)
        if not pronto.wait(2):
            cls.g.sair()
            cls.thread.join(timeout=1)
            raise RuntimeError("o laço de eventos do jgrid não iniciou")
        cls.x = Externo()

    @classmethod
    def tearDownClass(cls):
        cls.g.sair()
        cls.thread.join(timeout=1)
        cls.x.fechar()

    def setUp(self):
        self.g.largar("CLIPBOARD")
        self.g.largar("PRIMARY")
        self.x.toma("CLIPBOARD", "estado inicial")
        self.x.toma("PRIMARY", "estado inicial")
        self.perdida.clear()

    def no_loop(self, fn):
        """Roda fn na thread do laço de eventos do jgrid (como o JTerm faz) e devolve o resultado."""
        out, ev = [], threading.Event()
        self.g.depois(0, lambda: (out.append(fn()), ev.set()))
        self.assertTrue(ev.wait(2), "o laço do jgrid não respondeu")
        return out[0]

    def test_1_clipboard_servido_a_tempo(self):
        self.no_loop(lambda: self.g.dono("CLIPBOARD", lambda: "olá ção"))
        texto, dt = self.x.pede("CLIPBOARD")
        self.assertEqual(texto, "olá ção")
        self.assertLess(dt, 0.4, "Firefox desiste em 500 ms")

    def test_2_largar_primary_de_verdade(self):
        self.no_loop(lambda: self.g.dono("PRIMARY", lambda: "selecionado"))
        self.assertEqual(self.x.pede("PRIMARY")[0], "selecionado")
        self.no_loop(lambda: self.g.largar("PRIMARY"))
        self.assertIsNone(self.x.pede("PRIMARY")[0])

    def test_3_perder_primary_nao_serve_texto_velho(self):
        self.perdidas.clear()
        self.no_loop(lambda: self.g.dono("PRIMARY", lambda: "texto velho do terminal"))
        self.x.toma("PRIMARY", "do-firefox")
        self.assertTrue(self.perdida.wait(1), "SelectionClear não chegou ao callback")
        self.assertIn("PRIMARY", self.perdidas, "SelectionClear não chegou ao callback")
        achou = []
        t = threading.Thread(target=lambda: (time.sleep(0.05), self.x.serve(0.8)))
        t.start()
        achou.append(self.no_loop(lambda: self.g.colar("PRIMARY")))
        t.join()
        self.assertEqual(achou[0], "do-firefox")

    def test_4_largar_nao_rouba_de_outro_dono(self):
        self.x.toma("PRIMARY", "do-firefox")
        self.no_loop(lambda: self.g.largar("PRIMARY"))      # não somos donos: não pode fazer nada
        t = threading.Thread(target=lambda: self.x.serve(0.5))
        t.start()
        d2 = Externo()
        self.addCleanup(d2.fechar)
        texto, _ = d2.pede("PRIMARY")
        t.join()
        self.assertEqual(texto, "do-firefox")


if __name__ == "__main__":
    unittest.main(verbosity=2)
