"""Testes do jpopup: lógica pura (estado/comandos do JToast, rádios, textos) e fumaça do painel."""
import json
import os
import tempfile
import time
import unittest
from datetime import date
from unittest import mock

import jcore.jpopup as jp

# Os testes do painel usam uma barra falsa (mock). Com o tkinter de verdade o Toplevel tenta subir a
# árvore de widgets e entra em loop com o mock, então eles só rodam com um tkinter de mentira.
TK_REAL = hasattr(jp.tk, "TkVersion")
PULAR = unittest.skipIf(TK_REAL, "painel: precisa de tkinter falso (com o Tk real não há como usar barra mock)")


class TestTextos(unittest.TestCase):
    def test_data_extenso(self):
        self.assertEqual(jp.data_extenso(date(2026, 12, 10)), "quinta-feira, 10 de dezembro")
        self.assertEqual(jp.data_extenso(date(2026, 3, 1)), "domingo, 1 de março")

    def test_cortar(self):
        self.assertEqual(jp.cortar("a  b\nc", 10), "a b c")
        self.assertEqual(jp.cortar("abcdefghij", 5), "abcd…")

    def test_proximo_tema(self):
        self.assertEqual(jp.proximo_tema(["a", "b", "c"], "c"), "a")
        self.assertEqual(jp.proximo_tema(["a", "b"], "x"), "a")
        self.assertIsNone(jp.proximo_tema([], "a"))

    def test_grade_mes_seis_semanas(self):
        g = jp.grade_mes(2026, 12, date(2026, 12, 10))
        self.assertEqual(len(g), 6)
        self.assertEqual(sum(1 for s in g for d in s if d[2]), 1)


class TestEstadoToast(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.est = os.path.join(self.d, "s.json")
        self.cmd = os.path.join(self.d, "c.json")

    def _escrever(self, dados):
        with open(self.est, "w") as f:
            json.dump(dados, f)
        t = time.time() + getattr(self, "_n", 0)
        self._n = getattr(self, "_n", 0) + 1
        os.utime(self.est, (t, t))

    def test_sem_arquivo(self):
        self.assertEqual(jp.ler_estado_toast(os.path.join(self.d, "nao"), vivo=lambda p: True), {})

    def test_vivo_e_morto(self):
        self._escrever({"pid": 1, "unread": 2})
        self.assertEqual(jp.ler_estado_toast(self.est, vivo=lambda p: True)["unread"], 2)
        self.assertEqual(jp.ler_estado_toast(self.est, vivo=lambda p: False), {})

    def test_json_ruim(self):
        with open(self.est, "w") as f:
            f.write("{quebrado")
        self.assertEqual(jp.ler_estado_toast(self.est, vivo=lambda p: True), {})

    def test_relê_quando_muda(self):
        self._escrever({"pid": 1, "unread": 1})
        self.assertEqual(jp.ler_estado_toast(self.est, vivo=lambda p: True)["unread"], 1)
        self._escrever({"pid": 1, "unread": 5})
        self.assertEqual(jp.ler_estado_toast(self.est, vivo=lambda p: True)["unread"], 5)

    @staticmethod
    def _ler(caminho):
        with open(caminho, encoding="utf-8") as f:
            return json.load(f)

    def test_enviar_comando(self):
        self.assertTrue(jp.enviar_comando_toast("dnd", True, self.cmd))
        c = self._ler(self.cmd)
        self.assertEqual((c["cmd"], c["valor"]), ("dnd", True))
        a = c["seq"]
        jp.enviar_comando_toast("limpar", caminho=self.cmd)
        c = self._ler(self.cmd)
        self.assertGreater(c["seq"], a)
        self.assertNotIn("valor", c)

    def test_enviar_comando_falha(self):
        self.assertFalse(jp.enviar_comando_toast("lidas", caminho="/proc/nao/da/jtoast.json"))


class TestRadios(unittest.TestCase):
    RF_LIGADO = "0: phy0: Wireless LAN\n\tSoft blocked: no\n\tHard blocked: no\n"
    RF_SOFT = "0: phy0: Wireless LAN\n\tSoft blocked: yes\n\tHard blocked: no\n"

    def test_parse_rfkill(self):
        self.assertEqual(jp.parse_rfkill(self.RF_SOFT), [(True, False)])
        self.assertEqual(jp.parse_rfkill(""), [])

    def test_parse_outros(self):
        self.assertTrue(jp.parse_nmcli_radio("enabled\n"))
        self.assertFalse(jp.parse_nmcli_radio("disabled"))
        self.assertIsNone(jp.parse_nmcli_radio(""))
        self.assertTrue(jp.parse_bluetoothctl_show("Controller AA\n\tPowered: yes\n"))
        self.assertIsNone(jp.parse_bluetoothctl_show("No default controller available"))
        self.assertEqual(jp.parse_ssid_wpa("bssid=a\nssid=Casa\n"), "Casa")

    def _sys(self, wireless=True, up=True):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "wlan0", "wireless" if wireless else "x"))
        with open(os.path.join(d, "wlan0", "operstate"), "w") as f:
            f.write("up" if up else "down")
        return d

    def test_wifi_sem_dispositivo_some(self):
        d = tempfile.mkdtemp()
        r = jp.estado_wifi(rodar=lambda c: "", which=lambda n: None, sysnet=d)
        self.assertFalse(r["presente"])

    def test_wifi_void_sem_nm_so_estado(self):
        # Void típico: dhcpcd + wpa_supplicant, sem nmcli e sem permissão no rfkill: nada de toggle falso
        r = jp.estado_wifi(rodar=lambda c: "ssid=Casa\n" if c[0] == "wpa_cli" else "",
                           which=lambda n: "/x" if n == "wpa_cli" else None, sysnet=self._sys(), gravavel=lambda: False)
        self.assertTrue(r["presente"] and r["ligado"])
        self.assertIsNone(r["controle"])
        self.assertEqual(r["detalhe"], "Casa")
        self.assertIsNone(jp.comando_alternar("wifi", r))

    def test_wifi_rfkill_gravavel(self):
        r = jp.estado_wifi(rodar=lambda c: self.RF_LIGADO, which=lambda n: "/x" if n == "rfkill" else None,
                           sysnet=self._sys(), gravavel=lambda: True)
        self.assertEqual(r["controle"], "rfkill")
        self.assertEqual(jp.comando_alternar("wifi", r), ["rfkill", "block", "wifi"])

    def test_wifi_nmcli(self):
        r = jp.estado_wifi(rodar=lambda c: "disabled\n" if c[0] == "nmcli" else "",
                           which=lambda n: "/x" if n == "nmcli" else None, sysnet=self._sys(up=False))
        self.assertFalse(r["ligado"])
        self.assertEqual(jp.comando_alternar("wifi", r), ["nmcli", "radio", "wifi", "on"])

    def test_wifi_rfkill_bloqueado_por_hardware(self):
        hard = "0: phy0: Wireless LAN\n\tSoft blocked: no\n\tHard blocked: yes\n"
        r = jp.estado_wifi(rodar=lambda c: hard, which=lambda n: "/x" if n == "rfkill" else None,
                           sysnet=self._sys(), gravavel=lambda: True)
        self.assertFalse(r["ligado"])
        self.assertIsNone(r["controle"])

    def test_bluetooth(self):
        r = jp.estado_bluetooth(rodar=lambda c: "Powered: no\n", which=lambda n: "/x")
        self.assertEqual((r["presente"], r["ligado"]), (True, False))
        self.assertEqual(jp.comando_alternar("bt", r), ["bluetoothctl", "power", "on"])
        r = jp.estado_bluetooth(rodar=lambda c: "No default controller available", which=lambda n: "/x" if n == "bluetoothctl" else None)
        self.assertFalse(r["presente"])

    def test_bluetooth_rfkill(self):
        r = jp.estado_bluetooth(rodar=lambda c: self.RF_SOFT, which=lambda n: "/x" if n == "rfkill" else None,
                                gravavel=lambda: True)
        self.assertEqual((r["ligado"], r["controle"]), (False, "rfkill"))
        self.assertEqual(jp.comando_alternar("bt", r), ["rfkill", "unblock", "bluetooth"])

    def test_alternar_sem_controle_nao_finge(self):
        rd = jp.Radios()
        rd.wifi = {"presente": True, "ligado": True, "controle": None, "detalhe": ""}
        with mock.patch.object(jp.threading, "Thread") as th:
            self.assertFalse(rd.alternar_async("wifi"))
            th.assert_not_called()


@PULAR
class TestPainelFumaca(unittest.TestCase):
    """Com o tkinter de verdade só roda se houver display; aqui só confere que desenhar não levanta exceção."""

    def _barra(self):
        b = mock.MagicMock()
        b.winfo_width.return_value = 1900
        b.HEIGHT = 44
        b.dados = {"vol": 40, "muted": False, "ram": 42.0, "cpu": 90.0, "kbd": "br"}
        b.font.actual.return_value = "mono"
        return b

    def test_abre_e_desenha(self):
        if not isinstance(jp.tk.Toplevel, type) or jp.tk.Toplevel.__module__ != "tkinter":
            pass
        toast = {"pid": 1, "unread": 1, "critical": False, "dnd": False,
                 "history": [{"id": 1, "app": "Firefox", "resumo": "oi", "corpo": "x" * 300, "urgencia": 1,
                              "hora": time.time(), "lida": False}]}
        with mock.patch.object(jp, "ler_estado_toast", return_value=toast), \
                mock.patch.object(jp, "enviar_comando_toast") as env, \
                mock.patch.object(jp.RADIOS, "atualizar_async"):
            p = jp.PainelCentral(self._barra())
            self.assertGreater(p._h, 200)
            self.assertTrue(any(h[4] == "limpar" for h in p.hits))
            self.assertTrue(any(h[4] == "vol" for h in p.hits))
            lim = next(h for h in p.hits if h[4] == "limpar")
            ev = mock.Mock(x=(lim[0] + lim[2]) / 2, y=(lim[1] + lim[3]) / 2)
            p._ao_clicar(ev)
            env.assert_called_with("limpar")

    def test_sem_jtoast_nao_quebra(self):
        with mock.patch.object(jp, "ler_estado_toast", return_value={}), mock.patch.object(jp.RADIOS, "atualizar_async"):
            p = jp.PainelCentral(self._barra())
            dnd = [b for b in p._botoes() if b[0] == "dnd"][0]
            self.assertFalse(dnd[4])          # sem JToast o botão não é clicável
            self.assertEqual(dnd[2], "sem JToast")


if __name__ == "__main__":
    unittest.main()


class TestMedidores(unittest.TestCase):
    def test_cor_nivel(self):
        self.assertEqual(jp.cor_nivel(None), jp.DIM)
        self.assertEqual(jp.cor_nivel(10), jp.GREEN)
        self.assertEqual(jp.cor_nivel(70), jp.YELLOW)
        self.assertEqual(jp.cor_nivel(90), jp.RED)


@PULAR
class TestRemoverUma(unittest.TestCase):
    def test_x_envia_comando_e_esconde_so_o_card(self):
        hist = [{"id": i, "app": "A", "resumo": f"n{i}", "corpo": "", "urgencia": 1, "hora": time.time(), "lida": True}
                for i in (7, 8)]
        toast = {"pid": 1, "unread": 0, "critical": False, "dnd": False, "history": hist}
        b = mock.MagicMock()
        b.winfo_width.return_value, b.HEIGHT, b.dados = 1900, 44, {}
        b.font.actual.return_value = "mono"
        with mock.patch.object(jp, "ler_estado_toast", return_value=toast), \
                mock.patch.object(jp, "enviar_comando_toast", return_value=True) as env, \
                mock.patch.object(jp.RADIOS, "atualizar_async"):
            p = jp.PainelCentral(b)
            xs = [h for h in p.hits if h[4] == "remover"]
            self.assertEqual({h[5] for h in xs}, {7, 8})
            h = next(h for h in xs if h[5] == 7)
            p._ao_clicar(mock.Mock(x=(h[0] + h[2]) / 2, y=(h[1] + h[3]) / 2))
            env.assert_called_with("remover", 7)
            self.assertEqual({h[5] for h in p.hits if h[4] == "remover"}, {8})

    def test_falha_ao_gravar_nao_finge(self):
        hist = [{"id": 7, "app": "A", "resumo": "n", "corpo": "", "urgencia": 1, "hora": time.time(), "lida": True}]
        b = mock.MagicMock()
        b.winfo_width.return_value, b.HEIGHT, b.dados = 1900, 44, {}
        b.font.actual.return_value = "mono"
        with mock.patch.object(jp, "ler_estado_toast", return_value={"pid": 1, "history": hist}), \
                mock.patch.object(jp, "enviar_comando_toast", return_value=False), \
                mock.patch.object(jp.RADIOS, "atualizar_async"):
            p = jp.PainelCentral(b)
            h = next(h for h in p.hits if h[4] == "remover")
            p._ao_clicar(mock.Mock(x=(h[0] + h[2]) / 2, y=(h[1] + h[3]) / 2))
            self.assertTrue(any(h[4] == "remover" for h in p.hits))
