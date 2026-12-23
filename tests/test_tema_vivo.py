"""JBar e painel central acompanham a troca de tema sem reiniciar a sessão (tkinter de mentira, sem tela)."""
import contextlib
import importlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


def _stub_tk():
    tk = types.ModuleType("tkinter")

    class Canvas:
        def __init__(self, *a, **k):
            pass

    class Toplevel(Canvas):
        pass

    tk.Canvas, tk.Toplevel, tk.TclError = Canvas, Toplevel, type("TclError", (Exception,), {})
    tk.BOTH, tk.X = "b", "x"
    fonte = types.ModuleType("tkinter.font")
    fonte.Font = lambda **k: None
    fonte.families = lambda: []
    tk.font = fonte
    sys.modules.update({"tkinter": tk, "tkinter.font": fonte})


try:
    import tkinter  # noqa: F401
except ImportError:
    _stub_tk()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jcore.jtheme as jtheme  # noqa: E402
import jcore.JBar as JBar  # noqa: E402


class BarraFalsa(JBar.StatusBar):
    """StatusBar sem Tk: só o que o tema ao vivo usa."""
    def __init__(self, solo=False):
        self.solo = solo
        self.painel = None
        self.estado = {}
        self._tema_mtime = JBar._tema_mtime()
        self._tema_rev = None
        self._sig = "assinatura"
        self._hover = None
        self._hits = []
        self.fundos, self.renders, self.capsulas = [], [], []

    def configure(self, **k):
        self.fundos.append(k.get("bg"))

    def winfo_toplevel(self):
        return types.SimpleNamespace(configure=lambda **k: self.fundos.append(("topo", k.get("bg"))))

    def _render(self, force=False):
        self.renders.append(force)

    def _medir(self, segs, clock=False):
        return 10

    def _texto(self, *a, **k):
        return 0

    def _capsula(self, x1, x2, y1, y2, cor):
        self.capsulas.append(cor)


class PainelFalso:
    def __init__(self):
        self.fechado = False

    def fechar(self):
        self.fechado = True


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("JTHEME", None)
        self.original = jtheme.NOME
        self.addCleanup(self._restaurar)
        self.grava("tokyonight")
        JBar.recarregar_paleta()

    def _restaurar(self):
        self.grava(self.original)
        JBar.recarregar_paleta()

    def grava(self, nome):
        arq = Path(self.tmp.name) / "jdev" / "theme"
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text(nome + "\n", encoding="utf-8")
        st = arq.stat()
        os.utime(arq, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))   # mtime sempre diferente do anterior


class TestPaleta(Base):
    def test_troca_de_tema_atualiza_jbar_e_painel(self):
        jpopup = JBar.jpopup               # None se o jpopup não importou (ex.: tkinter de mentira)
        self.grava("gruvbox")
        self.assertTrue(JBar.recarregar_paleta())
        novo = jtheme.THEMES["gruvbox"]
        self.assertEqual(JBar.PILL_BG, novo["bg_alt"])
        self.assertEqual(JBar.BAR_BG, novo["bg_deep"])
        self.assertEqual(JBar.HOVER, JBar.PILL_HOVER)
        if jpopup is not None:
            self.assertEqual(jpopup.PILL_BG, novo["bg_alt"])
            self.assertEqual(jpopup.BAR_BG, novo["bg_deep"])
            self.assertEqual(jpopup.COR_GATO_CINZA["B"], JBar.FG)
        self.assertEqual(JBar.StatusBar.COR_GATO["B"], JBar.FG)

    def test_jpopup_acompanha_mesmo_com_o_jtheme_trocado_no_meio(self):
        """Outro teste pode ter recolocado o módulo jtheme em sys.modules: a JBar passa o dela pro painel."""
        jpopup = JBar.jpopup
        if jpopup is None:
            self.skipTest("jpopup não importou neste ambiente")
        outro = importlib.util.module_from_spec(importlib.util.spec_from_file_location(
            "jtheme", Path(jtheme.__file__)))
        outro.__spec__.loader.exec_module(outro)
        with mock.patch.dict(sys.modules, {"jtheme": outro}), mock.patch.object(jpopup, "jtheme", jtheme):
            self.grava("gruvbox")
            JBar.recarregar_paleta()
            self.assertEqual(jpopup.PILL_BG, outro.THEMES["gruvbox"]["bg_alt"])

    def test_sem_mudanca_devolve_false(self):
        self.grava("gruvbox")
        JBar.recarregar_paleta()
        self.assertFalse(JBar.recarregar_paleta())

    def test_variavel_jtheme_nao_trava_a_recarga(self):
        with mock.patch.dict(os.environ, {"JTHEME": "acme"}):
            self.grava("gruvbox")
            JBar.recarregar_paleta()
        self.assertEqual(JBar.PILL_BG, jtheme.THEMES["gruvbox"]["bg_alt"])

    def test_tema_quebrado_nao_derruba_a_barra(self):
        antes = JBar.PILL_BG
        with mock.patch.object(importlib, "reload", side_effect=SyntaxError("quebrou")), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(JBar.recarregar_paleta())
        self.assertEqual(JBar.PILL_BG, antes)

    def test_pilula_usa_a_cor_do_tema_de_agora(self):
        barra = BarraFalsa()
        self.grava("gruvbox")
        JBar.recarregar_paleta()
        barra._pilula(0, 0, 20, [("a", "#ffffff", False)])
        self.assertEqual(barra.capsulas[-1], jtheme.THEMES["gruvbox"]["bg_alt"])


class TestBarra(Base):
    def test_recarregar_repinta_e_fecha_o_painel(self):
        barra = BarraFalsa()
        barra.painel = painel = PainelFalso()
        self.grava("gruvbox")
        barra.recarregar_tema()
        self.assertTrue(painel.fechado)
        self.assertIsNone(barra.painel)
        self.assertEqual(barra.fundos, [jtheme.THEMES["gruvbox"]["bg_deep"]])
        self.assertIsNone(barra._sig)
        self.assertEqual(barra.renders, [True])

    def test_barra_solo_pinta_tambem_a_janela(self):
        barra = BarraFalsa(solo=True)
        self.grava("gruvbox")
        barra.recarregar_tema()
        self.assertIn(("topo", jtheme.THEMES["gruvbox"]["bg_deep"]), barra.fundos)

    def test_nada_mudou_nao_repinta(self):
        barra = BarraFalsa()
        barra.painel = painel = PainelFalso()
        barra.recarregar_tema()
        self.assertFalse(painel.fechado)
        self.assertEqual(barra.renders, [])

    def test_arquivo_do_tema_regravado_dispara(self):
        barra = BarraFalsa()
        barra._checar_tema()
        self.assertEqual(barra.renders, [])
        self.grava("gruvbox")
        barra._checar_tema()
        self.assertEqual(barra.renders, [True])
        barra._checar_tema()                       # sem nova gravação: não repete
        self.assertEqual(barra.renders, [True])

    def test_contador_do_jwm_dispara_mas_a_primeira_leitura_nao(self):
        barra = BarraFalsa()
        barra.estado = {"tema_rev": 4}
        barra._checar_tema()
        self.assertEqual(barra._tema_rev, 4)
        self.assertEqual(barra.renders, [])        # primeira leitura só anota
        barra.estado = {"tema_rev": 5}
        with mock.patch.object(JBar, "recarregar_paleta", return_value=True) as rec:
            barra._checar_tema()
        rec.assert_called_once()
        self.assertEqual(barra.renders, [True])

    def test_estado_sem_contador_e_ignorado(self):
        barra = BarraFalsa()
        barra.estado = {}
        barra._checar_tema()
        self.assertEqual(barra.renders, [])


class TestJwmPublicaContador(unittest.TestCase):
    def test_write_state_inclui_tema_rev(self):
        try:
            import jcore.JWM as JWM
        except Exception as e:            # sem python-xlib neste ambiente
            self.skipTest(f"JWM indisponível: {e!r}")
        with tempfile.TemporaryDirectory() as d:
            alvo = Path(d) / "jwm-state.json"
            ws = types.SimpleNamespace(next_orient="h", clients=[])
            falso = types.SimpleNamespace(clients={}, active=None, workspaces=[ws], current_ws=0,
                                          bar_visible=True, mode="normal", bar_solo=False,
                                          tema_rev=7, _state_json="")
            with mock.patch.object(JWM, "STATE_PATH", alvo):
                classe = next(v for v in vars(JWM).values()
                              if isinstance(v, type) and "_write_state" in vars(v))
                classe._write_state(falso)
            self.assertEqual(json.loads(alvo.read_text())["tema_rev"], 7)

    def test_jwm_recarrega_o_modulo_de_tema_do_pacote(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home}):
            import jcore.JWM as JWM
        falso = types.SimpleNamespace(
            clients={}, _pix_cache={}, _anim={}, tema_rev=0,
            _color=lambda cor: cor, _set_border=lambda _c: None,
            dpy=types.SimpleNamespace(flush=lambda: None),
            _write_state=lambda: None, _avisar=lambda *_args: None,
            _aplicar_wallpaper=mock.Mock(), _atualizar_raio_tpc=mock.Mock())
        with mock.patch.object(JWM.importlib, "reload", wraps=importlib.reload) as recarregar:
            JWM.JWM._aplicar_tema(falso)
        recarregar.assert_called_once_with(JWM._T)
        falso._aplicar_wallpaper.assert_called_once_with()
        falso._atualizar_raio_tpc.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
