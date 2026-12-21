"""Testes da parte pura do jcrtc (sem X, sem python-xlib): estruturas falsas no formato das respostas do RandR."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jcore.jcrtc as jcrtc  # noqa: E402


def res_falso(modos, saidas, crtcs=(200, 201, 202)):
    """modos: (id, nome, w, h, dot_clock, h_total, v_total, flags)."""
    ms = [NS(id=i, width=w, height=h, dot_clock=dc, h_total=ht, v_total=vt, flags=fl, name_length=len(n.encode()))
          for i, n, w, h, dc, ht, vt, fl in modos]
    nomes = b"".join(n.encode() for _i, n, *_r in modos)
    return NS(modes=ms, names=nomes, outputs=list(saidas), crtcs=list(crtcs),
              timestamp=10, config_timestamp=20)


def info_falso(nome, conectada, crtc, modos, preferidos=0, crtcs=(200, 201, 202)):
    return NS(name=nome.encode(), connection=0 if conectada else 1, crtc=crtc, modes=modos, num_preferred=preferidos,
              crtcs=list(crtcs))


def crtc_falso(x, y, w, h, modo, rot=1):
    return NS(x=x, y=y, width=w, height=h, mode=modo, rotation=rot)


MODOS = [
    (1, "1600x900_60.00", 1600, 900, 108_000_000, 1800, 1000, 0),     # modo criado (alias), 60.00
    (2, "1366x768", 1366, 768, 85_500_000, 1792, 798, 0),             # 59.79
    (3, "1366x768", 1366, 768, 72_000_000, 1500, 800, 0),             # 60.00 (mesmo nome, outra taxa)
    (4, "1920x1080i", 1920, 1080, 74_250_000, 2200, 1125, 0x10),      # entrelacado: 60.00
    (5, "1024x768", 1024, 768, 65_000_000, 1344, 806, 0),             # 60.00
]


class TesteTaxa(unittest.TestCase):
    def test_taxa_simples(self):
        self.assertEqual(jcrtc.taxa_do_modo(NS(dot_clock=108_000_000, h_total=1800, v_total=1000, flags=0)), 60.0)

    def test_entrelacado_e_doublescan(self):
        self.assertEqual(jcrtc.taxa_do_modo(NS(dot_clock=74_250_000, h_total=2200, v_total=1125, flags=0x10)), 60.0)
        self.assertEqual(jcrtc.taxa_do_modo(NS(dot_clock=27_000_000, h_total=900, v_total=250, flags=0x20)), 60.0)

    def test_sem_timings(self):
        self.assertEqual(jcrtc.taxa_do_modo(NS(dot_clock=1, h_total=0, v_total=0, flags=0)), 0.0)


class TesteNomes(unittest.TestCase):
    def test_separar(self):
        self.assertEqual(jcrtc.separar_nome("1600x900_60.00", 1600, 900), ("1600x900", "_60.00"))
        self.assertEqual(jcrtc.separar_nome("1920x1080i", 1920, 1080), ("1920x1080", "i"))
        self.assertEqual(jcrtc.separar_nome("estranho", 800, 600), ("800x600", ""))

    def test_rotacao(self):
        self.assertEqual([jcrtc.rotacao_de(b) for b in (1, 2, 4, 8, 2 | 16)],
                         ["normal", "left", "inverted", "right", "left"])
        self.assertEqual(jcrtc.reflexao_de(1 | 16 | 32), "xy")
        self.assertEqual(jcrtc.reflexao_de(1), "")

    def test_tabela_de_modos_divide_os_nomes(self):
        t = jcrtc.tabela_de_modos(res_falso(MODOS, []))
        self.assertEqual(t[1].nome, "1600x900_60.00")
        self.assertEqual(t[4].nome, "1920x1080i")
        self.assertEqual(t[5].nome, "1024x768")
        self.assertEqual(t[2].taxa, 59.79)


class TesteEstado(unittest.TestCase):
    def setUp(self):
        self.res = res_falso(MODOS, [100, 101, 102])
        self.infos = {
            100: info_falso("VGA-1", True, 200, [1, 5, 4], 0),                 # tem o modo criado; ativo nele
            101: info_falso("HDMI-1", True, 201, [2, 3, 5], 1),                # girado para a esquerda
            102: info_falso("DP-1", False, 0, []),                             # desconectado
        }
        self.crtcs = {200: crtc_falso(0, 0, 1600, 900, 1), 201: crtc_falso(1600, 0, 768, 1366, 2, rot=2)}
        self.est = jcrtc.montar_estado(self.res, self.infos, self.crtcs, 100, (2368, 1366), (8, 8, 32767, 32767))

    def test_vga(self):
        s = self.est.por_nome("VGA-1")
        self.assertTrue(s.conectada and s.ativa and s.primaria)
        self.assertEqual((s.x, s.y, s.w, s.h), (0, 0, 1600, 900))
        self.assertEqual((s.modo, s.taxa, s.rotacao), ("1600x900", 60.0, "normal"))
        self.assertEqual(s.alias, {"1600x900": "1600x900_60.00"})
        self.assertEqual(s.modos["1600x900"], [60.0])
        self.assertEqual(s.modos["1920x1080"], [60.0])
        self.assertEqual(s.xcrtc, 200)

    def test_hdmi_girado(self):
        s = self.est.por_nome("HDMI-1")
        self.assertFalse(s.primaria)
        self.assertEqual((s.x, s.y, s.w, s.h), (1600, 0, 768, 1366))      # tamanho ja com a rotacao
        self.assertEqual((s.rotacao, s.modo, s.taxa), ("left", "1366x768", 59.79))
        self.assertEqual(s.modos["1366x768"], [59.79, 60.0])              # taxas do mesmo nome agrupadas
        self.assertEqual((s.preferido, s.taxa_preferida), ("1366x768", 59.79))
        self.assertEqual(s.alias, {})

    def test_desconectada(self):
        s = self.est.por_nome("DP-1")
        self.assertFalse(s.conectada or s.ativa)
        self.assertEqual(s.modos, {})

    def test_monitores_compativel_com_jrandr(self):
        rects, prim, nomes = self.est.monitores()
        self.assertEqual(rects, [(0, 0, 1600, 900), (1600, 0, 768, 1366)])
        self.assertEqual(prim, (0, 0, 1600, 900))
        self.assertEqual(nomes, ("HDMI-1", "VGA-1"))

    def test_monitores_clone_nao_duplica(self):
        infos = dict(self.infos)
        infos[101] = info_falso("HDMI-1", True, 200, [2], 0)              # mesmo crtc do VGA (espelhado)
        est = jcrtc.montar_estado(self.res, infos, self.crtcs, 0, (1600, 900))
        rects, prim, _ = est.monitores()
        self.assertEqual(rects, [(0, 0, 1600, 900)])
        self.assertIsNone(prim)                                           # sem primaria definida

    def test_desconectada_mas_ativa_aparece_como_ativa(self):
        infos = dict(self.infos)
        infos[102] = info_falso("DP-1", False, 202, [])
        crtcs = dict(self.crtcs)
        crtcs[202] = crtc_falso(0, 0, 640, 480, 5)
        est = jcrtc.montar_estado(self.res, infos, crtcs, 100, (2368, 1366))
        s = est.por_nome("DP-1")
        self.assertTrue(s.ativa and not s.conectada)
        self.assertNotIn("DP-1", est.monitores()[2])                      # nao entra nos nomes conectados

    def test_modo_atual_desconhecido_deduz_pela_geometria(self):
        crtcs = {200: crtc_falso(0, 0, 768, 1366, 999, rot=2), 201: self.crtcs[201]}
        est = jcrtc.montar_estado(self.res, self.infos, crtcs, 100, (2368, 1366))
        self.assertEqual(est.por_nome("VGA-1").modo, "1366x768")

    def test_json_e_texto(self):
        d = json.loads(json.dumps(self.est.para_dict()))
        self.assertEqual(d["tela"], [2368, 1366])
        self.assertEqual(d["nomes"], ["HDMI-1", "VGA-1"])
        self.assertEqual(len(d["saidas"]), 3)
        txt = jcrtc.formatar(self.est)
        self.assertIn("Tela 2368x1366", txt)
        self.assertIn("VGA-1  conectada  primaria  1600x900+0+0", txt)
        self.assertIn("DP-1  desconectada", txt)
        self.assertIn("60.00*", txt)


if __name__ == "__main__":
    unittest.main()
