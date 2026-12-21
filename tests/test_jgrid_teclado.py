#!/usr/bin/env python3
"""Teste puro do caminho AltGr/Alt do jgrid (sem janela). Uso: python3 test_jgrid_teclado.py
Se houver $DISPLAY, também mostra o que o SEU X devolve para AltGr+Q / AltGr+W (informativo)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jcore.jgrid import resolver_tecla  # noqa: E402

SHIFT, LOCK, CTRL, MOD1, MOD5 = 0x1, 0x2, 0x4, 0x8, 0x80
Q, W, A, C = 24, 25, 38, 54     # keycodes típicos (ABNT2/pc105)


def abnt2(nivel3_mod):
    """Layout ABNT2 de mentira: AltGr = nivel3_mod; Q: q Q / ; W: w W ?; A: a A.
    Devolve (keysym, consumidos) como o XKB: o tipo da tecla consome Shift e o modificador do nível 3."""
    def consulta(kc, st):
        sh, n3 = bool(st & SHIFT), bool(st & nivel3_mod)
        if kc == Q:
            return (0x2f if n3 else ord("Q" if sh else "q")), SHIFT | nivel3_mod
        if kc == W:
            return (0x3f if n3 else ord("W" if sh else "w")), SHIFT | nivel3_mod
        if kc == A:
            return ord("A" if sh else "a"), SHIFT | LOCK
        if kc == C:
            return ord("C" if sh else "c"), SHIFT | LOCK
        return 0, 0
    return consulta


def jterm(ch, state):
    """A regra do JTerm.on_key descrita por você: Alt (Mod1) + caractere imprimível -> ESC + caractere."""
    return ("\x1b" + ch) if state & MOD1 else ch


class AltGr(unittest.TestCase):
    def test_altgr_q_entrega_barra(self):
        ks, nome, ch, st = resolver_tecla(Q, MOD5, abnt2(MOD5))
        self.assertEqual(ch, "/")
        self.assertEqual(jterm(ch, st), "/")

    def test_altgr_w_entrega_interrogacao(self):
        ks, nome, ch, st = resolver_tecla(W, MOD5, abnt2(MOD5))
        self.assertEqual(ch, "?")
        self.assertEqual(jterm(ch, st), "?")

    def test_altgr_chegando_como_mod1_nao_vira_esc(self):
        # se o seu X manda o AltGr como Mod1, o layout o consome e o state sai sem ele
        ks, nome, ch, st = resolver_tecla(Q, MOD1, abnt2(MOD1))
        self.assertEqual(ch, "/")
        self.assertEqual(jterm(ch, st), "/")


class AltDeVerdade(unittest.TestCase):
    def test_alt_letra_entrega_esc_letra(self):
        ks, nome, ch, st = resolver_tecla(A, MOD1, abnt2(MOD5))
        self.assertEqual((ch, st & MOD1), ("a", MOD1))
        self.assertEqual(jterm(ch, st), "\x1ba")

    def test_alt_q_com_layout_abnt2_continua_alt(self):
        ks, nome, ch, st = resolver_tecla(Q, MOD1, abnt2(MOD5))
        self.assertEqual(jterm(ch, st), "\x1bq")


class NaoQuebra(unittest.TestCase):
    def test_ctrl_shift_c_mantem_ctrl_e_shift(self):
        ks, nome, ch, st = resolver_tecla(C, CTRL | SHIFT, abnt2(MOD5))
        self.assertEqual((nome, st & (CTRL | SHIFT)), ("C", CTRL | SHIFT))


def informativo_x_real():
    if not os.environ.get("DISPLAY"):
        return
    try:
        from Xlib import display
        from jcore.jgrid import _Xkb
        xkb, d = _Xkb.criar(), display.Display()
        if not xkb:
            print("[X real] libX11/XKB indisponível: o jgrid usaria o plano B")
            return
        for nome, letra in (("Q", "q"), ("W", "w")):
            kc = d.keysym_to_keycode(ord(letra))
            for rot, st in (("normal", 0), ("AltGr(Mod5)", MOD5), ("AltGr+Shift", MOD5 | SHIFT)):
                ks, cons = xkb(kc, st)
                print(f"[X real] tecla {nome} kc={kc} {rot:12s} -> keysym={ks:#x} "
                      f"char={chr(ks) if 0x20 <= ks < 0x110000 else '?'!r} consumido={cons:#x}")
    except Exception as e:
        print("[X real] não deu para consultar:", repr(e))


if __name__ == "__main__":
    informativo_x_real()
    unittest.main(verbosity=2)
