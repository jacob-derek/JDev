"""JShell: regressões do teste de quebra (entrega C): completion, ferramentas gráficas e registro."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _paths  # noqa: F401
import jcore.JShell as JShell


class TestCompletion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        raiz = Path(self.tmp.name)
        (raiz / "pasta com espaço").mkdir()
        (raiz / "home" / "docs").mkdir(parents=True)
        (raiz / "com espaço.json").write_text("{}")
        (raiz / "outro.json").write_text("{}")
        antes = os.getcwd()
        os.chdir(raiz)
        self.addCleanup(os.chdir, antes)
        for p in (mock.patch.dict(os.environ, {"HOME": str(raiz / "home")}),):
            p.start()
            self.addCleanup(p.stop)

    def comp(self, texto):
        n, itens = JShell.gerar_completions(texto)
        return n, [i[0] for i in itens]

    def test_aspa_aberta_com_espaco_continua_a_mesma_palavra(self):
        n, itens = self.comp("cd 'pasta com ")
        self.assertEqual(itens, ["'pasta com espaço/"])
        self.assertEqual(n, len("'pasta com "))

    def test_aspa_aberta_simples(self):
        self.assertEqual(self.comp("jsprites 'com")[1], ["'com espaço.json"])
        self.assertEqual(self.comp('ls "com')[1], ['"com espaço.json'])

    def test_espaco_escapado_continua_a_mesma_palavra(self):
        n, itens = self.comp("jsprites com\\ ")
        self.assertEqual(itens, ["com\\ espaço.json"])
        self.assertEqual(n, len("com\\ "))

    def test_espaco_normal_ainda_comeca_palavra_nova(self):
        n, itens = self.comp("ls ")
        self.assertEqual(n, 0)
        self.assertIn("outro.json", itens)

    def test_home_sem_chaves_completa_caminho(self):
        self.assertEqual(self.comp("jsprites $HOME/Do")[1], ["$HOME/docs/"])
        self.assertEqual(self.comp("jsprites ${HOME}/Do")[1], ["${HOME}/docs/"])

    def test_variavel_sozinha_continua_completando_nome(self):
        self.assertIn("$HOME", self.comp("echo $HOM")[1])

    def test_opcao_com_igual_completa_o_valor(self):
        n, itens = self.comp("jsprites --paleta=p")
        self.assertEqual((n, itens), (1, ["pico8 "]))
        n, itens = self.comp("jsprites --tema=g")
        self.assertEqual(n, 1)
        self.assertTrue(itens and all(i.startswith("g") for i in itens))

    def test_depois_de_dois_tracos_so_arquivos(self):
        _, itens = self.comp("jsprites -- ")
        self.assertIn("outro.json", itens)
        self.assertFalse([i for i in itens if i.startswith("-")])
        _, itens = self.comp("jsprites -- --tema ")           # `--tema` aqui é nome de arquivo
        self.assertIn("outro.json", itens)
        self.assertNotIn("tokyonight ", itens)

    def test_completion_normal_de_ferramenta_continua(self):
        self.assertIn("--tema ", self.comp("jsprites --te")[1])
        self.assertIn("pico8 ", self.comp("jsprites --paleta ")[1])


class TestFerramentas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name)
        (self.raiz / "tools").mkdir()
        self.saida = []
        for p in (mock.patch.object(JShell, "BASE_DIR", self.raiz),
                  mock.patch.object(JShell, "imprimir", lambda t: self.saida.append(t)),
                  mock.patch.object(JShell, "ESPERA_FERRAMENTA", 1.0),
                  mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.raiz / "cache")})):
            p.start()
            self.addCleanup(p.stop)

    def texto(self):
        return "\n".join(self.saida)

    def ferramenta(self, corpo, nome="jgrab"):
        (self.raiz / "tools" / f"{nome}.py").write_text(corpo)
        return JShell.Ferramenta(nome, (f"tools/{nome}.py",), "teste", "grafico")

    def test_grafica_que_sai_com_zero_dizendo_erro_fatal_e_erro(self):
        f = self.ferramenta("import sys\nprint('ERRO FATAL: sem display', file=sys.stderr)\n")
        self.assertEqual(JShell.rodar_ferramenta(f, []), 1)
        self.assertIn("ERRO FATAL", self.texto())
        self.assertNotIn("Aberto", self.texto())

    def test_grafica_que_sai_com_zero_e_fala_sem_erro_nao_diz_aberto(self):
        f = self.ferramenta("print('captura salva em x.png')\n")
        self.assertEqual(JShell.rodar_ferramenta(f, []), 0)
        self.assertIn("captura salva", self.texto())
        self.assertNotIn("Aberto", self.texto())

    def test_grafica_que_continua_rodando_diz_aberto(self):
        f = self.ferramenta("import time\ntime.sleep(30)\n")
        with mock.patch.object(JShell, "ESPERA_FERRAMENTA", 0.5):
            self.assertEqual(JShell.rodar_ferramenta(f, []), 0)
        self.assertIn("Aberto", self.texto())

    def test_erro_de_ontem_nao_aparece_como_erro_de_hoje(self):
        log = self.raiz / "cache" / "jdev" / "jgrab.log"
        log.parent.mkdir(parents=True)
        log.write_text("ERRO VELHO de ontem\n")
        f = self.ferramenta("import sys\nsys.exit(3)\n")
        self.assertEqual(JShell.rodar_ferramenta(f, []), 1)
        self.assertIn("código 3", self.texto())
        self.assertNotIn("ERRO VELHO", self.texto())

    def test_erro_de_hoje_aparece(self):
        log = self.raiz / "cache" / "jdev" / "jgrab.log"
        log.parent.mkdir(parents=True)
        log.write_text("ERRO VELHO de ontem\n")
        f = self.ferramenta("import sys\nprint('Traceback: deu ruim hoje', file=sys.stderr)\nsys.exit(2)\n")
        JShell.rodar_ferramenta(f, [])
        self.assertIn("deu ruim hoje", self.texto())
        self.assertNotIn("ERRO VELHO", self.texto())


class TestRegistroDuplicado(unittest.TestCase):
    def registrar(self, f):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ok = JShell._registrar_ferramenta(f)
        return ok, err.getvalue()

    def test_ferramenta_repetida_e_ignorada_com_aviso(self):
        antes = JShell.COMANDOS["jcava"]
        n_ajuda = sum(1 for _g, n, _u, _d in JShell.AJUDA if n == "jcava")
        ok, aviso = self.registrar(JShell.Ferramenta("jcava", ("tools/JCava.py",), "outra", "terminal"))
        self.assertFalse(ok)
        self.assertIn("jcava", aviso)
        self.assertIs(JShell.COMANDOS["jcava"], antes)
        self.assertEqual(sum(1 for _g, n, _u, _d in JShell.AJUDA if n == "jcava"), n_ajuda)

    def test_ferramenta_chamada_ls_nao_substitui_o_comando_interno(self):
        antes = JShell.COMANDOS["ls"]
        ok, aviso = self.registrar(JShell.Ferramenta("ls", ("tools/ls.py",), "falsa", "terminal"))
        self.assertFalse(ok)
        self.assertIn("ls", aviso)
        self.assertIs(JShell.COMANDOS["ls"], antes)

    def test_apelido_ocupado_e_descartado_mas_a_ferramenta_entra(self):
        f = JShell.Ferramenta("jteste_unico", ("tools/x.py",), "t", "terminal", aliases=("cd", "jtu"))
        antes_cd = JShell.COMANDOS["cd"]
        try:
            ok, aviso = self.registrar(f)
            self.assertTrue(ok)
            self.assertIn("'cd'", aviso)
            self.assertEqual(f.aliases, ("jtu",))
            self.assertIs(JShell.COMANDOS["cd"], antes_cd)
            self.assertIn("jtu", JShell.COMANDOS)
        finally:
            for n in ("jteste_unico", "jtu"):
                JShell.COMANDOS.pop(n, None)
            JShell.AJUDA[:] = [a for a in JShell.AJUDA if a[1] != "jteste_unico"]

    def test_ferramentas_de_verdade_continuam_registradas(self):
        for nome in ("jcava", "jsprites", "janalyzer", "jgrab"):
            self.assertIn(nome, JShell.COMANDOS)
        self.assertEqual(len({f.nome for f in JShell.FERRAMENTAS}), len(JShell.FERRAMENTAS))


class TestPaletaTty(unittest.TestCase):
    def test_tema_claro_usa_tinta_na_cor_normal(self):
        from jcore.jtheme import THEMES
        cores = JShell._paleta_tty(THEMES["acme"])
        self.assertEqual(cores[0], THEMES["acme"]["line"].lstrip("#"))   # papel menos branco
        self.assertEqual(cores[7], THEMES["acme"]["fg"].lstrip("#"))     # palavra normal legível
        self.assertEqual(cores[15], THEMES["acme"]["fg_bright"].lstrip("#"))


if __name__ == "__main__":
    unittest.main()
