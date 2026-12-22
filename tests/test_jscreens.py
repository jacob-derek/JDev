"""Testes do JScreens (parte sem Tk): foto do estado, config, aplicar (jcrtc mockado), encaixar monitores."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _paths  # noqa: F401
import JScreens as J

CFG = {"versao": 1, "saidas": {
    "HDMI-1": {"ativa": True, "modo": "1600x900", "taxa": 60.0, "rotacao": "normal", "x": 0, "y": 0, "primaria": True},
    "VGA-1": {"ativa": True, "modo": "1600x900", "taxa": 60.0, "rotacao": "right", "x": 1600, "y": 0, "primaria": False},
}}


def _saidas():
    """O mesmo estado que o xrandr descrevia antes: HDMI-1 principal, VGA-1 girado, DP-1 desconectado."""
    return [
        J.Saida("HDMI-1", conectada=True, ativa=True, primaria=True, x=0, y=0, w=1600, h=900,
                modo="1600x900", taxa=60.0),
        J.Saida("VGA-1", conectada=True, ativa=True, x=1600, y=0, w=900, h=1600, rotacao="right",
                modo="1600x900", taxa=60.0),
        J.Saida("DP-1"),
    ]


class TestEstado(unittest.TestCase):
    def test_tamanho_efetivo(self):
        self.assertEqual(J.tamanho_efetivo("1600x900", "normal"), (1600, 900))
        self.assertEqual(J.tamanho_efetivo("1600x900", "left"), (900, 1600))
        self.assertEqual(J.tamanho_efetivo("1600x900", "inverted"), (1600, 900))
        self.assertEqual(J.tamanho_efetivo(None, "normal"), (0, 0))

    def test_foto_do_estado(self):
        cfg = J.config_de_saidas(_saidas())
        self.assertEqual(cfg["versao"], J.VERSAO)
        self.assertEqual(set(cfg["saidas"]), {"HDMI-1", "VGA-1"})      # desconectada fica de fora
        self.assertTrue(cfg["saidas"]["HDMI-1"]["primaria"])
        self.assertEqual(cfg["saidas"]["VGA-1"]["rotacao"], "right")
        self.assertEqual(cfg["saidas"]["VGA-1"]["x"], 1600)


class TestAplicar(unittest.TestCase):
    """aplicar_config e so a casca do JScreens: o motor e o jcrtc (mockado aqui; sem X e sem subprocess)."""

    @staticmethod
    def _resultado(avisos=(), passos=()):
        return J.jcrtc.Resultado(foto=None, plano=None, passos=list(passos), avisos=list(avisos))

    def test_aplica_pelo_jcrtc_e_devolve_0(self):
        dpy, msgs = mock.MagicMock(), []
        res = self._resultado(avisos=["VGA-1: modo 1600x900 criado"], passos=[("tela", 2500, 1600, 661, 423)])
        with mock.patch.object(J.jcrtc, "aplicar", return_value=res) as ap:
            self.assertEqual(J.aplicar_config(CFG, dpy=dpy, log=msgs.append), 0)
        ap.assert_called_once_with(dpy, dpy.screen().root, CFG)
        self.assertIn("VGA-1: modo 1600x900 criado", msgs)
        self.assertTrue(any(m.startswith("ok: 1 passo(s)") and "tela 2500x1600" in m for m in msgs))
        dpy.close.assert_not_called()             # dpy emprestado: quem abriu e quem fecha

    def test_sem_passos_diz_que_ja_estava_assim(self):
        msgs = []
        with mock.patch.object(J.jcrtc, "aplicar", return_value=self._resultado()):
            self.assertEqual(J.aplicar_config(CFG, dpy=mock.MagicMock(), log=msgs.append), 0)
        self.assertIn("tela ja estava assim", msgs[-1])

    def test_config_recusada_devolve_2(self):
        msgs = []
        with mock.patch.object(J.jcrtc, "aplicar", side_effect=J.jcrtc.JCrtcRecusa("desligaria tudo")):
            self.assertEqual(J.aplicar_config(CFG, dpy=mock.MagicMock(), log=msgs.append), 2)
        self.assertTrue(msgs[0].startswith("recusado:"))

    def test_falha_do_motor_devolve_3(self):
        msgs = []
        with mock.patch.object(J.jcrtc, "aplicar", side_effect=J.jcrtc.JCrtcErro("driver recusou")):
            self.assertEqual(J.aplicar_config(CFG, dpy=mock.MagicMock(), log=msgs.append), 3)
        self.assertTrue(msgs[0].startswith("FALHOU:"))

    def test_abre_e_fecha_o_proprio_display(self):
        dpy = mock.MagicMock()
        with mock.patch.object(J, "_abrir_x", return_value=(dpy, dpy.screen().root)), \
                mock.patch.object(J.jcrtc, "aplicar", return_value=self._resultado()):
            self.assertEqual(J.aplicar_config(CFG, log=lambda m: None), 0)
        dpy.close.assert_called_once_with()

    def test_sem_display_devolve_3(self):
        with mock.patch.object(J, "_abrir_x", side_effect=J.jcrtc.JCrtcErro("nao consegui abrir o display X")):
            self.assertEqual(J.aplicar_config(CFG, log=lambda m: None), 3)

    def test_nenhum_subprocess_no_caminho_de_aplicar(self):
        with mock.patch("subprocess.run", side_effect=AssertionError("subprocess")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("subprocess")), \
                mock.patch.object(J.jcrtc, "aplicar", return_value=self._resultado()):
            self.assertEqual(J.aplicar_config(CFG, dpy=mock.MagicMock(), log=lambda m: None), 0)


class TestConfig(unittest.TestCase):
    def test_salvar_e_carregar(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x" / "screens.json"
            J.salvar_config(CFG, p)
            self.assertEqual(J.carregar_config(p), CFG)

    def test_invalido_devolve_none(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            self.assertIsNone(J.carregar_config(p))
            p.write_text("nao e json", encoding="utf-8")
            self.assertIsNone(J.carregar_config(p))
            p.write_text('{"saidas": 3}', encoding="utf-8")
            self.assertIsNone(J.carregar_config(p))


class TestGeometria(unittest.TestCase):
    def test_encaixa_na_borda_e_no_topo(self):
        x, y = J.encaixar((1610, 12, 900, 1600), [(0, 0, 1600, 900)], 40)
        self.assertEqual((x, y), (1600, 0))

    def test_longe_nao_mexe(self):
        self.assertEqual(J.encaixar((3000, 500, 900, 900), [(0, 0, 1600, 900)], 40), (3000, 500))

    def test_sobreposicao_empurra_para_fora(self):
        x, y = J.sem_sobreposicao((1200, 0, 900, 900), [(0, 0, 1600, 900)])
        self.assertFalse(J._cruza((x, y, 900, 900), (0, 0, 1600, 900)))

    def test_encostam(self):
        self.assertTrue(J.encostam((0, 0, 1600, 900), (1600, 100, 900, 1600)))
        self.assertFalse(J.encostam((0, 0, 1600, 900), (1700, 0, 900, 900)))
        self.assertFalse(J.encostam((0, 0, 1600, 900), (1600, 900, 900, 900)))   # so a quina

    def test_juntar_fecha_vao(self):
        r = J.juntar({"A": (0, 0, 1600, 900), "B": (1900, 0, 900, 1600)})
        self.assertTrue(J.encostam(r["A"], r["B"]))
        self.assertFalse(J._cruza(r["A"], r["B"]))

    def test_juntar_nao_mexe_no_que_ja_encosta(self):
        r = {"A": (0, 0, 1600, 900), "B": (1600, 0, 900, 1600)}
        self.assertEqual(J.juntar(r), r)

    def test_juntar_diagonal(self):
        r = J.juntar({"A": (0, 0, 1600, 900), "B": (1600, 900, 900, 900)})      # so se tocam na quina
        self.assertTrue(J.encostam(r["A"], r["B"]))

    def test_alinhar(self):
        rects = {"A": (0, 0, 1600, 900), "B": (1600, 120, 900, 1600)}
        self.assertEqual(J.alinhar("B", rects, "inicio"), (1600, 0))
        self.assertEqual(J.alinhar("B", rects, "fim"), (1600, -700))
        self.assertEqual(J.alinhar("B", rects, "centro"), (1600, -350))


class TestCli(unittest.TestCase):
    def test_apply_sem_config_devolve_2(self):
        import os
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"JSCREENS_CONFIG": str(Path(d) / "nao.json")}):
                self.assertEqual(J.main(["--apply"]), 2)


if __name__ == "__main__":
    unittest.main()
