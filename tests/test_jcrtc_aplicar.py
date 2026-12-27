"""Testes do planejador/executor do jcrtc (sem X): estados falsos e um dpy que so grava as chamadas."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import jcore.jcrtc as jcrtc  # noqa: E402
from test_jcrtc import MODOS, crtc_falso, info_falso, res_falso  # noqa: E402


def estado(hdmi_ativo=True, tela=(2368, 1366)):
    res = res_falso(MODOS, [100, 101, 102])
    infos = {100: info_falso("VGA-1", True, 200, [1, 5, 4], 0),
             101: info_falso("HDMI-1", True, 201 if hdmi_ativo else 0, [2, 3, 5], 1),
             102: info_falso("DP-1", False, 0, [])}
    crtcs = {200: crtc_falso(0, 0, 1600, 900, 1)}
    if hdmi_ativo:
        crtcs[201] = crtc_falso(1600, 0, 768, 1366, 2, rot=2)
    else:
        tela = (1600, 900)
    return jcrtc.montar_estado(res, infos, crtcs, 100, tela, (8, 8, 32767, 32767), 96.0)


def cfg_igual():
    return {"saidas": {
        "VGA-1": {"ativa": True, "modo": "1600x900", "taxa": 60.0, "rotacao": "normal", "x": 0, "y": 0, "primaria": True},
        "HDMI-1": {"ativa": True, "modo": "1366x768", "taxa": 59.79, "rotacao": "left", "x": 1600, "y": 0,
                   "primaria": False}}}


def tipos(passos):
    return [p[0] for p in passos]


class TestePlanejar(unittest.TestCase):
    def test_config_igual_ao_estado_nao_faz_nada(self):
        est = estado()
        self.assertEqual(jcrtc.passos_de(jcrtc.planejar(cfg_igual(), est), est), [])

    def test_mover_hdmi_cresce_a_tela_antes(self):
        est, cfg = estado(), cfg_igual()
        cfg["saidas"]["HDMI-1"]["x"] = 1700
        passos = jcrtc.passos_de(jcrtc.planejar(cfg, est), est)
        self.assertEqual(tipos(passos), ["tela", "crtc"])
        self.assertEqual(passos[0][1:3], (2468, 1366))
        self.assertEqual(passos[1][:3], ("crtc", 201, (101,)))
        self.assertEqual(passos[1][3:5], (1700, 0))

    def test_desligar_hdmi_desativa_e_encolhe_no_fim(self):
        est, cfg = estado(), cfg_igual()
        cfg["saidas"]["HDMI-1"]["ativa"] = False
        passos = jcrtc.passos_de(jcrtc.planejar(cfg, est), est)
        self.assertEqual(tipos(passos), ["desativar", "tela"])
        self.assertEqual(passos[0], ("desativar", 201))
        self.assertEqual(passos[1][1:3], (1600, 900))

    def test_recusa_desligar_tudo(self):
        cfg = cfg_igual()
        for e in cfg["saidas"].values():
            e["ativa"] = False
        with self.assertRaises(jcrtc.JCrtcRecusa):
            jcrtc.planejar(cfg, estado())

    def test_posicoes_deslocadas_para_0x0_e_extra_vai_para_a_direita(self):
        cfg = {"saidas": {"VGA-1": {"ativa": True, "modo": "1600x900", "rotacao": "normal", "x": 500, "y": 300,
                                    "primaria": True}}}
        plano = jcrtc.planejar(cfg, estado())
        vga, hdmi = plano.alvos
        self.assertEqual((vga.x, vga.y), (0, 0))
        self.assertEqual((hdmi.nome, hdmi.x, hdmi.y, hdmi.w, hdmi.h), ("HDMI-1", 1600, 0, 1366, 768))
        self.assertEqual((hdmi.modo_id, hdmi.rot_bits), (2, 1))            # preferido 59.79, normal
        self.assertEqual(plano.tela, (2966, 900))

    def test_primaria(self):
        cfg = cfg_igual()
        cfg["saidas"]["VGA-1"]["primaria"], cfg["saidas"]["HDMI-1"]["primaria"] = False, True
        self.assertEqual(jcrtc.planejar(cfg, estado()).primaria_xid, 101)
        cfg["saidas"]["HDMI-1"]["primaria"] = False
        self.assertEqual(jcrtc.planejar(cfg, estado()).primaria_xid, 100)   # sem marcada: o primeiro

    def test_saida_da_config_nao_conectada_e_ignorada(self):
        cfg = cfg_igual()
        cfg["saidas"]["DP-1"] = {"ativa": True, "modo": "1024x768", "x": 5000, "y": 0}
        self.assertEqual(jcrtc.passos_de(jcrtc.planejar(cfg, estado()), estado()), [])

    def test_saida_ativa_mas_desconectada_recusa_para_nao_apagar_monitor(self):
        est = estado()
        est.por_nome("HDMI-1").conectada = False
        with self.assertRaisesRegex(jcrtc.JCrtcRecusa, "HDMI-1.*desconectada.*ativa"):
            jcrtc.planejar(cfg_igual(), est)

    def test_modo_criado_tem_prioridade_e_modo_desconhecido_vira_auto(self):
        est = estado()
        s = est.por_nome("VGA-1")
        self.assertEqual(jcrtc.escolher_modo(s, "1600x900", 59.0).id, 1)    # alias; taxa ignorada
        self.assertEqual(jcrtc.escolher_modo(s, "1280x720", None).id, 4)    # sem preferido: maior area (1920x1080i)
        h = est.por_nome("HDMI-1")
        self.assertEqual(jcrtc.escolher_modo(h, "1366x768", 60.0).id, 3)    # taxa escolhe o modo
        self.assertEqual(jcrtc.escolher_modo(h, "1366x768", None).id, 2)    # sem taxa: o primeiro

    def test_hdmi_desligado_ganha_crtc_livre(self):
        plano = jcrtc.planejar(cfg_igual(), estado(hdmi_ativo=False))
        self.assertEqual([a.crtc for a in plano.alvos], [200, 201])

    def test_tela_acima_do_maximo_recusa(self):
        est = estado()
        est.limites = (8, 8, 2000, 2000)
        with self.assertRaises(jcrtc.JCrtcRecusa):
            jcrtc.planejar(cfg_igual(), est)


class TesteFoto(unittest.TestCase):
    def test_voltar_a_foto_depois_de_desligar(self):
        foto, atual = estado(), estado(hdmi_ativo=False)
        plano = jcrtc.plano_de_foto(foto, atual)
        passos = jcrtc.passos_de(plano, atual)
        self.assertEqual(tipos(passos), ["tela", "crtc"])
        self.assertEqual(passos[0][1:3], (2368, 1366))
        self.assertEqual(passos[1][:6], ("crtc", 201, (101,), 1600, 0, 2))
        self.assertEqual(passos[1][6], 2)                                    # rotacao left preservada

    def test_foto_sem_nada_ativo_falha(self):
        foto = estado()
        for s in foto.saidas:
            s.ativa = False
        with self.assertRaises(jcrtc.JCrtcErro):
            jcrtc.plano_de_foto(foto, estado())


class DpyFalso:
    def __init__(self, falhar_em=None):
        self.chamadas = []
        self.falhar_em = falhar_em or (lambda c: False)
        self.display = NS(error_handler=None)

    def grab_server(self): self.chamadas.append(("grab",))
    def ungrab_server(self): self.chamadas.append(("ungrab",))
    def flush(self): pass
    def sync(self): pass          # (o teste do erro assincrono troca este metodo)
    def set_error_handler(self, h): self.display.error_handler = h

    def xrandr_set_crtc_config(self, crtc, ts, x, y, modo, rot, saidas):
        c = ("crtc", crtc, x, y, modo, rot, tuple(saidas))
        self.chamadas.append(c)
        return NS(status=3 if self.falhar_em(c) else 0)

    def xrandr_create_mode(self, mode, nome):
        self.chamadas.append(("criar", nome, mode["width"], mode["height"], mode["dot_clock"]))
        return NS(mode=77)

    def xrandr_add_output_mode(self, saida, modo):
        self.chamadas.append(("add", saida, modo))
        if getattr(self, "add_falha", False):
            self.display.error_handler("BadMatch", None)

    def xrandr_destroy_mode(self, modo): self.chamadas.append(("destruir", modo))
    def xrandr_set_screen_size(self, w, h, mw, mh): self.chamadas.append(("tela", w, h))
    def xrandr_set_output_primary(self, x): self.chamadas.append(("primaria", x))


class TesteExecutar(unittest.TestCase):
    def setUp(self):
        self._ler, self._dmt = jcrtc.ler, jcrtc._quer_vga_dmt
        jcrtc._quer_vga_dmt = lambda *a: False      # aqui se testa a execução, não a criação de modos

    def tearDown(self):
        jcrtc.ler, jcrtc._quer_vga_dmt = self._ler, self._dmt

    def test_aplicar_ok_trava_executa_e_destrava(self):
        est, dpy = estado(), DpyFalso()
        jcrtc.ler = lambda d, r: est
        cfg = cfg_igual()
        cfg["saidas"]["HDMI-1"]["ativa"] = False
        res = jcrtc.aplicar(dpy, dpy, cfg)
        self.assertIs(res.foto, est)
        self.assertEqual(dpy.chamadas, [("grab",), ("crtc", 201, 0, 0, 0, 1, ()), ("tela", 1600, 900), ("ungrab",)])

    def test_recusa_nao_toca_em_nada_e_destrava(self):
        est, dpy = estado(), DpyFalso()
        jcrtc.ler = lambda d, r: est
        cfg = cfg_igual()
        for e in cfg["saidas"].values():
            e["ativa"] = False
        with self.assertRaises(jcrtc.JCrtcRecusa):
            jcrtc.aplicar(dpy, dpy, cfg)
        self.assertEqual(dpy.chamadas, [("grab",), ("ungrab",)])

    def test_falha_no_meio_reverte_e_diz(self):
        antes, depois = estado(), estado(hdmi_ativo=False)
        estados = iter([antes, depois])                 # 1a leitura: antes; 2a (na reversao): ja mudado
        jcrtc.ler = lambda d, r: next(estados)
        dpy = DpyFalso(falhar_em=lambda c: c[1] == 201 and c[2] == 1700)     # recusa so o passo da config nova
        cfg = cfg_igual()
        cfg["saidas"]["HDMI-1"]["x"] = 1700
        with self.assertRaises(jcrtc.JCrtcErro) as cm:
            jcrtc.aplicar(dpy, dpy, cfg)
        self.assertTrue(cm.exception.revertido)
        self.assertIn("revertida", str(cm.exception))
        self.assertIn("driver recusou", str(cm.exception))
        self.assertIn(("crtc", 201, 1600, 0, 2, 2, (101,)), dpy.chamadas)    # a volta restaurou o HDMI girado
        self.assertEqual(dpy.chamadas[-1], ("ungrab",))

    def test_falha_ate_na_reversao_avisa(self):
        antes, depois = estado(), estado(hdmi_ativo=False)
        estados = iter([antes, depois])
        jcrtc.ler = lambda d, r: next(estados)
        dpy = DpyFalso(falhar_em=lambda c: c[0] == "crtc")
        cfg = cfg_igual()
        cfg["saidas"]["HDMI-1"]["x"] = 1700
        with self.assertRaises(jcrtc.JCrtcErro) as cm:
            jcrtc.aplicar(dpy, dpy, cfg)
        self.assertFalse(cm.exception.revertido)
        self.assertIn("inconsistente", str(cm.exception))

    def test_erro_assincrono_do_x_e_atribuido_ao_passo(self):
        dpy = DpyFalso()
        dpy.sync = lambda: dpy.display.error_handler("BadValue", None)       # simula erro chegando no sync
        with self.assertRaises(jcrtc.JCrtcErro) as cm:
            jcrtc.executar(dpy, dpy, [("tela", 100, 100, 26, 26)], 1)
        self.assertIn("tela 100x100", str(cm.exception))
        self.assertIsNone(dpy.display.error_handler)                         # handler restaurado


def cfg_vga_720():
    cfg = cfg_igual()
    cfg["saidas"]["VGA-1"].update(modo="1280x720", taxa=60.0)
    return cfg


class TesteModeline(unittest.TestCase):
    def teste_valores_conhecidos_do_cvt_r(self):
        for (w, h), esperado in {
            (1920, 1080): (138_500_000, (1920, 1968, 2000, 2080), (1080, 1083, 1088, 1111)),
            (1600, 900): (97_500_000, (1600, 1648, 1680, 1760), (900, 903, 908, 926)),
            (2560, 1440): (241_500_000, (2560, 2608, 2640, 2720), (1440, 1443, 1448, 1481)),
        }.items():
            ml = jcrtc.modeline_cvt_rb(w, h, 60)
            self.assertEqual((ml.dot_clock, (ml.hdisplay, ml.hsync_start, ml.hsync_end, ml.htotal),
                              (ml.vdisplay, ml.vsync_start, ml.vsync_end, ml.vtotal)), esperado, (w, h))
            self.assertEqual(ml.flags, 0x1 | 0x8)

    def test_nome_no_padrao_do_projeto_e_campos_do_x(self):
        ml = jcrtc.modeline_cvt_rb(1600, 900, 60)
        self.assertEqual(ml.nome, "1600x900_60.00")
        d = ml.para_x()
        self.assertEqual((d["id"], d["width"], d["height"], d["name_length"]), (0, 1600, 900, 14))
        self.assertEqual(round(ml.taxa(), 2), 59.82)

    def test_1366x768_tem_remendo_so_na_horizontal(self):
        ml = jcrtc.modeline_cvt_rb(1366, 768, 60)
        self.assertEqual((ml.hdisplay, ml.htotal, ml.vtotal), (1366, 1520, 790))
        self.assertEqual((ml.hsync_start, ml.hsync_end), (1407, 1439))

    def test_largura_nao_multipla_de_8_e_recusada(self):
        with self.assertRaises(ValueError):
            jcrtc.modeline_cvt_rb(1001, 600, 60)
        with self.assertRaises(ValueError):
            jcrtc.modeline_cvt_rb(0, 600, 60)


class TesteGarantirModos(unittest.TestCase):
    def setUp(self):
        self._ler = jcrtc.ler

    def tearDown(self):
        jcrtc.ler = self._ler

    def test_so_pede_modo_que_o_monitor_nao_anuncia(self):
        est = estado()
        cfg = cfg_igual()
        cfg["saidas"]["VGA-1"]["ativa"] = False
        self.assertEqual(jcrtc.modos_a_criar(cfg, est), [])
        self.assertEqual(jcrtc.modos_a_criar(cfg_vga_720(), est), [("VGA-1", "1280x720", 1280, 720, 60)])

    def test_cria_e_liga_a_saida(self):
        dpy = DpyFalso()
        mudou, msgs = jcrtc.garantir_modos(dpy, dpy, cfg_vga_720(), estado())
        self.assertTrue(mudou)
        self.assertEqual(dpy.chamadas, [("criar", "1280x720_60.00", 1280, 720, 63_750_000), ("add", 100, 77)])
        self.assertIn("criado", msgs[0])

    def test_reaproveita_modo_de_mesmo_nome(self):
        est = estado()
        est.modos_globais[55] = jcrtc.ModoX(55, "1280x720_60.00", 1280, 720, 60.0)
        dpy = DpyFalso()
        mudou, msgs = jcrtc.garantir_modos(dpy, dpy, cfg_vga_720(), est)
        self.assertEqual(dpy.chamadas, [("add", 100, 55)])                   # nao cria de novo
        self.assertIn("reaproveitado", msgs[0])

    def test_nao_faz_nada_se_o_modo_ja_esta_na_saida(self):
        est = estado()
        est.por_nome("VGA-1").lista.append(jcrtc.ModoX(55, "1280x720_60.00", 1280, 720, 60.0))
        est.modos_globais[55] = est.por_nome("VGA-1").lista[-1]
        dpy = DpyFalso()
        jcrtc.garantir_modos(dpy, dpy, cfg_vga_720(), est)
        self.assertEqual(dpy.chamadas, [])

    def test_falha_ao_ligar_nao_e_fatal_e_nao_deixa_modo_orfao(self):
        dpy = DpyFalso()
        dpy.add_falha = True
        mudou, msgs = jcrtc.garantir_modos(dpy, dpy, cfg_vga_720(), estado())
        self.assertIn(("destruir", 77), dpy.chamadas)
        self.assertIn("usando automatico", msgs[0])

    def test_resolucao_impossivel_vira_aviso(self):
        cfg = cfg_vga_720()
        cfg["saidas"]["VGA-1"]["modo"] = "1001x600"
        dpy = DpyFalso()
        mudou, msgs = jcrtc.garantir_modos(dpy, dpy, cfg, estado())
        self.assertFalse(mudou)
        self.assertEqual(dpy.chamadas, [])
        self.assertIn("multipla de 8", msgs[0])

    def test_aplicar_cria_o_modo_relê_o_estado_e_usa_o_novo(self):
        antes = estado()
        modos2 = MODOS + [(77, "1280x720_60.00", 1280, 720, 63_750_000, 1440, 741, 9)]
        res = res_falso(modos2, [100, 101, 102])
        infos = {100: info_falso("VGA-1", True, 200, [1, 5, 4, 77], 0),
                 101: info_falso("HDMI-1", True, 201, [2, 3, 5], 1), 102: info_falso("DP-1", False, 0, [])}
        crtcs = {200: crtc_falso(0, 0, 1600, 900, 1), 201: crtc_falso(1600, 0, 768, 1366, 2, rot=2)}
        depois = jcrtc.montar_estado(res, infos, crtcs, 100, (2368, 1366), (8, 8, 32767, 32767), 96.0)
        estados = iter([antes, depois])
        jcrtc.ler = lambda d, r: next(estados)
        dpy = DpyFalso()
        r = jcrtc.aplicar(dpy, dpy, cfg_vga_720())
        self.assertIn("criado", r.avisos[0])
        crtc_vga = next(p for p in r.passos if p[0] == "crtc" and p[1] == 200)
        self.assertEqual(crtc_vga[5], 77)                                    # CRTC do VGA passa ao modo criado
        self.assertEqual(r.passos[0][:3], ("crtc", 200, (100,)))


class TesteVgaDmt(unittest.TestCase):
    def test_taxa_salva_abaixo_de_60_tambem_usa_o_tempo_vesa(self):
        self.assertTrue(jcrtc._quer_vga_dmt("VGA-1", "1600x900", 57.89))
        self.assertFalse(jcrtc._quer_vga_dmt("VGA-1", "1600x900", 75.0))

    def test_vga_1600x900_cria_o_tempo_vesa_mesmo_com_modo_anunciado(self):
        self.assertEqual(jcrtc.modos_a_criar(cfg_igual(), estado()), [("VGA-1", "1600x900", 1600, 900, 60)])


if __name__ == "__main__":
    unittest.main()
