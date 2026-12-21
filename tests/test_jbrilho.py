"""jbrilho.py: brilho por xrandr (lib + comando brilho do JShell), sem precisar de X."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _paths  # noqa: F401  (ajusta o sys.path)

import jcore.jbrilho as jbrilho

VERBOSE = """Screen 0: minimum 320 x 200, current 1600 x 900, maximum 16384 x 16384
VGA-1 connected primary 1600x900+0+0 (0x4b) normal (normal left inverted right x axis y axis) 443mm x 249mm
\tIdentifier: 0x48
\tBrightness: 0.70
\tClones:
HDMI-1 connected (normal left inverted right x axis y axis)
\tBrightness: 0.30
DP-1 disconnected (normal left inverted right x axis y axis)
\tBrightness: 0.20
HDMI-2 connected 1920x1080+1600+0 (0x50) normal (normal left inverted right x axis y axis) 1mm x 1mm
\tBrightness: 1.0
"""


class TestInterpretar(unittest.TestCase):
    def test_so_saidas_ligadas_com_brilho(self):
        s = jbrilho.interpretar_saidas(VERBOSE)
        self.assertEqual([(x.nome, x.brilho, x.primaria) for x in s],
                         [("VGA-1", 70, True), ("HDMI-2", 100, False)])

    def test_texto_vazio_ou_lixo(self):
        self.assertEqual(jbrilho.interpretar_saidas(""), [])
        self.assertEqual(jbrilho.interpretar_saidas("\x00 lixo\n\tBrightness: abc"), [])

    def test_valores(self):
        f = jbrilho.interpretar_valor
        self.assertEqual(f("70", 100), 70)
        self.assertEqual(f("70%", 100), 70)
        self.assertEqual(f("0.7", 100), 70)
        self.assertEqual(f("+10", 50), 60)
        self.assertEqual(f("-10", 50), 40)
        self.assertEqual(f("max", 50), 100)
        self.assertEqual(f("min", 50), jbrilho.MINIMO)

    def test_limites_e_invalidos(self):
        f = jbrilho.interpretar_valor
        self.assertEqual(f("0", 50), jbrilho.MINIMO)      # nunca deixa a tela apagar
        self.assertEqual(f("500", 50), 100)
        self.assertEqual(f("-999", 50), jbrilho.MINIMO)
        for ruim in ("", "abc", "nan", "inf", "+", "-", None):
            self.assertIsNone(f(ruim, 50), ruim)


class TestXrandrFalso(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.log = d / "chamadas"
        xr = d / "bin" / "xrandr"
        xr.parent.mkdir()
        xr.write_text(f'#!/bin/sh\nif [ "$1" = "--verbose" ]; then cat "{d}/verbose"; exit 0; fi\n'
                      f'echo "$@" >> "{self.log}"\n')
        xr.chmod(xr.stat().st_mode | stat.S_IXUSR)
        (d / "verbose").write_text(VERBOSE)
        env = {"PATH": f"{xr.parent}:{os.environ['PATH']}", "XDG_CONFIG_HOME": str(d / "cfg")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def chamadas(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_definir_chama_xrandr(self):
        self.assertTrue(jbrilho.definir("VGA-1", 55))
        self.assertEqual(self.chamadas(), ["--output VGA-1 --brightness 0.55"])

    def test_nome_estranho_nao_chega_ao_xrandr(self):
        for nome in ("", "--help", "a b", "x;rm", "-o"):
            self.assertFalse(jbrilho.definir(nome, 50), nome)
        self.assertEqual(self.chamadas(), [])

    def test_aplicar_grava_e_restaurar_reaplica(self):
        self.assertTrue(jbrilho.aplicar("VGA-1", 40))
        self.assertEqual(jbrilho.carregar(), {"VGA-1": 40})
        self.assertEqual(jbrilho.restaurar(), 1)      # o xrandr falso ainda diz 70
        self.assertEqual(self.chamadas()[-1], "--output VGA-1 --brightness 0.40")

    def test_restaurar_ignora_saida_desligada_e_igual(self):
        jbrilho.gravar("DP-1", 50)       # desligada
        jbrilho.gravar("VGA-1", 70)      # já está em 70
        self.assertEqual(jbrilho.restaurar(), 0)
        self.assertEqual(self.chamadas(), [])

    def test_arquivo_corrompido_ou_estranho(self):
        arq = jbrilho._arquivo()
        arq.parent.mkdir(parents=True)
        for conteudo in ("{quebrado", "[1,2]", '{"VGA-1": "x", "A": true, "B": 5000}'):
            arq.write_text(conteudo)
            self.assertIsInstance(jbrilho.carregar(), dict)
        self.assertEqual(jbrilho.carregar(), {"B": 100})

    def test_principal(self):
        self.assertEqual(jbrilho.principal([]), 0)
        self.assertEqual(jbrilho.principal(["+10"]), 0)          # primária: 70 -> 80
        self.assertEqual(self.chamadas()[-1], "--output VGA-1 --brightness 0.80")
        self.assertEqual(jbrilho.principal(["50", "HDMI-2"]), 0)
        self.assertEqual(self.chamadas()[-1], "--output HDMI-2 --brightness 0.50")
        self.assertEqual(jbrilho.principal(["50", "DP-1"]), 1)   # desligada
        self.assertEqual(jbrilho.principal(["abc"]), 1)

    def test_sem_xrandr(self):
        with mock.patch.dict(os.environ, {"PATH": "/nao/existe"}):
            self.assertEqual(jbrilho.listar(), [])
            self.assertFalse(jbrilho.definir("VGA-1", 50))
            self.assertEqual(jbrilho.principal([]), 1)


if __name__ == "__main__":
    unittest.main()
