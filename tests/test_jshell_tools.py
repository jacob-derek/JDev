"""Testes do registro de ferramentas do JShell (sem abrir janela de verdade)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _paths  # noqa: F401
import jcore.JShell as JShell

ESPERADOS = ["jcava", "jclass", "jplayer", "jscreens", "jwrite", "jslides", "jgrab", "jbrowser", "jrelogio", "janalyzer"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name)
        (self.raiz / "tools" / "jbrowser").mkdir(parents=True)
        self.saida = []
        for patcher in (
            mock.patch.object(JShell, "BASE_DIR", self.raiz),
            mock.patch.object(JShell, "imprimir", lambda t: self.saida.append(t)),
            mock.patch.object(JShell, "ESPERA_FERRAMENTA", 0),
            mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.raiz / "cache")}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def script(self, rel, texto="print('oi')\n"):
        p = self.raiz / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")
        return p

    def texto(self):
        return "\n".join(self.saida)


class TestRegistro(Base):
    def test_gera_os_comandos_esperados(self):
        for nome in ESPERADOS + ["tools"]:
            self.assertIn(nome, JShell.COMANDOS, nome)
            self.assertIn(nome, JShell.NATIVOS_BONITOS, nome)   # sem isso o bash roubaria o comando
        grupos = {n: g for g, n, _u, _d in JShell.AJUDA}
        for nome in ESPERADOS + ["tools"]:
            self.assertEqual(grupos[nome], "Ferramentas")

    def test_tools_lista_nome_e_descricao(self):
        self.script("tools/JCava.py")
        self.script("tools/JScreens.py", "import tkinter\n")
        self.assertEqual(JShell.COMANDOS["tools"][0]([]), 0)
        saida = self.texto()
        for f in JShell.FERRAMENTAS:
            self.assertIn(f.nome, saida)
            self.assertIn(f.desc, saida)
        self.assertIn("[terminal]", saida)
        self.assertIn("[janela]", saida)
        self.assertIn("[não encontrado]", saida)

    def test_ferramenta_inexistente_da_erro_limpo(self):
        with mock.patch.object(JShell.subprocess, "run") as run, mock.patch.object(JShell.subprocess, "Popen") as popen:
            self.assertEqual(JShell.COMANDOS["jcava"][0]([]), 1)
        run.assert_not_called()
        popen.assert_not_called()
        self.assertIn("não encontrado", self.texto())

    def test_caixa_nao_importa(self):
        self.script("tools/jbrowser/JBrowser.py")
        self.assertIsNotNone(next(f for f in JShell.FERRAMENTAS if f.nome == "jbrowser").resolver())

    def test_jclass_aceita_os_dois_lugares(self):
        self.script("JClass/JClass.py")
        self.assertIsNotNone(next(f for f in JShell.FERRAMENTAS if f.nome == "jclass").resolver())


class TestExecucao(Base):
    def test_terminal_repassa_argumentos_e_devolve_codigo(self):
        s = self.script("tools/JCava.py")
        with mock.patch.object(JShell.subprocess, "run", return_value=mock.Mock(returncode=7)) as run:
            self.assertEqual(JShell.COMANDOS["jcava"][0](["musica.mp3", "--x"]), 7)
        self.assertEqual(run.call_args[0][0], [sys.executable, str(s), "musica.mp3", "--x"])

    def test_ctrl_c_nao_mata_o_jshell(self):
        self.script("tools/JCava.py")
        with mock.patch.object(JShell.subprocess, "run", side_effect=KeyboardInterrupt):
            self.assertEqual(JShell.COMANDOS["jcava"][0]([]), 130)

    def test_grafica_abre_desanexada_e_devolve_o_prompt(self):
        self.script("tools/jbrowser/jbrowser.py", "import tkinter\n")
        with mock.patch.object(JShell.subprocess, "Popen") as popen, mock.patch.object(JShell.subprocess, "run") as run:
            popen.return_value.poll.return_value = None
            self.assertEqual(JShell.COMANDOS["jbrowser"][0](["exemplo.com"]), 0)
        run.assert_not_called()
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        self.assertEqual(popen.call_args[0][0][2:], ["exemplo.com"])

    def test_grafica_que_morre_ao_abrir_mostra_o_erro(self):
        self.script("tools/jbrowser/jbrowser.py", "import tkinter\n")
        with mock.patch.object(JShell.subprocess, "Popen") as popen:
            popen.return_value.poll.return_value = 1
            self.assertEqual(JShell.COMANDOS["jbrowser"][0]([]), 1)
        self.assertIn("fechou com erro", self.texto())

    def test_flag_de_texto_roda_no_terminal_mesmo_sendo_grafica(self):
        self.script("tools/JScreens.py", "import tkinter\n")
        with mock.patch.object(JShell.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch.object(JShell.subprocess, "Popen") as popen:
            self.assertEqual(JShell.COMANDOS["jscreens"][0](["--show"]), 0)
        run.assert_called_once()
        popen.assert_not_called()

    def test_deteccao_automatica_do_tipo(self):
        f = JShell.Ferramenta("x", ("x.py",), "x")
        self.assertEqual(f.tipo_efetivo(self.script("a.py", "import tkinter as tk\n"), []), "grafico")
        self.assertEqual(f.tipo_efetivo(self.script("b.py", "print(1)\n"), []), "terminal")

    def test_glob_expande_como_no_resto_do_shell(self):
        self.script("tools/JPlayer.py")
        (self.raiz / "a.mp3").write_text("")
        (self.raiz / "b.mp3").write_text("")
        antes = os.getcwd()
        os.chdir(self.raiz)
        self.addCleanup(os.chdir, antes)
        with mock.patch.object(JShell.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            JShell.executar_tokens(["jplayer", "*.mp3"])
        self.assertEqual(run.call_args[0][0][2:], ["a.mp3", "b.mp3"])

    def test_motor_nao_rouba_o_comando(self):
        self.script("tools/JCava.py")
        motor = mock.Mock()
        motor.conhece.return_value = False
        with mock.patch.object(JShell, "MOTOR", motor), \
                mock.patch.object(JShell.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertEqual(JShell._tentar_nativo("jcava"), 0)
        run.assert_called_once()

    def test_alias_bash_nao_rouba_jcode_e_jfiles(self):
        motor = mock.Mock()
        motor.conhece.return_value = True  # alias ou função no bashrc
        chamados = []
        comandos = {
            nome: (lambda args, nome=nome: chamados.append((nome, args)) or 0, True)
            for nome in ("jcode", "jfiles")
        }
        with mock.patch.object(JShell, "MOTOR", motor), mock.patch.dict(JShell.COMANDOS, comandos):
            self.assertEqual(JShell._tentar_nativo("jcode arquivo.py"), 0)
            self.assertEqual(JShell._tentar_nativo("jfiles"), 0)
        self.assertEqual(chamados, [("jcode", ["arquivo.py"]), ("jfiles", [])])


class TestHelp(Base):
    def test_help_agrupa_sem_repetir_cabecalho(self):
        JShell.cmd_help([])
        self.assertEqual(self.texto().count("JShell:"), 1)
        self.assertEqual(self.texto().count("Ferramentas:"), 1)


if __name__ == "__main__":
    unittest.main()
