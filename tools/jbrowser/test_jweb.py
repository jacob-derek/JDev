import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jweb


def rota(texto, forcar=None):
    return jweb.rota(jweb.normalizar(texto), forcar)


class Testes(unittest.TestCase):
    def test_rotas(self):
        self.assertEqual(rota("https://lichess.org"), "web")
        self.assertEqual(rota("lichess.org"), "web")
        for local in ("file:///tmp/a.html", "/tmp/a", "./LEIAME.md", "yt:slipknot",
                      "yt slipknot", "https://youtu.be/abc"):
            self.assertEqual(rota(local), "proprio", local)
        self.assertEqual(rota("https://example.com", "proprio"), "proprio")
        self.assertEqual(rota("file:///tmp/a.html", "web"), "web")

    def test_normalizar(self):
        self.assertEqual(jweb.normalizar("lichess.org"), "https://lichess.org")
        self.assertEqual(jweb.normalizar("localhost:8000"), "http://localhost:8000")
        self.assertEqual(jweb.normalizar("abertura siciliana"),
                         "https://duckduckgo.com/?q=abertura+siciliana")

    def test_inicial(self):
        self.assertEqual(jweb.INICIAL, "https://cortisolnewtab.netlify.app/")
        self.assertEqual(jweb.destino_inicial(), jweb.INICIAL)
        self.assertEqual(jweb.destino_inicial("https://lichess.org"), "https://lichess.org")
        self.assertIsNone(jweb.destino_inicial(relacionada=object()))

    def test_animacao_barra(self):
        self.assertEqual(jweb._suave(0), 0)
        self.assertEqual(jweb._suave(1), 1)
        self.assertGreater(jweb._suave(0.5), 0.5)  # cubica de saida, igual JRun/JTerm
        self.assertEqual(jweb._misturar("#000000", "#ffffff", 0), (0.0, 0.0, 0.0))
        self.assertEqual(jweb._misturar("#000000", "#ffffff", 1), (1.0, 1.0, 1.0))

    def test_cor_fundo_sem_flash(self):
        self.assertEqual(jweb.cor_fundo({"bg": "#1a1b26"}), "#1a1b26")  # tema escuro
        self.assertEqual(jweb.cor_fundo({"bg": "#ffffea"}), "#ffffea")  # acme claro: nao forca escuro
        for sem_tema in ({}, None, {"bg": ""}, {"bg": "branco"}, {"bg": "#fff"}):
            self.assertEqual(jweb.cor_fundo(sem_tema), jweb.FUNDO_PADRAO, sem_tema)
        self.assertNotEqual(jweb.FUNDO_PADRAO.lower(), "#ffffff")

    def test_render_seguro_e_cookies(self):
        env = {"JBROWSER_RENDER": "seguro"}
        jweb.preparar_ambiente(env)
        self.assertEqual(env["WEBKIT_DISABLE_DMABUF_RENDERER"], "1")
        self.assertEqual(env["WEBKIT_DISABLE_COMPOSITING_MODE"], "1")
        env2 = {"JBROWSER_RENDER": "seguro", "WEBKIT_DISABLE_DMABUF_RENDERER": "0"}
        jweb.preparar_ambiente(env2)  # escolha explicita do usuario nao e sobrescrita
        self.assertEqual(env2["WEBKIT_DISABLE_DMABUF_RENDERER"], "0")
        env3 = {}
        jweb.preparar_ambiente(env3)
        self.assertNotIn("WEBKIT_DISABLE_DMABUF_RENDERER", env3)
        # padrao libera terceiros: login Google/YouTube fecha entre dominios
        self.assertEqual(jweb.politica_cookies({}), "ALWAYS")
        self.assertEqual(jweb.politica_cookies({"JBROWSER_COOKIES": "terceiros"}), "ALWAYS")
        self.assertEqual(jweb.politica_cookies(
            {"JBROWSER_COOKIES": "sem-terceiros"}), "NO_THIRD_PARTY")
        self.assertEqual(jweb.politica_cookies({"JBROWSER_COOKIES": "nunca"}), "NEVER")

    def test_modos_render_otimizacao(self):
        shm = {"JBROWSER_RENDER": "shm"}
        jweb.preparar_ambiente(shm)
        self.assertEqual(shm["WEBKIT_DISABLE_DMABUF_RENDERER"], "1")
        self.assertNotIn("WEBKIT_DISABLE_COMPOSITING_MODE", shm)  # mantem composicao
        rapido = {"JBROWSER_RENDER": "rapido"}
        jweb.preparar_ambiente(rapido)
        self.assertEqual(rapido["WEBKIT_FORCE_COMPOSITING_MODE"], "1")
        self.assertNotIn("WEBKIT_DISABLE_DMABUF_RENDERER", rapido)
        padrao = {}
        jweb.preparar_ambiente(padrao)
        self.assertEqual(padrao["NO_AT_BRIDGE"], "1")  # a11y fora por padrao
        com_a11y = {"JBROWSER_A11Y": "1"}
        jweb.preparar_ambiente(com_a11y)
        self.assertNotIn("NO_AT_BRIDGE", com_a11y)

    def test_politica_hardware_e_extras(self):
        self.assertEqual(jweb.politica_hardware({}), "ON_DEMAND")
        self.assertEqual(jweb.politica_hardware({"JBROWSER_RENDER": "seguro"}), "NEVER")
        self.assertEqual(jweb.politica_hardware({"JBROWSER_RENDER": "shm"}), "ON_DEMAND")
        self.assertEqual(jweb.politica_hardware({"JBROWSER_RENDER": "rapido"}), "ALWAYS")
        # escolha explicita manda sobre o modo
        self.assertEqual(jweb.politica_hardware(
            {"JBROWSER_RENDER": "seguro", "JBROWSER_WEBKIT_HARDWARE": "always"}), "ALWAYS")
        self.assertFalse(jweb.ortografia({}))
        self.assertTrue(jweb.ortografia({"JBROWSER_ORTOGRAFIA": "1"}))
        self.assertFalse(jweb.mudo_inativa({}))
        self.assertTrue(jweb.mudo_inativa({"JBROWSER_ABAS_INATIVAS": "mudo"}))
        ajustes = dict(jweb.AJUSTES_OTIMIZADOS)
        self.assertTrue(ajustes["set_enable_dns_prefetching"])
        self.assertTrue(ajustes["set_enable_accelerated_2d_canvas"])
        self.assertFalse(ajustes["set_media_playback_requires_user_gesture"])  # avatar toca
        self.assertFalse(ajustes["set_enable_plugins"])
        self.assertFalse(ajustes["set_enable_smooth_scrolling"])

    def test_fonte_mono(self):
        self.assertEqual(jweb.fonte_modo({}), "mono")  # padrao e mono, e o browser dele
        self.assertEqual(jweb.fonte_modo({"JBROWSER_FONTE": "padrao"}), "padrao")
        self.assertEqual(jweb.fonte_modo({"JBROWSER_FONTE": "Iosevka"}), "Iosevka")
        self.assertEqual(jweb.fonte_modo({"JFONT": "Hack"}), "Hack")  # preferencia do JDev
        # JBROWSER_FONTE manda sobre JFONT; nome sujo nao injeta CSS
        self.assertEqual(jweb.fonte_modo(
            {"JBROWSER_FONTE": "mono", "JFONT": "Hack"}), "mono")
        self.assertNotIn(";", jweb.fonte_modo({"JBROWSER_FONTE": "x; } body { color: red"}))
        instaladas = ["DejaVu Sans Mono", "Fira Code", "JetBrains Mono"]
        self.assertEqual(jweb.escolher_fonte_mono(instaladas, {}), "JetBrains Mono")
        self.assertEqual(jweb.escolher_fonte_mono(["DejaVu Sans Mono"], {}),
                         "DejaVu Sans Mono")
        self.assertEqual(jweb.escolher_fonte_mono([], {}), "monospace")
        self.assertIsNone(jweb.escolher_fonte_mono(
            instaladas, {"JBROWSER_FONTE": "padrao"}))
        self.assertEqual(jweb.escolher_fonte_mono(
            [], {"JBROWSER_FONTE": "Iosevka"}), "Iosevka")

    def test_fonte_tamanho_e_folha(self):
        self.assertEqual(jweb.tamanho_fonte({}), 17)
        self.assertEqual(jweb.tamanho_fonte({"JBROWSER_FONTE_TAMANHO": "19"}), 19)
        self.assertEqual(jweb.tamanho_fonte({"JBROWSER_FONTE_TAMANHO": "99"}), 24)
        self.assertEqual(jweb.tamanho_fonte({"JBROWSER_FONTE_TAMANHO": "3"}), 12)
        self.assertEqual(jweb.tamanho_fonte({"JBROWSER_FONTE_TAMANHO": "grande"}), 17)
        folha = jweb.css_fonte({}, familia="JetBrains Mono")
        self.assertIn('"JetBrains Mono"', folha)
        self.assertIn("line-height: 1.6", folha)  # respiro entre linhas
        self.assertIn("letter-spacing: 0.01em", folha)  # letra nao espremida
        self.assertIn('[class*="icon" i]', folha)  # icone de fonte fora da regra
        self.assertIn("svg", folha)
        self.assertNotIn("font-size", folha)  # tamanho vai pelo ajuste, nao explode 62.5%
        self.assertIsNone(jweb.css_fonte({"JBROWSER_FONTE": "padrao"}, familia=None))
        self.assertIn("Noto Color Emoji", jweb.pilha_fonte("Hack"))

    def test_cookies_resumo_sem_valor(self):
        cookies = [
            {"name": "SID", "domain": ".google.com", "path": "/",
             "value": "segredo", "secure": True, "http_only": True},
            {"name": "VISITOR", "domain": "youtube.com", "path": "/",
             "value": "outro-segredo"},
            {"name": "PREF", "domain": ".youtube.com", "path": "/watch",
             "value": "x", "expires": "2027-01-01 00:00:00"},
        ]
        grupos = jweb.agrupar_cookies(cookies)
        self.assertEqual(list(grupos), ["google.com", "youtube.com"])
        self.assertEqual([c["nome"] for c in grupos["youtube.com"]], ["PREF", "VISITOR"])
        texto = repr(grupos)
        self.assertNotIn("segredo", texto)  # valor nunca vai para UI/print
        self.assertNotIn("value", texto)
        self.assertTrue(grupos["google.com"][0]["seguro"])
        self.assertTrue(grupos["google.com"][0]["http_only"])
        self.assertEqual(grupos["youtube.com"][0]["expira"], "2027-01-01")
        self.assertEqual(list(jweb.filtrar_cookies(grupos, "you")), ["youtube.com"])
        self.assertEqual(list(jweb.filtrar_cookies(grupos, "sid")), ["google.com"])
        self.assertTrue(jweb.terceiros_ligados("ALWAYS"))
        self.assertFalse(jweb.terceiros_ligados("NO_THIRD_PARTY"))
        self.assertEqual(jweb.politica_terceiros(True), "ALWAYS")
        self.assertEqual(jweb.politica_terceiros(False), "NO_THIRD_PARTY")

    def test_perfil(self):
        self.assertEqual(jweb.pasta_perfil(), Path.home() / ".local/share/jbrowser/webkit")

    def test_sessao_persistente_google(self):
        pastas = jweb.pastas_perfil(Path("/tmp/perfil-jbrowser"))
        self.assertEqual(pastas["dados"], Path("/tmp/perfil-jbrowser/data"))
        self.assertEqual(pastas["cache"], Path("/tmp/perfil-jbrowser/cache"))
        self.assertEqual(pastas["cookies"],
                         Path("/tmp/perfil-jbrowser/cookies.sqlite"))
        ajustes = dict(jweb.AJUSTES_OTIMIZADOS)
        self.assertTrue(ajustes["set_enable_html5_local_storage"])
        self.assertTrue(ajustes["set_enable_html5_database"])  # IndexedDB
        self.assertTrue(ajustes["set_javascript_can_open_windows_automatically"])
        # UA do motor real (WebKit/Safari), sem fingir Chrome
        self.assertIn("AppleWebKit", jweb.UA)
        self.assertNotIn("Chrome", jweb.UA)

    def test_chess_leve(self):
        self.assertTrue(jweb.eh_chess("https://www.chess.com/play/online"))
        self.assertTrue(jweb.eh_chess("https://chess.com/game/123"))
        self.assertTrue(jweb.eh_chess("https://api.chess.com/pub/player/x"))
        for fora in ("https://lichess.org", "https://chess.com.evil.com",
                     "https://evilchess.com", "", None):
            self.assertFalse(jweb.eh_chess(fora), fora)
        # allowlist so do Chess.com: nenhum outro site recebe a folha
        self.assertTrue(all("chess.com" in padrao for padrao in jweb.CHESS_PADROES))
        folha = jweb.css_chess({})
        self.assertIn("animation-duration: 0.01ms", folha)  # animacao nao gasta quadro
        self.assertIn("transition-duration: 0.01ms", folha)  # peca chega na hora
        self.assertIn("box-shadow: none", folha)
        self.assertIn("backdrop-filter: none", folha)  # blur fora
        self.assertIn("will-change: auto", folha)  # sem camada nova a cada quadro
        self.assertIn("confetti", folha)  # particula de fim de partida some
        self.assertIn("[class*='clock' i]", folha)  # relogio sem pulsar...
        # ...mas nada esconde tabuleiro, peca, casa ou o proprio relogio:
        # display:none so para enfeite (confete/particula/celebracao)
        for trecho in folha.split("}"):
            if "display: none" in trecho:
                self.assertTrue(any(x in trecho for x in
                                    ("confetti", "particle", "firework", "celebration")),
                                trecho)
        self.assertNotIn("visibility: hidden", folha)
        # opt-out explicito volta ao site como ele e
        self.assertIsNone(jweb.css_chess({"JBROWSER_CHESS": "normal"}))
        self.assertFalse(jweb.chess_leve({"JBROWSER_CHESS": "off"}))
        self.assertTrue(jweb.chess_leve({}))

    def test_downloads_tamanho_e_progresso(self):
        self.assertEqual(jweb.formatar_tamanho(0), "0 B")
        self.assertEqual(jweb.formatar_tamanho(512), "512 B")
        self.assertEqual(jweb.formatar_tamanho(1536), "1,5 KB")
        self.assertEqual(jweb.formatar_tamanho(10 * 1024 * 1024), "10 MB")
        self.assertEqual(jweb.formatar_tamanho(None), "—")
        self.assertEqual(jweb.formatar_tamanho(-3), "—")
        baixando = jweb.resumir_download(
            {"caminho": "/home/x/Downloads/jogo.zip", "estado": "baixando",
             "tamanho": 10 * 1024 * 1024, "baixado": 5 * 1024 * 1024,
             "progresso": 0.5})
        self.assertEqual(baixando["nome"], "jogo.zip")
        self.assertEqual(baixando["tamanho"], "10 MB")
        self.assertEqual(baixando["progresso_pct"], 50)
        self.assertIn("50%", baixando["progresso_texto"])
        self.assertEqual(baixando["estado_texto"], "Baixando")
        pronto = jweb.resumir_download(
            {"nome": "a.pdf", "estado": "concluido", "tamanho": 2048})
        self.assertEqual(pronto["progresso_pct"], 100)
        self.assertEqual(pronto["progresso_texto"], "2 KB")
        sem_total = jweb.resumir_download(
            {"nome": "b.bin", "estado": "baixando", "baixado": 1024})
        self.assertIn("baixados", sem_total["progresso_texto"])

    def test_downloads_historico(self):
        self.assertEqual(jweb.pasta_downloads({}), Path.home() / "Downloads")
        self.assertEqual(jweb.pasta_downloads({"JBROWSER_DOWNLOADS": "/tmp/baixados"}),
                         Path("/tmp/baixados"))
        itens = []
        for i in range(105):  # recente primeiro, preso no limite
            itens = jweb.adicionar_download(
                itens, {"nome": f"f{i}.zip", "caminho": f"/tmp/f{i}.zip",
                        "estado": "concluido", "tamanho": i})
        self.assertEqual(len(itens), jweb.DOWNLOADS_LIMITE)
        self.assertEqual(itens[0]["nome"], "f104.zip")
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta) / "perfil" / "downloads.json"
            vivos = [{"nome": "x.zip", "caminho": "/tmp/x.zip",
                      "estado": "baixando", "tamanho": 10, "_obj": object()},
                     {"nome": "y.pdf", "caminho": "/tmp/y.pdf",
                      "estado": "concluido", "tamanho": 20}]
            self.assertTrue(jweb.salvar_historico_downloads(vivos, arquivo))
            # objeto vivo do WebKit nunca vai para o disco
            self.assertNotIn("_obj", arquivo.read_text(encoding="utf-8"))
            lidos = jweb.carregar_historico_downloads(arquivo)
            # quem estava baixando ao fechar volta interrompido, nao "baixando"
            self.assertEqual([i["estado"] for i in lidos],
                             ["interrompido", "concluido"])
            arquivo.write_text("nao e json", encoding="utf-8")
            self.assertEqual(jweb.carregar_historico_downloads(arquivo), [])
            arquivo.write_text(json.dumps([{"sem": "nome"}, 42]), encoding="utf-8")
            self.assertEqual(jweb.carregar_historico_downloads(arquivo), [])

    def test_sem_dependencia(self):
        with mock.patch.dict(sys.modules, {"gi": None}):
            with self.assertRaisesRegex(jweb.FaltaDependencia, "xbps-install"):
                jweb.carregar_gtk()
            self.assertIn("xbps-install", jweb.abrir("https://lichess.org"))


if __name__ == "__main__":
    unittest.main()
