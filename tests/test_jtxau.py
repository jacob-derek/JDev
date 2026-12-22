"""jtxau.py: a despedida do tty. Regressões do teste de quebra (entrega B)."""
import importlib.util
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

from tests import _paths  # noqa: F401  (ajusta o sys.path)

import jcore.jtxau as jtxau

RAIZ = Path(__file__).resolve().parent.parent


def com_prazo(segundos):
    """Se travar, o teste falha em vez de prender a suíte."""
    class _Prazo:
        def __enter__(self):
            def estourou(*_):
                raise AssertionError(f"travou (mais de {segundos}s)")
            self.antigo = signal.signal(signal.SIGALRM, estourou)
            signal.alarm(segundos)

        def __exit__(self, *a):
            signal.alarm(0)
            signal.signal(signal.SIGALRM, self.antigo)
    return _Prazo()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)


class TestLerDesde(Base):
    def test_fifo_nao_trava(self):
        fifo = self.tmp / "jwm.log"
        os.mkfifo(fifo)
        with com_prazo(5):
            self.assertEqual(jtxau.ler_desde(fifo, 0), "")

    def test_pasta_e_inexistente_viram_vazio(self):
        self.assertEqual(jtxau.ler_desde(self.tmp, 0), "")
        self.assertEqual(jtxau.ler_desde(self.tmp / "nao-existe", 0), "")

    def test_le_so_o_que_veio_depois(self):
        f = self.tmp / "a.log"
        f.write_text("antigo\nnovo\n")
        self.assertEqual(jtxau.ler_desde(f, len("antigo\n")), "novo\n")

    def test_log_enorme_le_so_o_rabo(self):
        f = self.tmp / "grande.log"
        with open(f, "wb") as fh:
            fh.write(b"x" * (3 << 20))
            fh.write(b"FIM\n")
        out = jtxau.ler_desde(f, 0)
        self.assertLessEqual(len(out), jtxau.LOG_MAX)
        self.assertTrue(out.endswith("FIM\n"))

    def test_log_menor_que_o_offset_le_do_comeco(self):
        f = self.tmp / "a.log"
        f.write_text("ERROR novo\n")
        self.assertEqual(jtxau.ler_desde(f, 9999), "ERROR novo\n")

    def test_log_girado_com_arquivo_novo_maior_que_o_offset(self):
        f = self.tmp / "a.log"
        f.write_text("x" * 20)
        ino_antigo = f.stat().st_ino
        novo = self.tmp / "novo"
        novo.write_text("y" * 5 + "JDesk caiu demais\n" + "z" * 100)
        os.replace(novo, f)          # rotação: outro arquivo no mesmo nome
        out = jtxau.ler_desde(f, 20, ino_antigo)
        self.assertIn("JDesk caiu demais", out)

    def test_mesmo_inode_continua_do_offset(self):
        f = self.tmp / "a.log"
        f.write_text("antigo\n")
        ino = f.stat().st_ino
        with open(f, "a") as fh:
            fh.write("novo\n")
        self.assertEqual(jtxau.ler_desde(f, 7, ino), "novo\n")


class TestEventos(Base):
    def test_regex_nao_e_quadratica(self):
        t0 = time.monotonic()
        jtxau.eventos_jwm("Cores recarregadas (tema " * 60000)
        self.assertLess(time.monotonic() - t0, 3)

    def test_tema_trocado_continua_detectado(self):
        ev = jtxau.eventos_jwm("INFO Cores recarregadas (tema gruvbox)\n")
        self.assertIn((0, "tema trocado para gruvbox durante a sessão"), ev)

    def test_limpar_tira_escape_e_cr(self):
        out = jtxau.limpar("app \x1b[2J\x1b[41mVERMELHO\rSOBRESCREVEU")
        for ruim in ("\x1b", "\r"):
            self.assertNotIn(ruim, out)
        self.assertIn("VERMELHO", out)


class TestTema(Base):
    def _carregar_com_tema(self, conteudo):
        pasta = self.tmp / "app"
        pasta.mkdir()
        shutil.copy(RAIZ / "jcore" / "jtxau.py", pasta / "jtxau.py")
        tema_falso = types.ModuleType("jcore.jtheme")
        exec(conteudo, tema_falso.__dict__)
        spec = importlib.util.spec_from_file_location("jtxau_teste", pasta / "jtxau.py")
        mod = importlib.util.module_from_spec(spec)
        antes = list(sys.path)
        jcore = sys.modules["jcore"]
        tema_original = sys.modules.get("jcore.jtheme")
        atributo_original = jcore.jtheme
        sys.modules["jcore.jtheme"] = tema_falso
        jcore.jtheme = tema_falso
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.path[:] = antes
            if tema_original is None:
                sys.modules.pop("jcore.jtheme", None)
            else:
                sys.modules["jcore.jtheme"] = tema_original
            jcore.jtheme = atributo_original
        return mod

    def test_cor_invalida_cai_na_do_tema_embutido(self):
        mod = self._carregar_com_tema('NOME = "x"\nT = {"bg_deep": "banana", "red": "#112233"}\n')
        self.assertEqual(mod.T["bg_deep"], "#13141c")
        self.assertEqual(mod.T["red"], "#112233")      # a boa continua valendo
        mod.SEM_COR = False
        mod.txt("oi", "fg", bg="bg_deep")                 # não pode levantar ValueError

    def test_tema_com_tipo_errado_nao_derruba(self):
        mod = self._carregar_com_tema('NOME = 5\nT = {"fg": 3, "label": 9}\n')
        self.assertRegex(mod.T["fg"], r"^#[0-9a-f]{6}$")
        self.assertIsInstance(mod.TEMA_NOME, str)


class TestGitEProcessos(Base):
    def test_git_fora_de_repo_nao_afirma_nada(self):
        antes = jtxau.AQUI
        jtxau.AQUI = self.tmp
        self.addCleanup(setattr, jtxau, "AQUI", antes)
        self.assertEqual(jtxau.git_jdev(), [])

    def _lancar(self, *cmd, **kw):
        p = subprocess.Popen(cmd, **kw)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        time.sleep(0.4)
        return p

    @staticmethod
    def _acusados():
        """pids que processos_sobrando() acusa agora (a máquina pode ter uma sessão de verdade rodando)."""
        import re as _re
        return {int(n) for _g, t in jtxau.processos_sobrando() for n in _re.findall(r"pid (\d+)", t)}

    def _aqui(self, pasta):
        antes = jtxau.AQUI
        jtxau.AQUI = pasta
        self.addCleanup(setattr, jtxau, "AQUI", antes)

    def test_editor_com_o_nome_do_script_nao_e_falso_positivo(self):
        self._aqui(self.tmp.resolve())
        if not shutil.which("bash"):
            self.skipTest("sem bash (exec -a)")
        p = self._lancar("bash", "-c", f'exec -a "vim {self.tmp}/JDesk.py" sleep 20')
        self.assertNotIn(p.pid, self._acusados())

    def test_script_do_jdev_rodando_e_acusado(self):
        self._aqui(self.tmp.resolve())
        (self.tmp / "JDesk.py").write_text("import time\ntime.sleep(20)\n")
        p = self._lancar(sys.executable, str(self.tmp.resolve() / "JDesk.py"))
        self.assertIn(p.pid, self._acusados())

    def test_script_homonimo_de_outra_pasta_nao_conta(self):
        self._aqui(self.tmp.resolve() / "jdev")
        outra = self.tmp / "outra"
        outra.mkdir()
        (outra / "JDesk.py").write_text("import time\ntime.sleep(20)\n")
        p = self._lancar(sys.executable, str(outra / "JDesk.py"))
        self.assertNotIn(p.pid, self._acusados())

    def test_picom_orfao_e_acusado_e_picom_com_pai_vivo_nao(self):
        self._aqui(self.tmp.resolve())
        picom = self.tmp / "picom"
        shutil.copy(shutil.which("sleep"), picom)
        filho = self._lancar(str(picom), "20")               # nosso filho: pai vivo
        self.assertNotIn(filho.pid, self._acusados())
        arq = self.tmp / "orfao.pid"
        subprocess.run(["sh", "-c", f"({picom} 20 >/dev/null 2>&1 & echo $! > {arq})"], check=True)
        time.sleep(0.5)
        orfao = int(arq.read_text())
        self.addCleanup(lambda: subprocess.run(["kill", str(orfao)], stderr=subprocess.DEVNULL))
        if jtxau._ppid(str(orfao)) != 1:
            self.skipTest("este ambiente não reparenta órfãos para o pid 1")
        self.assertIn(orfao, self._acusados())


class TestSaida(Base):
    def rodar(self, *args, **env):
        e = {**os.environ, "XDG_CACHE_HOME": str(self.tmp), "HOME": str(self.tmp),
             "TERM": "xterm", **env}
        with com_prazo(20):
            return subprocess.run([sys.executable, str(RAIZ / "jcore" / "jtxau.py"), *args],
                                  env=e, capture_output=True, text=True, timeout=15).stdout

    def test_log_com_escape_nao_vaza_pro_tty(self):
        (self.tmp / "jwm.log").write_text(
            "2026-01-01 10:00:00 WARNING app disse \x1b[2J\x1b[41mVERMELHO\x1b[0m e \rSOBRESCREVEU\n")
        out = self.rodar()
        self.assertIn("VERMELHO", out)
        self.assertNotIn("\x1b[2J", out)
        self.assertNotIn("\r", out)

    def test_largura_minima_cabe(self):
        out = self.rodar("--largura", "20")
        self.assertTrue(out.strip())
        self.assertLessEqual(max(len(l) for l in out.splitlines()), 20)

    def test_largura_absurda_nao_vira_so_margem(self):
        out = self.rodar(COLUMNS="100000")
        self.assertLess(len(out), 20000)

    def test_log_fifo_nao_trava_a_despedida(self):
        os.mkfifo(self.tmp / "jwm.log")
        self.assertIn("sessão encerrada", self.rodar())

    def test_log_xorg_explicito(self):
        x = self.tmp / "x.log"
        x.write_text("(EE) deu ruim no driver\n")
        self.assertIn("deu ruim no driver", self.rodar("--log-xorg", str(x)))

    def test_log_grande_de_verdade_e_rapido(self):
        with open(self.tmp / "jwm.log", "wb") as f:
            f.write(b"2026-01-01 10:00:00 INFO ocupado\n" * 400000)   # ~13 MB
        t0 = time.monotonic()
        self.rodar()
        self.assertLess(time.monotonic() - t0, 5)


if __name__ == "__main__":
    unittest.main()
