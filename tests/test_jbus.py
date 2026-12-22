"""jbus: barramento da sessão (registro, entrega com ack e quedas para o comportamento antigo)."""
import io
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
import jcore.jipc as jipc  # noqa: E402
try:
    import jcore.JCode as JCode
except ImportError:
    JCode = None


def esperar(cond, seg=3.0):
    fim = time.monotonic() + seg
    while time.monotonic() < fim:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        for k in ("JBUS", "JDESK_SOCK", "JDESK_TOKEN", "JDESK_PANE"):
            os.environ.pop(k, None)

    def subir(self):
        p = subprocess.Popen([sys.executable, os.path.join(RAIZ, "jcore", "jipc.py"), "barramento"],
                             stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(p.terminate)
        self.assertTrue(esperar(lambda: jipc._pedir({"cmd": "list"}, 0.3).get("ok")))
        return p

    def registrar(self, *a, **kw):
        r = jipc.registrar(*a, **kw)
        self.addCleanup(r.parar)
        self.assertTrue(esperar(lambda: any(p["name"] == a[0] for p in jipc.quem())))
        return r


class TestBarramento(Base):
    def test_registro_e_saida(self):
        self.subir()
        r = self.registrar("jfiles")
        self.assertEqual(jipc.quem()[0]["pid"], os.getpid())
        r.parar()
        # o Receptor fica preso no recv: a saída real é o processo fechar o socket
        p = subprocess.Popen([sys.executable, "-c",
                              "import jcore.jipc as jipc,time; jipc.registrar('jplayer'); time.sleep(30)"], cwd=RAIZ)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.assertTrue(esperar(lambda: any(x["name"] == "jplayer" for x in jipc.quem())))
        p.kill()
        p.wait()
        self.assertTrue(esperar(lambda: not any(x["name"] == "jplayer" for x in jipc.quem())))

    def test_pid_morto_e_descartado(self):
        self.subir()
        morto = subprocess.Popen([sys.executable, "-c", "pass"])
        morto.wait()
        r = jipc.Receptor("fantasma", lambda m: None, destino=jipc.destino_barramento,
                          extra={"pid": morto.pid, "caps": ["open"]})
        r.iniciar()
        self.addCleanup(r.parar)
        time.sleep(0.5)
        self.assertEqual(jipc.quem(), [])
        self.assertEqual(jipc.abrir("/x.py"), "")

    def test_token_errado_e_recusado(self):
        self.subir()
        _, porta, _ = jipc.destino_barramento()
        with socket.create_connection(("127.0.0.1", porta), timeout=2) as c:
            c.sendall(b'{"cmd":"list","token":"errado"}\n')
            self.assertEqual(c.recv(10), b"")

    def test_arquivo_privado_instancia_unica_e_arquivo_velho(self):
        p = self.subir()
        arq = jipc._arquivo()
        self.assertEqual(stat.S_IMODE(os.stat(arq).st_mode), 0o600)
        antes = jipc.destino_barramento()
        self.assertEqual(jipc.servir(), 0)  # já há um vivo: sai sem tocar no arquivo
        self.assertEqual(jipc.destino_barramento(), antes)
        p.kill()  # deixa o arquivo velho para trás
        p.wait()
        self.assertEqual(jipc.quem(), [])
        self.subir()
        self.assertNotEqual(jipc.destino_barramento(), antes)

    def test_quem_nao_confirma_nao_conta_como_entregue(self):
        self.subir()
        self.registrar("jcode", lambda m: time.sleep(3), caps=("open",))
        inicio = time.monotonic()
        self.assertEqual(jipc.abrir("/x.py"), "")
        self.assertLess(time.monotonic() - inicio, 2.5)


@unittest.skipIf(JCode is None, "sem as dependências do JCode")
class TestJCode(Base):
    def rodar(self, *args):
        saida = io.StringIO()
        with mock.patch.object(sys, "argv", ["jcode", *args]), mock.patch.object(JCode, "editar") as ed, \
                mock.patch.object(JCode, "ignorar_sequencias_modificadas"), redirect_stdout(saida):
            JCode.main()
        return ed, saida.getvalue()

    def test_segundo_jcode_entrega_para_o_primeiro(self):
        self.subir()
        pedidos = []
        self.registrar("jcode", lambda m: pedidos.append(m["path"]), caps=("open",))
        ed, saida = self.rodar("arq.py")
        ed.assert_not_called()
        self.assertEqual(pedidos, [os.path.abspath("arq.py")])
        self.assertIn("enviado", saida)
        ed, _ = self.rodar("--novo", "outro.py")
        ed.assert_called_once_with("outro.py")
        self.assertEqual(len(pedidos), 1)

    def test_so_entra_na_fila_com_alteracao_pendente(self):
        self.addCleanup(JCode.PEDIDOS.clear)
        msg = {"cmd": "open", "path": "/x.py"}
        with mock.patch.object(JCode, "SUJO", lambda: False):
            self.assertEqual(JCode._receber(msg), "aberto")
        with mock.patch.object(JCode, "SUJO", lambda: True):
            self.assertEqual(JCode._receber(msg), "fila")

    def test_sem_barramento_abre_como_antes(self):
        ed, _ = self.rodar("arq.py")
        ed.assert_called_once_with("arq.py")
        ed, saida = self.rodar()
        ed.assert_not_called()
        self.assertIn("Uso:", saida)


class TestSemBarramento(Base):
    def test_cliente_devolve_vazio_sem_erro(self):
        self.assertEqual(jipc.abrir("/x.py"), "")
        self.assertEqual(jipc.quem(), [])
        self.assertIsNone(jipc.registrar("jfiles"))


if __name__ == "__main__":
    unittest.main()
