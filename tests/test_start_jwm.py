"""start-jwm com um startx falso: sessão que sobe, sai, falha e é interrompida."""
import os
import pty
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

STARTX_FALSO = """#!/bin/sh
echo "$$" > "$FAKE_DIR/startx.pid"
echo "args: $*" > "$FAKE_DIR/startx.args"
if [ -t 0 ]; then echo tty > "$FAKE_DIR/startx.stdin"; else echo notty > "$FAKE_DIR/startx.stdin"; fi
echo "linha do xorg"
[ -n "${FAKE_SAIDA:-}" ] && exec sleep "$FAKE_SAIDA"
exit "${FAKE_CODIGO:-0}"
"""


def _tem_xlib():
    return subprocess.run([sys.executable, "-c", "import Xlib"],
                          capture_output=True).returncode == 0


@unittest.skipUnless(shutil.which("sh") and _tem_xlib(), "precisa de sh e python-xlib")
class TestStartJwm(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = self.tmp / "JDev"
        self.app.mkdir()
        for nome in ("start-jwm", "jdev-python", "jcore/jtxau.py", "jcore/jtheme.py"):
            (self.app / nome).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(RAIZ / nome, self.app / nome)
        (self.app / "jwm-session").write_text("#!/bin/sh\n")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        sx = self.bin / "startx"
        sx.write_text(STARTX_FALSO)
        sx.chmod(0o755)
        self.home = self.tmp / "home"
        (self.home / ".cache").mkdir(parents=True)
        self.env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.home),
                    "FAKE_DIR": str(self.tmp), "TERM": "xterm", "LANG": "C.UTF-8"}

    def rodar(self, extra=None, prazo=20, **kw):
        env = {**self.env, **(extra or {})}
        return subprocess.run(["sh", str(self.app / "start-jwm")], env=env,
                              capture_output=True, text=True, timeout=prazo,
                              stdin=subprocess.DEVNULL, **kw)

    def test_sessao_normal_sai_com_zero_e_faz_despedida(self):
        r = self.rodar()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sessão encerrada", r.stdout)
        self.assertNotIn("linha do xorg", r.stdout)        # a saída do X vai pro log
        log = (self.home / ".cache/jdev/xorg-sessao.log").read_text()
        self.assertIn("linha do xorg", log)

    def test_codigo_de_saida_preservado(self):
        r = self.rodar({"FAKE_CODIGO": "3"})
        self.assertEqual(r.returncode, 3)
        self.assertIn("código 3", r.stdout)

    def test_log_do_jwm_em_fifo_nao_trava(self):
        os.mkfifo(self.home / ".cache/jwm.log")
        r = self.rodar(prazo=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sessão encerrada", r.stdout)

    def test_log_do_xorg_que_e_pasta_nao_impede_a_sessao(self):
        (self.home / ".cache/jdev/xorg-sessao.log").mkdir(parents=True)
        r = self.rodar()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "startx.pid").exists())     # o startx rodou
        self.assertNotIn("Is a directory", r.stderr)

    def test_sem_home_nao_morre_no_set_u(self):
        env = {k: v for k, v in self.env.items() if k != "HOME"}
        env["XDG_CACHE_HOME"] = str(self.home / ".cache")
        r = subprocess.run(["sh", str(self.app / "start-jwm")], env=env, capture_output=True,
                           text=True, timeout=20, stdin=subprocess.DEVNULL)
        self.assertNotIn("parameter not set", r.stderr)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "startx.pid").exists())

    def test_log_do_xorg_grande_e_girado(self):
        pasta = self.home / ".cache/jdev"
        pasta.mkdir(parents=True)
        (pasta / "xorg-sessao.log").write_bytes(b"x" * (1 << 20) + b"y" * 10)
        r = self.rodar()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((pasta / "xorg-sessao.log.1").exists())
        self.assertLess((pasta / "xorg-sessao.log").stat().st_size, 1000)

    def test_log_girado_no_meio_da_sessao_aparece_na_despedida(self):
        # o "startx" falso troca o jwm.log por outro arquivo maior e escreve um erro nele
        (self.home / ".cache/jwm.log").write_text("x" * 20)
        sx = self.bin / "startx"
        sx.write_text(STARTX_FALSO.replace('echo "linha do xorg"', f'''
printf 'abc\\n2026-01-01 10:00:00 ERROR JDesk caiu demais e foi desistido\\nJDesk caiu demais\\n' > "{self.home}/.cache/novo.log"
mv "{self.home}/.cache/novo.log" "{self.home}/.cache/jwm.log"'''))
        r = self.rodar()
        self.assertIn("JDesk caiu demais", r.stdout)

    def test_startx_recebe_o_terminal_como_entrada(self):
        mestre, escravo = pty.openpty()
        try:
            p = subprocess.run(["sh", str(self.app / "start-jwm")], env=self.env,
                               stdin=escravo, capture_output=True, timeout=20)
        finally:
            os.close(mestre)
            os.close(escravo)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual((self.tmp / "startx.stdin").read_text().strip(), "tty")

    def test_term_no_start_jwm_encerra_o_startx_e_mostra_a_despedida(self):
        proc = subprocess.Popen(["sh", str(self.app / "start-jwm")],
                                env={**self.env, "FAKE_SAIDA": "60"},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        pidfile = self.tmp / "startx.pid"
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text().strip():
                break
            time.sleep(0.1)
        pid_x = int(pidfile.read_text())
        time.sleep(0.3)
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=15)
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):         # o startx não ficou órfão
            os.kill(pid_x, 0)
        self.assertIn("sessão encerrada", out)
        self.assertNotEqual(proc.returncode, 0)

    def test_help_continua_funcionando(self):
        r = subprocess.run(["sh", str(self.app / "start-jwm"), "--help"], env=self.env,
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0)
        for opcao in ("--desk", "--bare", "--no-ui"):
            self.assertIn(opcao, r.stdout)

    def test_opcao_invalida_nao_sobe_sessao(self):
        for args in (["--xyz"], ["--desk", "--bare"], ["--desk", "--no-ui"], ["--bare", "--xyz"]):
            with self.subTest(args=args):
                r = subprocess.run(["sh", str(self.app / "start-jwm"), *args], env=self.env,
                                   capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertFalse((self.tmp / "startx.pid").exists())

    def test_argumentos_repassados_ao_startx(self):
        self.rodar_args = subprocess.run(["sh", str(self.app / "start-jwm"), "--no-ui"],
                                         env=self.env, capture_output=True, text=True,
                                         timeout=20, stdin=subprocess.DEVNULL)
        self.assertIn("--no-ui", (self.tmp / "startx.args").read_text())


if __name__ == "__main__":
    unittest.main()
