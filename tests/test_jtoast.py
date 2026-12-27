"""Testes do núcleo do JToast (sem Tk e sem D-Bus)."""
import json
import importlib
import os
import tempfile
import types
import unittest
from unittest import mock

from tests import _paths  # noqa: F401
import jcore.JToast as JToast
from jcore.JToast import Gerente


class TestLimparTexto(unittest.TestCase):
    def test_tira_tags_e_entidades(self):
        self.assertEqual(JToast.limpar_texto("<b>oi</b> &amp; <i>tchau</i>", 50), "oi & tchau")

    def test_remove_controles_e_corta_linhas(self):
        self.assertEqual(JToast.limpar_texto("a\x00b\x1b[31m\nc\n\nd", 50, linhas=2), "ab[31m\nc")

    def test_limite_com_reticencias(self):
        self.assertEqual(JToast.limpar_texto("abcdefghij", 5), "abcd…")

    def test_tipos_estranhos(self):
        self.assertEqual(JToast.limpar_texto(None, 10), "")
        self.assertEqual(JToast.limpar_texto(123, 10), "123")


class TestTemaReload(unittest.TestCase):
    def test_interface_recarrega_jcore_jtheme(self):
        import jcore.jtheme as tema
        ui = object.__new__(JToast.Interface)
        ui.fontmod = types.SimpleNamespace(families=lambda: [], Font=lambda **kwargs: kwargs)
        ui._fontes_antigas = []
        with mock.patch.object(importlib, "reload", wraps=importlib.reload) as recarregar:
            ui._carregar_tema(recarregar=True)
        recarregar.assert_called_once_with(tema)


class TestGerente(unittest.TestCase):
    def test_ids_crescem_e_comecam_em_1(self):
        g = Gerente()
        self.assertEqual([g.notificar("a", 0, f"x{i}", "", 1, -1, 0) for i in range(3)], [1, 2, 3])

    def test_substituir_mantem_id_e_sobe_versao(self):
        g = Gerente()
        nid = g.notificar("a", 0, "um", "", 1, -1, 0)
        self.assertEqual(g.notificar("a", nid, "dois", "", 1, -1, 5), nid)
        n = g.visiveis()[0]
        self.assertEqual((n.resumo, n.versao, g.total()), ("dois", 1, 1))

    def test_substituir_id_inexistente_cria_novo(self):
        g = Gerente()
        self.assertEqual(g.notificar("a", 99, "x", "", 1, -1, 0), 1)

    def test_expiracao_por_urgencia(self):
        g = Gerente()
        g.notificar("a", 0, "baixa", "", 0, -1, 0)
        g.notificar("a", 0, "normal", "", 1, -1, 0)
        g.notificar("a", 0, "critica", "", 2, -1, 0)    # nunca
        self.assertEqual(g.expirar(JToast.ESPERA_BAIXA + 0.1), [1])
        self.assertEqual(g.expirar(JToast.ESPERA_NORMAL - 0.1), [])
        self.assertEqual(g.expirar(JToast.ESPERA_NORMAL + 0.1), [2])
        self.assertEqual(g.expirar(10_000), [])
        self.assertEqual(g.total(), 1)

    def test_timeout_explicito_e_zero(self):
        g = Gerente()
        g.notificar("a", 0, "curta", "", 1, 1000, 0)
        g.notificar("a", 0, "fica", "", 1, 0, 0)
        self.assertEqual(g.expirar(1.5), [1])
        self.assertEqual(g.total(), 1)

    def test_timeout_gigante_e_limitado(self):
        g = Gerente()
        g.notificar("a", 0, "x", "", 1, 10 ** 9, 0)
        self.assertEqual(g.expirar(JToast.ESPERA_MAXIMA + 1), [1])

    def test_visiveis_mais_novas_primeiro_e_limite(self):
        g = Gerente(max_visiveis=3)
        for i in range(6):
            g.notificar("a", 0, f"n{i}", "", 1, -1, float(i))
        self.assertEqual([n.resumo for n in g.visiveis()], ["n5", "n4", "n3"])
        self.assertEqual(g.total(), 6)

    def test_fechar_registra_sinal(self):
        g = Gerente()
        nid = g.notificar("a", 0, "x", "", 1, -1, 0)
        self.assertTrue(g.fechar(nid, JToast.MOTIVO_CLIQUE))
        self.assertFalse(g.fechar(nid))
        self.assertEqual(g.pegar_fechadas(), [(nid, JToast.MOTIVO_CLIQUE)])
        self.assertEqual(g.pegar_fechadas(), [])

    def test_clique_dispara_acao_padrao_e_fecha(self):
        g = Gerente()
        nid = g.notificar("a", 0, "x", "", 1, -1, 0, acoes=(("responder", "Responder"),), padrao=True)
        self.assertTrue(g.clicar(nid))
        self.assertEqual(g.pegar_acionadas(), [(nid, "default")])
        self.assertEqual(g.pegar_fechadas(), [(nid, JToast.MOTIVO_CLIQUE)])
        self.assertFalse(g.clicar(nid))

    def test_botao_de_acao_so_aceita_chave_conhecida(self):
        g = Gerente()
        nid = g.notificar("a", 0, "x", "", 1, -1, 0, acoes=(("responder", "Responder"),))
        self.assertFalse(g.acionar(nid, "inventada"))
        self.assertEqual(g.total(), 1)
        self.assertTrue(g.acionar(nid, "responder"))
        self.assertEqual(g.pegar_acionadas(), [(nid, "responder")])

    def test_hover_segura_o_relogio(self):
        g = Gerente()
        nid = g.notificar("a", 0, "x", "", 1, 1000, 0)   # expira em t=1
        g.segurar(nid, agora=0.5)
        self.assertEqual(g.expirar(100), [])              # mouse em cima: nao expira
        g.soltar(nid, agora=100)                          # devolve o tempo segurado
        self.assertEqual(g.expirar(100.4), [])
        self.assertEqual(g.expirar(100.6), [nid])

    def test_expirar_tambem_vira_sinal(self):
        g = Gerente()
        g.notificar("a", 0, "x", "", 1, 1000, 0)
        g.expirar(2)
        self.assertEqual(g.pegar_fechadas(), [(1, JToast.MOTIVO_EXPIROU)])

    def test_enxurrada_descarta_o_excesso(self):
        g = Gerente(enxurrada=(5, 2.0))
        ids = [g.notificar("spam", 0, f"x{i}", "", 1, -1, 0.0) for i in range(50)]
        self.assertEqual(g.total(), 5)
        self.assertEqual(ids[-1], ids[4])                 # devolve um id válido, sem criar outro
        self.assertEqual(g.notificar("outro", 0, "x", "", 1, -1, 0.0), 6)   # outro app não é afetado
        self.assertEqual(g.notificar("spam", 0, "novo", "", 1, -1, 3.0), 7)    # passada a janela, volta

    def test_teto_de_guardadas(self):
        g = Gerente(max_guardadas=10, enxurrada=(10 ** 6, 1.0))
        for i in range(100):
            g.notificar(f"app{i}", 0, "x", "", 2, -1, float(i))
        self.assertEqual(g.total(), 10)

    def test_texto_vazio_vira_aviso(self):
        g = Gerente()
        g.notificar("a", 0, "", "", 1, -1, 0)
        self.assertEqual(g.visiveis()[0].resumo, "(sem texto)")

    def test_urgencia_invalida_vira_normal(self):
        g = Gerente()
        g.notificar("a", 0, "x", "", 77, -1, 0)
        self.assertEqual(g.visiveis()[0].urgencia, 1)

    def test_entradas_hostis_nao_quebram(self):
        g = Gerente()
        g.notificar("a" * 10_000, 0, "<script>" + "x" * 10_000, "\x00" * 5000 + "y" * 5000, 1, "lixo", 0)
        n = g.visiveis()[0]
        self.assertLessEqual(len(n.resumo), JToast.LIMITE_RESUMO)
        self.assertLessEqual(len(n.corpo), JToast.LIMITE_CORPO)


class TestMonitor(unittest.TestCase):
    SAIDA = ("Screen 0: minimum 8 x 8, current 3200 x 1065, maximum 32767 x 32767\n"
             "HDMI-1 connected primary 1600x900+0+0 (normal left inverted right x axis y axis) 0mm x 0mm\n"
             "VGA-1 connected 1600x900+1600+0 (normal left inverted right x axis y axis) 0mm x 0mm\n")

    def test_acha_o_primario(self):
        self.assertEqual(JToast.parse_monitor(self.SAIDA), (0, 0, 1600, 900))

    def test_sem_primario_usa_o_primeiro(self):
        self.assertEqual(JToast.parse_monitor(self.SAIDA.replace(" primary", "")), (0, 0, 1600, 900))

    def test_sem_nada(self):
        self.assertIsNone(JToast.parse_monitor(""))
        self.assertIsNone(JToast.parse_monitor(None))


class TestDespachar(unittest.TestCase):
    def test_notify(self):
        g = Gerente()
        corpo = ("app", 0, "", "Título", "Corpo", [], {"urgency": ("y", 2)}, -1)
        self.assertEqual(JToast.despachar(g, JToast.NOME_BUS, "Notify", corpo), ("u", (1,)))
        self.assertEqual(g.visiveis()[0].urgencia, 2)

    def test_notify_sem_interface(self):
        g = Gerente()
        corpo = ("app", 0, "", "T", "", [], {}, -1)
        self.assertEqual(JToast.despachar(g, None, "Notify", corpo)[0], "u")

    def test_notify_malformado(self):
        with self.assertRaises(ValueError):
            JToast.despachar(Gerente(), JToast.NOME_BUS, "Notify", ("so", "dois"))
        with self.assertRaises(ValueError):
            JToast.despachar(Gerente(), JToast.NOME_BUS, "Notify", ("a", [], "", "t", "", [], {}, -1))

    def test_close(self):
        g = Gerente()
        nid = g.notificar("a", 0, "x", "", 1, -1, 0)
        self.assertEqual(JToast.despachar(g, JToast.NOME_BUS, "CloseNotification", (nid,)), ("", ()))
        self.assertEqual(g.total(), 0)
        with self.assertRaises(ValueError):
            JToast.despachar(g, JToast.NOME_BUS, "CloseNotification", ())

    def test_informacoes_do_servidor(self):
        sig, vals = JToast.despachar(Gerente(), JToast.NOME_BUS, "GetServerInformation", ())
        self.assertEqual((sig, vals[0], vals[3]), ("ssss", "JToast", "1.2"))

    def test_capacidades_e_introspeccao(self):
        sig, (capacidades,) = JToast.despachar(Gerente(), JToast.NOME_BUS, "GetCapabilities", ())
        self.assertEqual(sig, "as")
        self.assertIn("actions", capacidades)
        self.assertNotIn("persistence", capacidades)   # nada sobrevive ao reinicio
        sig, (xml,) = JToast.despachar(Gerente(), "org.freedesktop.DBus.Introspectable", "Introspect", ())
        self.assertEqual(sig, "s")
        self.assertIn("NotificationClosed", xml)

    def test_metodo_desconhecido(self):
        with self.assertRaises(LookupError):
            JToast.despachar(Gerente(), JToast.NOME_BUS, "Explodir", ())


class TestEstado(unittest.TestCase):
    def test_escreve_json_atomico(self):
        with tempfile.TemporaryDirectory() as d:
            caminho = os.path.join(d, "sub", "jtoast-state.json")
            JToast.escrever_estado(3, caminho)
            with open(caminho, encoding="utf-8") as f:
                dados = json.load(f)
            self.assertEqual((dados["count"], dados["pid"]), (3, os.getpid()))
            self.assertEqual(os.listdir(os.path.dirname(caminho)), ["jtoast-state.json"])

    def test_nao_levanta_em_caminho_ruim(self):
        JToast.escrever_estado(1, "/proc/nao/existe/x.json")


class TestHistorico(unittest.TestCase):
    def test_guarda_e_limita(self):
        g = Gerente(enxurrada=(10 ** 6, 1.0))
        for i in range(JToast.HIST_MAX + 10):
            g.notificar("a", 0, f"n{i}", "corpo", 1, -1, float(i), hora=1000.0 + i)
        h = g.historico()
        self.assertEqual(len(h), JToast.HIST_MAX)
        self.assertEqual(h[0].resumo, f"n{JToast.HIST_MAX + 9}")     # o mais novo primeiro
        self.assertEqual(h[0].hora, 1000.0 + JToast.HIST_MAX + 9)

    def test_sobrevive_ao_cartao(self):
        g = Gerente()
        g.notificar("a", 0, "x", "", 1, 1000, 0)
        g.expirar(5)
        self.assertEqual(g.total(), 0)
        self.assertEqual(len(g.historico()), 1)

    def test_nao_lida_conta_e_clique_marca_lida(self):
        g = Gerente()
        a = g.notificar("a", 0, "x", "", 1, -1, 0)
        g.notificar("a", 0, "y", "", 1, -1, 0)
        self.assertEqual(g.nao_lidas(), 2)
        g.fechar(a, JToast.MOTIVO_CLIQUE)
        self.assertEqual(g.nao_lidas(), 1)

    def test_substituir_atualiza_a_mesma_linha_e_volta_a_nao_lida(self):
        g = Gerente()
        nid = g.notificar("a", 0, "um", "", 1, -1, 0)
        g.marcar_lidas()
        g.notificar("a", nid, "dois", "", 1, -1, 1)
        h = g.historico()
        self.assertEqual((len(h), h[0].resumo, h[0].lida), (1, "dois", False))

    def test_marcar_lidas_e_limpar(self):
        g = Gerente()
        g.notificar("a", 0, "x", "", 1, -1, 0)
        r0 = g.rev()
        g.marcar_lidas()
        self.assertEqual(g.nao_lidas(), 0)
        self.assertEqual(len(g.historico()), 1)
        self.assertGreater(g.rev(), r0)
        g.limpar_historico()
        self.assertEqual((g.nao_lidas(), g.historico()), (0, []))

    def test_critica_nao_lida(self):
        g = Gerente()
        g.notificar("a", 0, "x", "", 1, -1, 0)
        self.assertFalse(g.tem_critica_nao_lida())
        g.notificar("a", 0, "y", "", 2, -1, 0)
        self.assertTrue(g.tem_critica_nao_lida())
        g.marcar_lidas()
        self.assertFalse(g.tem_critica_nao_lida())

    def test_resumo_estado(self):
        g = Gerente()
        g.notificar("app", 0, "t" * 500, "c" * 500, 2, -1, 0, hora=5.0)
        e = g.resumo_estado()
        self.assertEqual((e["unread"], e["critical"], e["dnd"]), (1, True, False))
        self.assertLessEqual(len(e["history"][0]["resumo"]), 100)
        self.assertLessEqual(len(e["history"][0]["corpo"]), 140)
        json.dumps(e)


class TestNaoPerturbe(unittest.TestCase):
    def test_suprime_cartao_mas_guarda_no_historico(self):
        g = Gerente()
        g.definir_nao_perturbe(True)
        nid = g.notificar("a", 0, "x", "", 1, -1, 0)
        self.assertEqual((g.total(), g.visiveis()), (0, []))
        self.assertEqual((g.nao_lidas(), len(g.historico())), (1, 1))
        self.assertEqual(g.pegar_fechadas(), [(nid, JToast.MOTIVO_EXPIROU)])   # o app é avisado

    def test_critica_fura(self):
        g = Gerente()
        g.definir_nao_perturbe(True)
        g.notificar("a", 0, "urgente", "", 2, -1, 0)
        self.assertEqual(g.total(), 1)

    def test_desligar_volta_ao_normal(self):
        g = Gerente()
        g.definir_nao_perturbe(True)
        g.definir_nao_perturbe(False)
        g.notificar("a", 0, "x", "", 1, -1, 0)
        self.assertEqual(g.total(), 1)

    def test_ids_continuam_unicos(self):
        g = Gerente()
        g.definir_nao_perturbe(True)
        a = g.notificar("a", 0, "x", "", 1, -1, 0)
        g.definir_nao_perturbe(False)
        b = g.notificar("a", 0, "y", "", 1, -1, 0)
        self.assertNotEqual(a, b)


class TestComandos(unittest.TestCase):
    def test_aplicar(self):
        g = Gerente()
        g.notificar("a", 0, "x", "", 1, -1, 0)
        self.assertTrue(JToast.aplicar_comando(g, {"cmd": "dnd", "valor": True}))
        self.assertTrue(g.nao_perturbe)
        self.assertTrue(JToast.aplicar_comando(g, {"cmd": "lidas"}))
        self.assertEqual(g.nao_lidas(), 0)
        self.assertTrue(JToast.aplicar_comando(g, {"cmd": "limpar"}))
        self.assertEqual(g.historico(), [])

    def test_remover_uma(self):
        g = Gerente()
        a = g.notificar("a", 0, "um", "", 1, -1, 0)
        b = g.notificar("a", 0, "dois", "", 1, -1, 0)
        self.assertTrue(JToast.aplicar_comando(g, {"cmd": "remover", "valor": a}))
        self.assertEqual([h.id for h in g.historico()], [b])
        self.assertFalse(g.remover_historico(a))          # já saiu: não explode
        self.assertTrue(JToast.aplicar_comando(g, {"cmd": "remover", "valor": 9999}))   # id inexistente é inofensivo
        self.assertEqual(len(g.historico()), 1)
        self.assertFalse(JToast.aplicar_comando(g, {"cmd": "remover", "valor": "1"}))
        self.assertFalse(JToast.aplicar_comando(g, {"cmd": "remover", "valor": True}))
        self.assertFalse(JToast.aplicar_comando(g, {"cmd": "remover"}))

    def test_rejeita_lixo(self):
        g = Gerente()
        for ruim in (None, [], {"cmd": "explodir"}, {"cmd": "dnd"}, {"cmd": "dnd", "valor": "sim"}, {"cmd": 3}):
            self.assertFalse(JToast.aplicar_comando(g, ruim))
        self.assertFalse(g.nao_perturbe)

    def _escrever(self, caminho, dados):
        with open(caminho, "w", encoding="utf-8") as f:
            json.dump(dados, f)
        os.utime(caminho, ns=(0, self._t))
        self._t += 1_000_000

    def test_vigia_so_aceita_seq_novo_e_ignora_comando_velho(self):
        self._t = 10 ** 9
        with tempfile.TemporaryDirectory() as d:
            caminho = os.path.join(d, "cmd.json")
            self._escrever(caminho, {"seq": 5, "cmd": "dnd", "valor": True})   # de antes de o JToast subir
            g = Gerente()
            vigia = JToast.VigiaComandos(g, caminho)
            self.assertFalse(vigia.verificar())
            self.assertFalse(g.nao_perturbe)
            self._escrever(caminho, {"seq": 6, "cmd": "dnd", "valor": True})
            self.assertTrue(vigia.verificar())
            self.assertTrue(g.nao_perturbe)
            self.assertFalse(vigia.verificar())                                # mesmo arquivo: nada
            self._escrever(caminho, {"seq": 6, "cmd": "dnd", "valor": False})  # seq repetido: ignora
            self.assertFalse(vigia.verificar())
            self.assertTrue(g.nao_perturbe)

    def test_vigia_sem_arquivo_ou_com_lixo(self):
        with tempfile.TemporaryDirectory() as d:
            caminho = os.path.join(d, "cmd.json")
            vigia = JToast.VigiaComandos(Gerente(), caminho)
            self.assertFalse(vigia.verificar())
            with open(caminho, "w") as f:
                f.write("{lixo")
            self.assertFalse(vigia.verificar())


class TestEstadoExtra(unittest.TestCase):
    def test_extra_vai_junto_e_pid_e_count_mandam(self):
        with tempfile.TemporaryDirectory() as d:
            caminho = os.path.join(d, "e.json")
            JToast.escrever_estado(2, caminho, {"unread": 4, "count": 99, "pid": 1})
            with open(caminho, encoding="utf-8") as f:
                dados = json.load(f)
            self.assertEqual((dados["unread"], dados["count"], dados["pid"]), (4, 2, os.getpid()))




class TestRepetidasEAgrupar(unittest.TestCase):
    def test_reload_do_instagram_nao_duplica(self):
        g = Gerente()
        a = g.notificar("Firefox", 0, "Instagram", "3 novas mensagens", 1, -1, 0.0, hora=1000.0)
        b = g.notificar("Firefox", 0, "Instagram", "3 novas mensagens", 1, -1, 50.0, hora=1050.0)
        self.assertEqual(a, b)
        self.assertEqual(len(g.historico()), 1)
        self.assertEqual(len(g.ativas()) if hasattr(g, "ativas") else len(g._itens), 1)
        self.assertEqual(g.resumo_estado()["history"][0]["n"], 2)

    def test_repetida_lida_continua_lida(self):
        g = Gerente()
        g.notificar("Firefox", 0, "x", "y", 1, -1, 0.0, hora=1000.0)
        g.marcar_lidas()
        g.notificar("Firefox", 0, "x", "y", 1, -1, 5.0, hora=1005.0)
        self.assertEqual(g.nao_lidas(), 0)

    def test_depois_da_janela_vira_nova(self):
        g = Gerente()
        g.notificar("Firefox", 0, "x", "y", 1, -1, 0.0, hora=1000.0)
        g.notificar("Firefox", 0, "x", "y", 1, -1, 700.0, hora=1000.0 + JToast.DEDUP_JANELA + 1)
        self.assertEqual(len(g.historico()), 2)

    def test_texto_diferente_nao_e_repetida(self):
        g = Gerente()
        g.notificar("Firefox", 0, "Ana", "oi", 1, -1, 0.0, hora=1000.0)
        g.notificar("Firefox", 0, "Ana", "tudo bem?", 1, -1, 1.0, hora=1001.0)
        self.assertEqual(len(g.historico()), 2)

    def test_navegador_um_cartao_por_vez_mas_historico_guarda_tudo(self):
        g = Gerente()
        g.notificar("Firefox", 0, "Instagram", "novas mensagens", 1, -1, 0.0, hora=1000.0)
        b = g.notificar("Firefox", 0, "Fulano", "oi!", 1, -1, 1.0, hora=1001.0)
        self.assertEqual(list(g._itens), [b])
        self.assertEqual(len(g.historico()), 2)

    def test_outro_app_empilha_normal(self):
        g = Gerente()
        g.notificar("Telegram", 0, "A", "1", 1, -1, 0.0, hora=1000.0)
        g.notificar("Telegram", 0, "B", "2", 1, -1, 1.0, hora=1001.0)
        self.assertEqual(len(g._itens), 2)

    def test_agrupar_configuravel(self):
        g = Gerente()
        g.agrupar = ()
        g.notificar("Firefox", 0, "A", "1", 1, -1, 0.0, hora=1000.0)
        g.notificar("Firefox", 0, "B", "2", 1, -1, 1.0, hora=1001.0)
        self.assertEqual(len(g._itens), 2)
        g2 = Gerente()
        g2.agrupar = "*"
        g2.notificar("Telegram", 0, "A", "1", 1, -1, 0.0, hora=1000.0)
        g2.notificar("Telegram", 0, "B", "2", 1, -1, 1.0, hora=1001.0)
        self.assertEqual(len(g2._itens), 1)


class TestFocoERepetidas(unittest.TestCase):
    def _nova(self, g, app="Telegram", urgencia=1, agora=0.0):
        return g.notificar(app, 0, "Ana", "recado", urgencia, -1, agora, hora=1000.0 + agora)

    def test_foco_segura_o_cartao_mas_nao_marca_lida(self):
        g = Gerente(foco=lambda: "telegram-desktop")
        nid = self._nova(g)
        self.assertEqual((g.total(), g.nao_lidas()), (0, 1))
        self.assertEqual(g.pegar_fechadas(), [(nid, JToast.MOTIVO_EXPIROU)])

    def test_navegador_em_foco_ainda_mostra_cartao(self):
        g = Gerente(foco=lambda: "navigator firefox")
        self._nova(g, app="Firefox")
        self.assertEqual((g.total(), g.nao_lidas()), (1, 1))

    def test_unread_sobe_no_arquivo_de_estado(self):
        g = Gerente(foco=lambda: "telegram-desktop")
        with tempfile.TemporaryDirectory() as d:
            caminho = os.path.join(d, "jtoast-state.json")
            for esperado in (1, 2):
                g.notificar("Telegram", 0, "Ana", f"recado {esperado}", 1, -1, float(esperado))
                JToast.escrever_estado(g.total(), caminho, g.resumo_estado())
                with open(caminho, encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["unread"], esperado)

    def test_repetida_lida_depois_da_janela_volta_com_cartao(self):
        g = Gerente()
        g.fechar(self._nova(g), JToast.MOTIVO_CLIQUE)
        self.assertEqual(g.nao_lidas(), 0)
        self._nova(g, agora=JToast.DEDUP_JANELA + 1)
        self.assertEqual((g.total(), g.nao_lidas()), (1, 1))

    def test_dnd_sem_cartao_mas_nao_lida_mesmo_em_foco(self):
        g = Gerente(foco=lambda: "telegram-desktop")
        g.definir_nao_perturbe(True)
        self._nova(g)
        self.assertEqual((g.total(), g.nao_lidas()), (0, 1))

    def test_critica_fura_foco_e_dnd(self):
        g = Gerente(foco=lambda: "telegram-desktop")
        g.definir_nao_perturbe(True)
        self._nova(g, urgencia=2)
        self.assertEqual((g.total(), g.nao_lidas()), (1, 1))


if __name__ == "__main__":
    unittest.main()
