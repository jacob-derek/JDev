"""JScreens usando o jcrtc: sem X, sem Tk (funcoes soltas e o App montado "a seco")."""
import ast
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "tools"))
import jcore.jcrtc as jcrtc  # noqa: E402
import JScreens  # noqa: E402


def saida_vga():
    return jcrtc.Saida(nome="VGA-1", conectada=True, ativa=True, primaria=True, x=0, y=0, w=1600, h=900,
                       modo="1600x900", taxa=60.0, modos={"1600x900": [60.0]})


def resultado(avisos=()):
    return NS(foto="FOTO", plano=None, passos=[("tela", 1, 1, 1, 1)], avisos=list(avisos))


class TesteSemSubprocessDeXrandr(unittest.TestCase):
    def test_nenhuma_chamada_de_subprocess_com_xrandr_ou_cvt(self):
        arvore = ast.parse((RAIZ / "tools" / "JScreens.py").read_text(encoding="utf-8"))
        for no in ast.walk(arvore):
            if isinstance(no, ast.Call) and isinstance(no.func, ast.Attribute) \
                    and no.func.attr in ("run", "Popen", "call", "check_call", "check_output"):
                textos = {n.value for n in ast.walk(no) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
                self.assertFalse(textos & {"xrandr", "cvt"}, f"linha {no.lineno}: chama xrandr/cvt")

    def test_funcoes_do_motor_antigo_sairam(self):
        for nome in ("rodar", "garantir_modos"):
            self.assertFalse(hasattr(JScreens, nome), nome)
        self.assertFalse(hasattr(JScreens.App, "_query"))


class TesteAplicarConfig(unittest.TestCase):
    def setUp(self):
        self._aplicar = jcrtc.aplicar
        self.logs = []
        self.dpy = NS(screen=lambda: NS(root="RAIZ"))

    def tearDown(self):
        jcrtc.aplicar = self._aplicar

    def test_ok_devolve_0_e_loga_avisos(self):
        jcrtc.aplicar = lambda d, r, c: resultado(["VGA-1: modo 1280x720 criado (1280x720_60.00)"])
        self.assertEqual(JScreens.aplicar_config({}, dpy=self.dpy, log=self.logs.append), 0)
        self.assertIn("criado", self.logs[0])
        self.assertTrue(self.logs[-1].startswith("ok:"))

    def test_recusa_devolve_2(self):
        def rec(d, r, c): raise jcrtc.JCrtcRecusa("a config desligaria todos os monitores")
        jcrtc.aplicar = rec
        self.assertEqual(JScreens.aplicar_config({}, dpy=self.dpy, log=self.logs.append), 2)
        self.assertIn("recusado", self.logs[0])

    def test_falha_devolve_3(self):
        def falha(d, r, c): raise jcrtc.JCrtcErro("RandR falhou")
        jcrtc.aplicar = falha
        self.assertEqual(JScreens.aplicar_config({}, dpy=self.dpy, log=self.logs.append), 3)
        self.assertIn("FALHOU", self.logs[0])

    def test_sem_xlib_ou_display_e_falha_clara_e_nao_cai_no_xrandr(self):
        antes = JScreens._abrir_x
        def sem_x(): raise jcrtc.JCrtcErro("nao consegui abrir o display X: DisplayConnectionError")
        JScreens._abrir_x = sem_x
        try:
            self.assertEqual(JScreens.aplicar_config({}, log=self.logs.append), 3)
        finally:
            JScreens._abrir_x = antes
        self.assertIn("display X", self.logs[0])


class TesteMain(unittest.TestCase):
    def setUp(self):
        self._abrir, self._ler, self._aplicar = JScreens._abrir_x, jcrtc.ler, jcrtc.aplicar
        self.fechou = []
        JScreens._abrir_x = lambda: (NS(close=lambda: self.fechou.append(1)), "RAIZ")

    def tearDown(self):
        JScreens._abrir_x, jcrtc.ler, jcrtc.aplicar = self._abrir, self._ler, self._aplicar
        os.environ.pop("JSCREENS_CONFIG", None)

    def test_show_le_pelo_jcrtc_e_fecha_a_conexao(self):
        jcrtc.ler = lambda d, r: NS(saidas=[saida_vga()])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = JScreens.main(["--show"])
        self.assertEqual(rc, 0)
        dados = json.loads(buf.getvalue())["saidas"]["VGA-1"]
        self.assertEqual((dados["modo"], dados["taxa"], dados["primaria"]), ("1600x900", 60.0, True))
        self.assertEqual(self.fechou, [1])

    def test_show_com_falha_do_jcrtc_da_3_com_mensagem(self):
        def falha(d, r): raise jcrtc.JCrtcErro("o servidor X nao tem a extensao RANDR")
        jcrtc.ler = falha
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = JScreens.main(["--show"])
        self.assertEqual(rc, 3)
        self.assertIn("RANDR", err.getvalue())

    def test_apply_usa_o_jcrtc(self):
        with tempfile.TemporaryDirectory() as d:
            arq = Path(d) / "screens.json"
            arq.write_text(json.dumps({"versao": 1, "saidas": {"VGA-1": {"ativa": True}}}))
            os.environ["JSCREENS_CONFIG"] = str(arq)
            chamadas = []
            jcrtc.aplicar = lambda dpy, raiz, cfg: chamadas.append(cfg) or resultado()
            with contextlib.redirect_stderr(io.StringIO()):
                rc = JScreens.main(["--apply"])
        self.assertEqual(rc, 0)
        self.assertEqual(chamadas[0]["saidas"]["VGA-1"]["ativa"], True)


class TesteAppADeco(unittest.TestCase):
    """App sem Tk: so os metodos que falam com o jcrtc."""
    def setUp(self):
        self._aplicar, self._reverter = jcrtc.aplicar, jcrtc.reverter
        self.app = object.__new__(JScreens.App)
        self.ditos, self.agendados, self.confirmou = [], [], []
        a = self.app
        a.dizer = self.ditos.append
        a.root = NS(after=lambda ms, f: self.agendados.append(f))
        a.config_atual = lambda: {"saidas": {}}
        a._x = lambda: ("DPY", "RAIZ")
        a._wallpaper = lambda: self.ditos.append("wallpaper")
        a.recarregar = lambda: None
        a._confirmar = lambda foto, cfg: self.confirmou.append((foto, cfg))

    def tearDown(self):
        jcrtc.aplicar, jcrtc.reverter = self._aplicar, self._reverter

    def test_sucesso_abre_a_confirmacao_com_a_foto(self):
        jcrtc.aplicar = lambda d, r, c: resultado()
        self.app.aplicar(salvar=True)
        self.assertEqual(self.confirmou, [("FOTO", {"saidas": {}})])
        self.assertIn("wallpaper", self.ditos)

    def test_sem_salvar_nao_passa_cfg(self):
        jcrtc.aplicar = lambda d, r, c: resultado()
        self.app.aplicar()
        self.assertEqual(self.confirmou, [("FOTO", None)])

    def test_aviso_de_modo_aparece_na_barra(self):
        jcrtc.aplicar = lambda d, r, c: resultado(["VGA-1: nao consegui criar o modo 1280x720; usando automatico"])
        self.app.aplicar()
        self.assertIn("usando automatico", self.ditos[0])

    def test_recusa_mostra_na_tela_e_nao_confirma(self):
        def rec(d, r, c): raise jcrtc.JCrtcRecusa("a config desligaria todos os monitores; nada foi alterado")
        jcrtc.aplicar = rec
        self.app.aplicar()
        self.assertIn("recusado", self.ditos[0])
        self.assertEqual(self.confirmou, [])

    def test_falha_revertida_nao_recarrega_mas_nao_revertida_recarrega(self):
        for revertido, recarrega in ((True, False), (False, True)):
            self.agendados.clear()
            def falha(d, r, c, rv=revertido):
                e = jcrtc.JCrtcErro("falhou em CRTC 201: o driver recusou")
                e.revertido = rv
                raise e
            jcrtc.aplicar = falha
            self.app.aplicar()
            self.assertIn("falhou", self.ditos[-1])
            self.assertEqual(bool(self.agendados), recarrega)
            self.assertEqual(self.confirmou, [])


if __name__ == "__main__":
    unittest.main()
