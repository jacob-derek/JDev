"""Sons da interface (jcore/jsom.py): assets, comando do player e disparo sem bloquear."""
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from tests._paths import RAIZ  # noqa: F401  (põe a raiz no sys.path)
from jcore import jsom


class _ProcFalso:
    def __init__(self):
        self.esperou = False

    def wait(self):
        self.esperou = True
        return 0


class TestJsom(unittest.TestCase):
    def setUp(self):
        jsom._player, jsom._player_procurado = None, False
        self.addCleanup(setattr, jsom, "_player", None)
        self.addCleanup(setattr, jsom, "_player_procurado", False)

    def test_todos_os_sons_existem_em_assets(self):
        for nome, arquivo in jsom.SONS.items():
            with self.subTest(nome=nome):
                caminho = jsom.caminho(nome)
                self.assertEqual(caminho, RAIZ / "assets" / "sounds" / arquivo)
                self.assertTrue(caminho.is_file(), caminho)
                self.assertGreater(caminho.stat().st_size, 1000)

    def test_nome_desconhecido_nao_toca(self):
        self.assertIsNone(jsom.caminho("erro"))      # som de erro: decidido não ter
        self.assertFalse(jsom.tocar("erro", popen=mock.Mock()))

    def test_comando_por_player(self):
        arq = Path("/tmp/x.wav")
        self.assertEqual(jsom.comando("paplay", arq), ["paplay", "/tmp/x.wav"])
        self.assertEqual(jsom.comando("pw-play", arq), ["pw-play", "/tmp/x.wav"])
        self.assertEqual(jsom.comando("aplay", arq), ["aplay", "-q", "/tmp/x.wav"])
        self.assertEqual(jsom.comando("ffplay", arq),
                         ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "/tmp/x.wav"])

    def test_tocar_dispara_destacado_e_nao_bloqueia(self):
        chamadas = []

        def popen(cmd, **kw):
            chamadas.append((cmd, kw))
            return _ProcFalso()

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("JDEV_SONS", None)
            os.environ.pop("JDEV_SOM", None)
            self.assertTrue(jsom.tocar("janela-abrir", popen=popen,
                                       which=lambda p: "/usr/bin/paplay" if p == "paplay" else None))
            self.assertTrue(jsom.tocar("notificacao", popen=popen,
                                       which=lambda p: "/usr/bin/paplay" if p == "paplay" else None))
        self.assertEqual(len(chamadas), 2)           # vários ao mesmo tempo: um processo por som
        for cmd, kw in chamadas:
            self.assertEqual(cmd[0], "paplay")
            self.assertTrue(kw["start_new_session"])
            self.assertEqual(kw["stdin"], subprocess.DEVNULL)
            self.assertEqual(kw["stdout"], subprocess.DEVNULL)
            self.assertEqual(kw["stderr"], subprocess.DEVNULL)

    def test_sem_player_ou_desligado_e_silencio(self):
        popen = mock.Mock()
        self.assertFalse(jsom.tocar("intro", popen=popen, which=lambda p: None))
        popen.assert_not_called()
        jsom._player, jsom._player_procurado = "paplay", True
        with mock.patch.dict(os.environ, {"JDEV_SONS": "0"}):
            self.assertFalse(jsom.tocar("intro", popen=popen))
        popen.assert_not_called()

    def test_player_que_falha_nao_levanta(self):
        def popen(cmd, **kw):
            raise OSError("sumiu")

        self.assertFalse(jsom.tocar("clique", popen=popen,
                                    which=lambda p: "/usr/bin/aplay" if p == "aplay" else None))


if __name__ == "__main__":
    unittest.main()
