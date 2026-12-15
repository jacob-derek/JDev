"""Testes do JSprites (lógica, entrada, editor e desenho — sem terminal real)."""
import argparse
import importlib.util
import json
import re
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_AQUI = Path(__file__).resolve().parent
_CANDIDATOS = (_AQUI.parent / "tools" / "JSprites.py", _AQUI / "JSprites.py",
               _AQUI.parent / "JSprites.py")
_CAMINHO = next((c for c in _CANDIDATOS if c.is_file()), _CANDIDATOS[0])
_spec = importlib.util.spec_from_file_location("JSprites", _CAMINHO)
js = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(js)

VERMELHO = "#ff004d"


def mouse(botao, x, y, acao="press"):
    return ("mouse", botao, x, y, acao)


def tecla(*nomes):
    return [("tecla", n) for n in nomes]


def celula_de(ed, x, y):
    """Coordenada de tela (base 1) da célula (x, y) segundo o layout atual."""
    lay = ed._layout()
    return lay["grid_x"] + 2 * x, lay["grid_y"] + y


def paleta_xy(ed, k):
    """Coordenada de tela da entrada k da paleta (0 = transparente)."""
    lay = ed._layout()
    return (lay["pal_x"] + (k % js.PAL_POR_LINHA) * js.LARGURA_SWATCH + 1,
            lay["pal_y"] + 2 * (k // js.PAL_POR_LINHA))


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def linhas_visiveis(quadro):
    """{linha: texto sem escapes} de um quadro do desenhar()."""
    return {int(m[1]): _ANSI.sub("", m[2])
            for m in re.finditer(r"\x1b\[(\d+);1H(.*?)(?=\x1b\[\d+;1H|$)",
                                 quadro, re.S)}


class TestCores(unittest.TestCase):
    def test_normaliza(self):
        self.assertEqual(js.normalizar_hex("#FFF"), "#ffffff")
        self.assertEqual(js.normalizar_hex("FF004D"), "#ff004d")

    def test_invalida(self):
        for ruim in ("", "#12", "#gggggg", "vermelho", "#1234567"):
            with self.assertRaises(ValueError, msg=ruim):
                js.normalizar_hex(ruim)

    def test_pico8_tem_16_cores_validas(self):
        self.assertEqual(len(js.PALETAS["pico8"]), 16)
        for c in js.PALETAS["pico8"]:
            self.assertEqual(js.normalizar_hex(c), c)


class TestSprite(unittest.TestCase):
    def test_comeca_transparente(self):
        s = js.Sprite(4, 3)
        self.assertEqual(s.pixels, [[None] * 4 for _ in range(3)])

    def test_pintar_e_fora_da_grade(self):
        s = js.Sprite(4, 4)
        self.assertTrue(s.pintar(1, 2, "#F00"))
        self.assertEqual(s.cor_em(1, 2), "#ff0000")
        self.assertFalse(s.pintar(1, 2, "#ff0000"))   # nada mudou
        self.assertFalse(s.pintar(9, 9, "#ff0000"))   # fora
        self.assertFalse(s.pintar(-1, 0, "#ff0000"))

    def test_balde_enche_so_a_regiao_conectada(self):
        s = js.Sprite(5, 1)
        s.pintar(2, 0, "#000000")                     # parede no meio
        self.assertEqual(s.preencher(0, 0, "#ff0000"), 2)
        self.assertEqual(s.pixels[0], ["#ff0000", "#ff0000", "#000000", None, None])

    def test_balde_com_a_mesma_cor_nao_faz_nada(self):
        s = js.Sprite(3, 3)
        s.preencher(0, 0, "#ff0000")
        self.assertEqual(s.preencher(1, 1, "#ff0000"), 0)

    def test_balde_transparente_apaga_regiao(self):
        s = js.Sprite(3, 3)
        s.preencher(0, 0, "#ff0000")
        self.assertEqual(s.preencher(0, 0, None), 9)
        self.assertTrue(all(c is None for l in s.pixels for c in l))

    def test_redimensiona_mantendo_o_canto(self):
        s = js.Sprite(3, 3)
        s.pintar(0, 0, "#ff0000")
        s.pintar(2, 2, "#00ff00")
        s.redimensionar(2, 4)
        self.assertEqual((s.largura, s.altura), (2, 4))
        self.assertEqual(s.pixels[0][0], "#ff0000")
        self.assertEqual(len(s.pixels), 4)
        s.redimensionar(5, 5)
        self.assertEqual(s.pixels[0][0], "#ff0000")
        self.assertIsNone(s.pixels[4][4])

    def test_tamanho_invalido(self):
        for t in ((0, 4), (4, 0), (js.TAM_MAX + 1, 4)):
            with self.assertRaises(ValueError):
                js.Sprite(*t)
        with self.assertRaises(ValueError):
            js.Sprite(4, 4).redimensionar(0, 3)


class TestExportar(unittest.TestCase):
    def setUp(self):
        self.s = js.Sprite(3, 2)
        self.s.pintar(0, 0, "#ff004d")
        self.s.pintar(2, 1, "#29adff")

    def test_json_tem_matriz_de_hex_e_null(self):
        d = json.loads(self.s.exportar_json())
        self.assertEqual(d["largura"], 3)
        self.assertEqual(d["altura"], 2)
        self.assertEqual(d["pixels"], [["#ff004d", None, None], [None, None, "#29adff"]])
        self.assertEqual(d["paleta"], js.PALETAS["pico8"])

    def test_json_volta_igual(self):
        volta = js.Sprite.de_dict(json.loads(self.s.exportar_json()))
        self.assertEqual(volta.pixels, self.s.pixels)
        self.assertEqual(volta.paleta, self.s.paleta)

    def test_python_e_executavel_e_igual(self):
        ns = {}
        exec(self.s.exportar_python(), ns)
        self.assertEqual(ns["PIXELS"], self.s.pixels)
        self.assertEqual((ns["LARGURA"], ns["ALTURA"]), (3, 2))
        self.assertEqual(ns["PALETA"], self.s.paleta)

    def test_de_dict_rejeita_lixo(self):
        for ruim in (None, {}, {"pixels": []}, {"pixels": [[None], [None, None]]},
                     {"pixels": [["#zzz"]]}, {"pixels": "oi"}):
            with self.assertRaises(ValueError, msg=str(ruim)):
                js.Sprite.de_dict(ruim)

    def test_carrega_json_e_python(self):
        with tempfile.TemporaryDirectory() as d:
            pj, pp = Path(d, "a.json"), Path(d, "a.py")
            pj.write_text(self.s.exportar_json())
            pp.write_text(self.s.exportar_python())
            self.assertEqual(js.carregar(pj).pixels, self.s.pixels)
            self.assertEqual(js.carregar(pp).pixels, self.s.pixels)

    def test_carregar_py_nao_executa_codigo(self):
        with tempfile.TemporaryDirectory() as d:
            marca = Path(d, "marca")
            p = Path(d, "mau.py")
            p.write_text(f"open({str(marca)!r}, 'w').write('x')\nPIXELS = [[None]]\n")
            self.assertEqual(js.carregar(p).pixels, [[None]])
            self.assertFalse(marca.exists())


class TestEntrada(unittest.TestCase):
    def test_setas_e_teclas(self):
        self.assertEqual(js.interpretar(b"\x1b[A\x1b[B\x1b[C\x1b[D"),
                         tecla("cima", "baixo", "dir", "esq"))
        self.assertEqual(js.interpretar(b"x \r\x7f\t"),
                         tecla("x", " ", "enter", "backspace", "tab"))

    def test_esc_sozinho(self):
        self.assertEqual(js.interpretar(b"\x1b"), tecla("esc"))

    def test_ctrl_c(self):
        self.assertEqual(js.interpretar(b"\x03"), tecla("ctrl-c"))

    def test_mouse_press_drag_release(self):
        self.assertEqual(js.interpretar(b"\x1b[<0;10;5M"), [mouse("esq", 10, 5, "press")])
        self.assertEqual(js.interpretar(b"\x1b[<32;11;5M"), [mouse("esq", 11, 5, "drag")])
        self.assertEqual(js.interpretar(b"\x1b[<0;11;5m"), [mouse("esq", 11, 5, "release")])
        self.assertEqual(js.interpretar(b"\x1b[<2;3;4M"), [mouse("dir", 3, 4, "press")])
        self.assertEqual(js.interpretar(b"\x1b[<1;3;4M"), [mouse("meio", 3, 4, "press")])

    def test_roda_e_movimento_sem_botao(self):
        self.assertEqual(js.interpretar(b"\x1b[<64;1;1M"), [mouse("roda_cima", 1, 1)])
        self.assertEqual(js.interpretar(b"\x1b[<65;1;1M"), [mouse("roda_baixo", 1, 1)])
        self.assertEqual(js.interpretar(b"\x1b[<35;5;5M"), [])

    def test_misturado(self):
        evs = js.interpretar(b"a\x1b[<0;3;3Mb")
        self.assertEqual(evs, [("tecla", "a"), mouse("esq", 3, 3), ("tecla", "b")])


class TestEditor(unittest.TestCase):
    def setUp(self):
        self.ed = js.Editor(js.Sprite(8, 8), tela=(100, 40))
        self.ed.sel = self.ed.entradas().index(VERMELHO)

    def celula(self, x, y):
        return celula_de(self.ed, x, y)

    def vai(self, *evs):
        for ev in evs:
            self.ed.tratar(ev)

    def test_clique_pinta_e_move_cursor(self):
        self.vai(mouse("esq", *self.celula(3, 2)))
        self.assertEqual(self.ed.sprite.cor_em(3, 2), VERMELHO)
        self.assertEqual((self.ed.cx, self.ed.cy), (3, 2))
        self.assertTrue(self.ed.sujo)

    def test_segunda_coluna_da_celula_tambem_pinta(self):
        mx, my = self.celula(3, 2)
        self.vai(mouse("esq", mx + 1, my))
        self.assertEqual(self.ed.sprite.cor_em(3, 2), VERMELHO)

    def test_arrastar_pinta_varias(self):
        self.vai(mouse("esq", *self.celula(0, 0)),
                 mouse("esq", *self.celula(1, 0), "drag"),
                 mouse("esq", *self.celula(2, 0), "drag"),
                 mouse("esq", *self.celula(2, 0), "release"),
                 mouse("esq", *self.celula(3, 0), "drag"))   # solto: não pinta
        self.assertEqual(self.ed.sprite.pixels[0][:4], [VERMELHO] * 3 + [None])

    def test_arrastar_e_um_desfazer_so(self):
        self.vai(mouse("esq", *self.celula(0, 0)),
                 mouse("esq", *self.celula(1, 0), "drag"),
                 mouse("esq", *self.celula(1, 0), "release"))
        self.vai(*tecla("u"))
        self.assertEqual(self.ed.sprite.pixels[0][:2], [None, None])

    def test_botao_direito_apaga(self):
        self.vai(mouse("esq", *self.celula(1, 1)),
                 mouse("dir", *self.celula(1, 1)))
        self.assertIsNone(self.ed.sprite.cor_em(1, 1))

    def test_botao_do_meio_pega_cor(self):
        self.ed.sprite.pintar(4, 4, "#00e436")
        self.vai(mouse("meio", *self.celula(4, 4)))
        self.assertEqual(self.ed.cor_atual(), "#00e436")

    def test_conta_gotas_com_cor_fora_da_paleta_adiciona(self):
        self.ed.sprite.pintar(0, 0, "#123456")
        self.vai(*tecla("i"))
        self.assertEqual(self.ed.cor_atual(), "#123456")
        self.assertIn("#123456", self.ed.sprite.paleta)

    def test_clique_na_paleta_escolhe_cor(self):
        # entrada 0 = transparente, entrada 1 = primeira cor do pico8
        self.vai(mouse("esq", *paleta_xy(self.ed, 1)))
        self.assertEqual(self.ed.cor_atual(), js.PALETAS["pico8"][0])
        self.vai(mouse("esq", *paleta_xy(self.ed, 0)))
        self.assertIsNone(self.ed.cor_atual())

    def test_clique_na_paleta_nao_pinta_a_grade(self):
        self.vai(mouse("esq", *paleta_xy(self.ed, 1)))
        self.assertFalse(self.ed.sujo)

    def test_roda_troca_de_cor(self):
        antes = self.ed.sel
        self.vai(mouse("roda_baixo", 1, 1))
        self.assertEqual(self.ed.sel, antes + 1)
        self.vai(mouse("roda_cima", 1, 1), mouse("roda_cima", 1, 1))
        self.assertEqual(self.ed.sel, antes - 1)

    def test_fora_da_grade_nao_faz_nada(self):
        self.vai(mouse("esq", 1, 1), mouse("esq", 200, 200), mouse("esq", *self.celula(8, 0)))
        self.assertFalse(self.ed.sujo)

    def test_teclado_move_limita_e_pinta(self):
        self.vai(*tecla("esq", "cima"))
        self.assertEqual((self.ed.cx, self.ed.cy), (0, 0))
        self.vai(*tecla("dir", "dir", "baixo", " "))
        self.assertEqual(self.ed.sprite.cor_em(2, 1), VERMELHO)
        self.vai(*tecla("x"))
        self.assertIsNone(self.ed.sprite.cor_em(2, 1))

    def test_cores_com_colchetes_dao_a_volta(self):
        n = len(self.ed.entradas())
        self.ed.sel = 0
        self.vai(*tecla("["))
        self.assertEqual(self.ed.sel, n - 1)
        self.vai(*tecla("]"))
        self.assertEqual(self.ed.sel, 0)

    def test_balde_pelo_teclado(self):
        self.vai(*tecla("f", " "))
        self.assertEqual(self.ed.modo, "balde")
        self.assertTrue(all(c == VERMELHO for l in self.ed.sprite.pixels for c in l))
        self.vai(*tecla("u"))
        self.assertTrue(all(c is None for l in self.ed.sprite.pixels for c in l))

    def test_balde_com_mouse_nao_arrasta(self):
        self.vai(*tecla("f"), mouse("esq", *self.celula(0, 0)),
                 mouse("esq", *self.celula(1, 0), "drag"))
        self.assertTrue(all(c == VERMELHO for l in self.ed.sprite.pixels for c in l))

    def test_desfazer_sem_historia(self):
        self.vai(*tecla("u"))
        self.assertIn("nada", self.ed.msg)

    def test_limpar_e_desfazer(self):
        self.vai(*tecla(" ", "c"))
        self.assertIsNone(self.ed.sprite.cor_em(0, 0))
        self.vai(*tecla("u"))
        self.assertEqual(self.ed.sprite.cor_em(0, 0), VERMELHO)

    def test_hex_adiciona_na_paleta_e_seleciona(self):
        self.vai(*tecla("h"))
        self.assertIsNotNone(self.ed.prompt)
        self.vai(*tecla("backspace", "#", "a", "b", "c", "enter"))
        self.assertIsNone(self.ed.prompt)
        self.assertEqual(self.ed.cor_atual(), "#aabbcc")
        self.assertEqual(self.ed.sprite.paleta[-1], "#aabbcc")

    def test_hex_invalido_avisa(self):
        self.vai(*tecla("h", "z", "enter"))
        self.assertIn("inválida", self.ed.msg)
        self.assertNotIn("#z", self.ed.sprite.paleta)

    def test_hex_repetido_nao_duplica(self):
        n = len(self.ed.sprite.paleta)
        self.vai(*tecla("h", "backspace", "#", "f", "f", "0", "0", "4", "d", "enter"))
        self.assertEqual(len(self.ed.sprite.paleta), n)

    def test_prompt_cancela_com_esc_e_ignora_mouse(self):
        self.vai(*tecla("h", "esc"))
        self.assertIsNone(self.ed.prompt)
        self.vai(*tecla("h"), mouse("esq", *self.celula(0, 0)))
        self.assertFalse(self.ed.sujo)

    def test_prompt_nao_dispara_atalhos(self):
        self.vai(*tecla("h", "q", "c", "s"))
        self.assertFalse(self.ed.sair)

    def test_redimensiona(self):
        self.vai(*tecla(" ", "r"))
        for _ in range(3):
            self.vai(*tecla("backspace"))
        self.vai(*tecla("backspace", "backspace", "backspace", "5", "x", "3", "enter"))
        self.assertEqual((self.ed.sprite.largura, self.ed.sprite.altura), (5, 3))
        self.assertEqual(self.ed.sprite.cor_em(0, 0), VERMELHO)
        self.vai(*tecla("u"))
        self.assertEqual((self.ed.sprite.largura, self.ed.sprite.altura), (8, 8))

    def test_redimensiona_recusa_invalido_e_grande_demais(self):
        for txt in ("0x4", "abc", "8", "99x99"):
            self.ed._tamanho(txt)
            self.assertEqual((self.ed.sprite.largura, self.ed.sprite.altura), (8, 8), txt)
        self.ed.tela = (30, 20)
        self.ed._tamanho("32x32")
        self.assertIn("não cabe", self.ed.msg)
        self.assertEqual(self.ed.sprite.largura, 8)

    def test_desfazer_apos_diminuir_prende_o_cursor(self):
        self.ed.cx, self.ed.cy = 7, 7
        self.ed._tamanho("4x4")
        self.assertEqual((self.ed.cx, self.ed.cy), (3, 3))
        self.vai(*tecla("u"))
        self.assertEqual(self.ed.sprite.largura, 8)

    def test_trocar_paleta(self):
        self.vai(*tecla("p"))
        self.assertEqual(self.ed.sprite.paleta, js.PALETAS["gameboy"])
        self.assertLess(self.ed.sel, len(self.ed.entradas()))
        self.vai(*tecla("p"))
        self.assertEqual(self.ed.sprite.paleta, js.PALETAS["pico8"])

    def test_sair_pede_confirmacao_se_sujo(self):
        self.vai(*tecla(" ", "q"))
        self.assertFalse(self.ed.sair)
        self.vai(*tecla("q"))
        self.assertTrue(self.ed.sair)

    def test_confirmacao_de_sair_zera_se_fizer_outra_coisa(self):
        self.vai(*tecla(" ", "q", "dir", "q"))
        self.assertFalse(self.ed.sair)

    def test_sair_direto_se_limpo(self):
        self.vai(*tecla("q"))
        self.assertTrue(self.ed.sair)

    def test_ctrl_c_nao_perde_trabalho(self):
        self.vai(*tecla(" ", "ctrl-c"))
        self.assertFalse(self.ed.sair)


class TestSalvar(unittest.TestCase):
    def test_salva_json_e_limpa_o_asterisco(self):
        with tempfile.TemporaryDirectory() as d:
            ed = js.Editor(js.Sprite(4, 4), Path(d, "x.json"), tela=(100, 40))
            ed.sel = ed.entradas().index(VERMELHO)
            ed.tratar(("tecla", " "))
            self.assertTrue(ed.sujo)
            ed.tratar(("tecla", "s"))
            self.assertFalse(ed.sujo)
            d1 = json.loads(Path(d, "x.json").read_text())
            self.assertEqual(d1["pixels"][0][0], VERMELHO)

    def test_sem_nome_pergunta_e_salva(self):
        with tempfile.TemporaryDirectory() as d:
            ed = js.Editor(js.Sprite(2, 2), None, tela=(100, 40))
            ed.tratar(("tecla", "s"))
            self.assertIsNotNone(ed.prompt)
            ed.prompt["texto"] = str(Path(d, "novo"))      # sem extensão → .json
            ed.tratar(("tecla", "enter"))
            self.assertTrue(Path(d, "novo.json").exists())
            self.assertEqual(ed.caminho, Path(d, "novo.json"))

    def test_exporta_python_sem_trocar_o_arquivo_de_trabalho(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d, "x.json")
            ed = js.Editor(js.Sprite(2, 2), base, tela=(100, 40))
            ed.tratar(("tecla", " "))
            ed._exportar(str(Path(d, "x.py")))
            self.assertTrue(Path(d, "x.py").exists())
            self.assertEqual(ed.caminho, base)
            self.assertTrue(ed.sujo)       # o arquivo de trabalho ainda não foi salvo
            ns = {}
            exec(Path(d, "x.py").read_text(), ns)
            self.assertEqual(ns["LARGURA"], 2)

    def test_erro_de_escrita_nao_derruba(self):
        ed = js.Editor(js.Sprite(2, 2), Path("/nao/existe/x.json"), tela=(100, 40))
        ed.tratar(("tecla", "s"))
        self.assertIn("erro ao salvar", ed.msg)


class TestDesenho(unittest.TestCase):
    def test_tem_cor_verdadeira_dos_pixels(self):
        ed = js.Editor(js.Sprite(4, 4), tela=(100, 40))
        ed.sprite.pintar(2, 2, VERMELHO)
        quadro = ed.desenhar()
        self.assertIn("\x1b[48;2;255;0;77m", quadro)
        self.assertIn("JSprites", quadro)
        self.assertIn("4x4", quadro)

    def test_mostra_cursor_e_selecao(self):
        quadro = js.Editor(js.Sprite(4, 4), tela=(100, 40)).desenhar()
        self.assertIn("[]", quadro)
        self.assertIn("▔▔▔", quadro)

    def test_prompt_aparece(self):
        ed = js.Editor(js.Sprite(4, 4), tela=(100, 40))
        ed.tratar(("tecla", "h"))
        self.assertIn("cor hex", ed.desenhar())

    def test_desenha_qualquer_tamanho_sem_erro(self):
        for t in ((1, 1), (3, 7), (16, 16), (64, 64)):
            ed = js.Editor(js.Sprite(*t), tela=(80, 24))
            self.assertTrue(ed.desenhar())

    def test_paleta_de_cores_grande_quebra_linha(self):
        ed = js.Editor(js.Sprite(4, 4), tela=(100, 40))
        for i in range(20):
            ed._hex("#%06x" % (i * 1000 + 1))
        _y0, linhas = ed._geometria_paleta()
        self.assertEqual(linhas, 3)
        # primeira entrada da 2ª linha
        self.assertEqual(ed._paleta_em(*paleta_xy(ed, js.PAL_POR_LINHA)),
                         js.PAL_POR_LINHA)


class TestCli(unittest.TestCase):
    def test_tamanho_arg(self):
        self.assertEqual(js._tamanho_arg("8x12"), (8, 12))
        with self.assertRaises(argparse.ArgumentTypeError):
            js._tamanho_arg("0x0")
        with self.assertRaises(argparse.ArgumentTypeError):
            js._tamanho_arg("abc")


class TestDecodificador(unittest.TestCase):
    def test_mouse_cortado_em_dois_pedacos(self):
        d = js.Decodificador()
        self.assertEqual(d.feed(b"\x1b[<0;6"), [])
        self.assertTrue(d.pendente)
        self.assertEqual(d.feed(b";5M"), [mouse("esq", 6, 5)])
        self.assertFalse(d.pendente)

    def test_cortado_em_qualquer_ponto_nunca_vira_tecla(self):
        seq = b"\x1b[<0;12;34M"
        for corte in range(1, len(seq)):
            d = js.Decodificador()
            evs = d.feed(seq[:corte]) + d.feed(seq[corte:])
            self.assertEqual(evs, [mouse("esq", 12, 34)], corte)

    def test_utf8_cortado(self):
        d = js.Decodificador()
        e = "é".encode()
        self.assertEqual(d.feed(e[:1]), [])
        self.assertEqual(d.feed(e[1:]), [("tecla", "é")])

    def test_teclas_desconhecidas_sao_ignoradas(self):
        # Home, End, Delete, PgUp, F5, ctrl+seta com modificador, foco
        d = js.Decodificador()
        for seq in (b"\x1b[H", b"\x1b[F", b"\x1b[3~", b"\x1b[5~", b"\x1b[15~",
                    b"\x1b[I", b"\x1b[O", b"\x1bOP", b"\x1b[1;5H"):
            self.assertEqual(d.feed(seq), [], seq)
        self.assertFalse(d.pendente)

    def test_seta_com_modificador_e_ss3_ainda_movem(self):
        d = js.Decodificador()
        self.assertEqual(d.feed(b"\x1b[1;5A"), tecla("cima"))
        self.assertEqual(d.feed(b"\x1bOB"), tecla("baixo"))

    def test_alt_tecla_e_ignorado(self):
        self.assertEqual(js.interpretar(b"\x1bq"), [])

    def test_esc_esc(self):
        self.assertEqual(js.interpretar(b"\x1b\x1b"), tecla("esc", "esc"))

    def test_esc_solto_so_vira_tecla_depois_do_tempo(self):
        d = js.Decodificador()
        self.assertEqual(d.feed(b"\x1b"), [])
        self.assertEqual(d.vazar(), tecla("esc"))
        self.assertFalse(d.pendente)

    def test_sequencia_incompleta_e_descartada_no_tempo(self):
        d = js.Decodificador()
        d.feed(b"\x1b[<0;6")
        self.assertEqual(d.vazar(), [])
        self.assertEqual(d.feed(b"q"), tecla("q"))

    def test_esperas_diferentes_para_esc_e_sequencia(self):
        d = js.Decodificador()
        d.feed(b"\x1b")
        self.assertEqual(d.vazar(0.01), [])                 # ainda pode vir o resto
        self.assertTrue(d.pendente)
        self.assertEqual(d.vazar(js.ESC_ESPERA + 0.01), tecla("esc"))
        d.feed(b"\x1b[<0;6")
        self.assertEqual(d.vazar(0.5), [])                  # sequência: espera mais
        self.assertTrue(d.pendente)
        self.assertEqual(d.feed(b";5M"), [mouse("esq", 6, 5)])
        d.feed(b"\x1b[<0;6")
        d.vazar(js.SEQ_ESPERA + 0.1)
        self.assertFalse(d.pendente)

    def test_mouse_antigo_x10_e_ignorado(self):
        self.assertEqual(js.interpretar(b"\x1b[M !!q"), tecla("q"))

    def test_colar_vira_um_evento_so(self):
        d = js.Decodificador()
        evs = d.feed(b"\x1b[200~cc\nxx\x1b[201~q")
        self.assertEqual(evs, [("colar", "cc\nxx"), ("tecla", "q")])

    def test_colar_em_varios_pedacos(self):
        d = js.Decodificador()
        evs = d.feed(b"\x1b[200~abc") + d.feed(b"def\x1b[20") + d.feed(b"1~")
        self.assertEqual(evs, [("colar", "abcdef")])

    def test_lixo_gigante_nao_trava(self):
        d = js.Decodificador()
        d.feed(b"\x1b[" + b"9" * 10000)
        self.assertEqual(d.feed(b"q"), tecla("q"))

    def test_bytes_invalidos_nao_levantam(self):
        d = js.Decodificador()
        d.feed(bytes(range(256)) * 4)

    def test_fuzz_nunca_levanta(self):
        import random
        rnd = random.Random(7)
        pedacos = [b"\x1b", b"[", b"<", b"0", b";", b"M", b"m", b"A", b"\r", b"q", b"~",
                   b"200", b"201", b"O", b"\xc3", b"\xa9", b"\x7f", b"\x03", b"3"]
        d = js.Decodificador()
        for _ in range(3000):
            d.feed(b"".join(rnd.choice(pedacos) for _ in range(rnd.randint(1, 8))))
            if rnd.random() < 0.2:
                d.vazar()


class TestEditorRobusto(unittest.TestCase):
    def setUp(self):
        self.ed = js.Editor(js.Sprite(6, 6), tela=(100, 40))
        self.ed.sel = self.ed.entradas().index(VERMELHO)

    def test_texto_colado_nunca_vira_atalho(self):
        self.ed.tratar(("colar", "cccuuuqqq sx"))
        self.assertFalse(self.ed.sujo)
        self.assertFalse(self.ed.sair)

    def test_colar_no_prompt_insere_texto_limpo(self):
        self.ed.tratar(("tecla", "h"))
        self.ed.tratar(("colar", "ab\ncd\x1b"))
        self.assertEqual(self.ed.prompt["texto"], "abcd")   # colar substitui a sugestão

    def test_prompt_tem_limite(self):
        self.ed.tratar(("tecla", "h"))
        self.ed.tratar(("colar", "x" * 5000))
        self.assertLessEqual(len(self.ed.prompt["texto"]), js.PROMPT_MAX)

    def test_excecao_num_atalho_nao_derruba(self):
        with tempfile.TemporaryDirectory() as d:
            import os
            os.environ["JSPRITES_LOG"] = str(Path(d, "erro.log"))
            try:
                self.ed.tratar(("tecla", " "))
                self.ed._tecla = lambda nome: 1 / 0
                self.ed.tratar_seguro(("tecla", "c"))
                self.assertIn("erro interno", self.ed.msg)
                self.assertIsNone(self.ed._arrastando)
                self.assertIn("ZeroDivisionError", Path(d, "erro.log").read_text())
                self.assertEqual(self.ed.sprite.cor_em(0, 0), VERMELHO)   # desenho intacto
            finally:
                os.environ.pop("JSPRITES_LOG", None)

    def test_release_perdido_nao_deixa_pincel_preso(self):
        ed = self.ed
        ed.tratar(mouse("esq", *celula_de(ed, 0, 0)))         # pinta e começa a arrastar
        ed.tratar(mouse("esq", *paleta_xy(ed, 0)))            # (release perdido) novo press na paleta
        ed.tratar(mouse("esq", *celula_de(ed, 2, 0), "drag"))
        self.assertIsNone(ed.sprite.cor_em(2, 0))

    def test_arrastar_com_o_botao_errado_nao_pinta(self):
        self.ed.tratar(mouse("esq", *celula_de(self.ed, 0, 0)))
        self.ed.tratar(mouse("dir", *celula_de(self.ed, 1, 0), "drag"))
        self.assertEqual(self.ed.sprite.cor_em(1, 0), None)

    def test_trocar_paleta_preserva_cores_extras(self):
        self.ed._hex("#123456")
        self.ed.tratar(("tecla", "p"))
        self.assertEqual(self.ed.sprite.paleta, js.PALETAS["gameboy"] + ["#123456"])
        self.assertIn("+1", self.ed.msg)

    def test_paleta_tem_limite(self):
        for i in range(js.PALETA_MAX + 10):
            self.ed._hex("#%06x" % (i * 777 + 1))
        self.assertEqual(len(self.ed.sprite.paleta), js.PALETA_MAX)
        self.assertIn("cheia", self.ed.msg)

    def test_historico_tem_limite(self):
        for _ in range(js.HISTORICO_MAX + 50):
            self.ed.tratar(("tecla", " "))
        self.assertEqual(len(self.ed.historia), js.HISTORICO_MAX)

    def test_enche_64x64_rapido(self):
        ed = js.Editor(js.Sprite(64, 64), tela=(200, 100))
        ed.sel = 9
        ed.tratar(("tecla", "f"))
        ed.tratar(("tecla", " "))
        self.assertTrue(all(c for l in ed.sprite.pixels for c in l))


class TestSalvarComSeguranca(unittest.TestCase):
    def test_salvar_nao_deixa_temporario(self):
        with tempfile.TemporaryDirectory() as d:
            js.gravar_atomico(Path(d, "a.json"), "{}")
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["a.json"])

    def test_falha_na_troca_mantem_o_original_e_limpa_o_temporario(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            alvo = Path(d, "a.json")
            alvo.write_text("ORIGINAL")
            with mock.patch.object(js.os, "replace", side_effect=OSError("disco cheio")):
                with self.assertRaises(OSError):
                    js.gravar_atomico(alvo, "NOVO")
            self.assertEqual(alvo.read_text(), "ORIGINAL")
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["a.json"])

    def test_falha_ao_salvar_vira_mensagem_e_mantem_alteracoes(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            ed = js.Editor(js.Sprite(2, 2), Path(d, "x.json"), tela=(100, 40))
            ed.tratar(("tecla", " "))
            with mock.patch.object(js.os, "replace", side_effect=OSError(28, "No space left")):
                ed.tratar(("tecla", "s"))
            self.assertIn("erro ao salvar", ed.msg)
            self.assertTrue(ed.sujo)

    def test_salvar_segue_link_simbolico(self):
        with tempfile.TemporaryDirectory() as d:
            real, link = Path(d, "real.json"), Path(d, "link.json")
            real.write_text("x")
            link.symlink_to(real)
            js.gravar_atomico(link, "novo")
            self.assertTrue(link.is_symlink())
            self.assertEqual(real.read_text(), "novo")

    def test_pergunta_antes_de_sobrescrever_outro_arquivo(self):
        with tempfile.TemporaryDirectory() as d:
            outro = Path(d, "outro.json")
            outro.write_text("PRECIOSO")
            ed = js.Editor(js.Sprite(2, 2), Path(d, "meu.json"), tela=(100, 40))
            ed._exportar(str(outro))
            self.assertIsNotNone(ed.prompt)
            self.assertIn("sobrescrever", ed.prompt["rotulo"])
            self.assertEqual(outro.read_text(), "PRECIOSO")
            ed.tratar(("tecla", "enter"))                     # padrão é "n"
            self.assertEqual(outro.read_text(), "PRECIOSO")
            self.assertIn("não sobrescrevi", ed.msg)

    def test_confirmar_com_s_sobrescreve(self):
        with tempfile.TemporaryDirectory() as d:
            outro = Path(d, "outro.json")
            outro.write_text("VELHO")
            ed = js.Editor(js.Sprite(2, 2), Path(d, "meu.json"), tela=(100, 40))
            ed._exportar(str(outro))
            for t in ("backspace", "s", "enter"):
                ed.tratar(("tecla", t))
            self.assertIn('"largura": 2', outro.read_text())

    def test_arquivo_de_trabalho_nao_pergunta(self):
        with tempfile.TemporaryDirectory() as d:
            meu = Path(d, "meu.json")
            meu.write_text("antigo")
            ed = js.Editor(js.Sprite(2, 2), meu, tela=(100, 40))
            ed.tratar(("tecla", "s"))
            self.assertIsNone(ed.prompt)
            self.assertIn("largura", meu.read_text())

    def test_nome_vazio_pasta_e_til(self):
        with tempfile.TemporaryDirectory() as d:
            ed = js.Editor(js.Sprite(2, 2), None, tela=(100, 40))
            ed._exportar("   ")
            self.assertIn("vazio", ed.msg)
            ed._exportar(d)
            self.assertIn("pasta", ed.msg)

    def test_emergencia_grava_do_lado_do_arquivo_e_carrega_de_volta(self):
        with tempfile.TemporaryDirectory() as d:
            ed = js.Editor(js.Sprite(3, 3), Path(d, "x.json"), tela=(100, 40))
            self.assertIsNone(ed.salvar_emergencia())          # limpo: nada a salvar
            ed.sel = ed.entradas().index(VERMELHO)
            ed.tratar(("tecla", " "))
            rec = ed.salvar_emergencia()
            self.assertEqual(rec, Path(d, "x.recuperado.json"))
            self.assertEqual(js.carregar(rec).pixels, ed.sprite.pixels)

    def test_emergencia_sem_arquivo_usa_a_home(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(js.Path, "home", return_value=Path(d)):
                ed = js.Editor(js.Sprite(2, 2), None, tela=(100, 40))
                ed.tratar(("tecla", " "))
                self.assertEqual(ed.salvar_emergencia(), Path(d, "jsprites-recuperado.json"))


class TestCarregarRobusto(unittest.TestCase):
    def abrir(self, nome, texto):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name, nome)
        p.write_text(texto)
        return p

    def test_json_quebrado_vira_valueerror(self):
        for ruim in ("", "{", "[1,2]", "null", '{"pixels": 5}', '{"pixels": [[1]]}',
                     '{"pixels": [[123456]]}', '{"pixels": [[true]]}',
                     '{"pixels": [[[]]]}', '{"pixels": [[null]], "paleta": "abc"}',
                     '{"pixels": [[null]], "paleta": [7]}'):
            with self.assertRaises(ValueError, msg=ruim):
                js.carregar(self.abrir("a.json", ruim))

    def test_aninhamento_gigante(self):
        with self.assertRaises(ValueError):
            js.carregar(self.abrir("a.json", "[" * 100000 + "]" * 100000))

    def test_py_com_erro_de_sintaxe(self):
        with self.assertRaises(ValueError):
            js.carregar(self.abrir("a.py", "PIXELS = [[None"))

    def test_py_sem_pixels(self):
        with self.assertRaises(ValueError):
            js.carregar(self.abrir("a.py", "X = 1\n"))

    def test_grande_demais_para_sprite(self):
        linha = "[" + ",".join(["null"] * 65) + "]"
        with self.assertRaises(ValueError):
            js.carregar(self.abrir("a.json", '{"pixels": [%s]}' % linha))

    def test_arquivo_enorme_recusado(self):
        p = self.abrir("a.json", "x")
        from unittest import mock
        with mock.patch.object(js, "TAM_ARQUIVO_MAX", 0):
            with self.assertRaises(ValueError):
                js.carregar(p)

    def test_binario(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name, "a.json")
        p.write_bytes(b"\xff\xfe\x00\x01" * 50)
        with self.assertRaises(ValueError):                    # UnicodeDecodeError é ValueError
            js.carregar(p)

    def test_inexistente_e_pasta_viram_oserror(self):
        with self.assertRaises(OSError):
            js.carregar(Path("/nao/existe.json"))
        with self.assertRaises(OSError):
            js.carregar(Path(tempfile.gettempdir()))

    def test_paleta_repetida_e_normalizada(self):
        s = js.carregar(self.abrir("a.json", '{"pixels": [["#F00"]], "paleta": ["#F00", "#ff0000", "00f"]}'))
        self.assertEqual(s.paleta, ["#ff0000", "#0000ff"])

    def test_paleta_vazia_cai_na_padrao(self):
        s = js.carregar(self.abrir("a.json", '{"pixels": [[null]], "paleta": []}'))
        self.assertEqual(s.paleta, js.PALETAS["pico8"])


class TestTelaPequena(unittest.TestCase):
    def test_avisa_em_vez_de_quebrar_o_layout(self):
        ed = js.Editor(js.Sprite(32, 32), tela=(40, 12))
        quadro = ed.desenhar()
        self.assertIn("pequeno demais", quadro)
        self.assertNotIn("desenho", quadro)
        self.assertNotIn("prévia", quadro)

    def test_nunca_escreve_fora_da_tela(self):
        import re as _re
        for tam in ((70, 23), (70, 24), (100, 25), (80, 30)):
            ed = js.Editor(js.Sprite(16, 16), tela=tam)
            for m in _re.finditer(r"\x1b\[(\d+);1H", ed.desenhar()):
                self.assertLessEqual(int(m[1]), tam[1], tam)

    def test_16x16_cabe_num_terminal_24x80(self):
        ed = js.Editor(js.Sprite(16, 16), tela=(80, 24))
        self.assertNotIn("pequeno demais", ed.desenhar())

    def test_so_troca_de_cor_quando_muda(self):
        ed = js.Editor(js.Sprite(16, 16), tela=(80, 24))
        # xadrez alterna 2 cores e o resto agrupa: escapes na casa das centenas,
        # não um por célula da tela inteira
        self.assertLess(ed.desenhar().count("\x1b[48;2"), 16 * 16 + 200)


class TestLayoutInterface(unittest.TestCase):
    def test_espaco_necessario(self):
        ed = js.Editor(js.Sprite(16, 16), tela=(80, 24))
        self.assertEqual(ed.espaco_necessario(), (70, 24))   # paleta manda na largura
        ed8 = js.Editor(js.Sprite(8, 8), tela=(80, 24))
        self.assertEqual(ed8.espaco_necessario(), (70, 16))

    def test_layout_centralizado_com_paineis_em_80(self):
        lay = js.Editor(js.Sprite(16, 16), tela=(80, 24))._layout()
        self.assertEqual((lay["bx"], lay["bloco"]), (2, 78))
        self.assertEqual((lay["grid_x"], lay["grid_y"]), (25, 3))
        self.assertEqual((lay["pal_x"], lay["pal_y"]), (7, 20))
        self.assertTrue(lay["paineis"])

    def test_sem_paineis_em_tela_estreita(self):
        ed = js.Editor(js.Sprite(16, 16), tela=(72, 24))
        self.assertFalse(ed._layout()["paineis"])
        quadro = ed.desenhar()
        self.assertIn("desenho", quadro)
        self.assertNotIn("prévia", quadro)
        self.assertNotIn("ferramentas", quadro)

    def test_com_paineis_mostra_previa_e_ferramentas(self):
        ed = js.Editor(js.Sprite(16, 16), tela=(80, 24))
        ed.sprite.pintar(3, 3, VERMELHO)
        quadro = ed.desenhar()
        for trecho in ("prévia", "ferramentas", "COR ATUAL", "▀", "T troca tema"):
            self.assertIn(trecho, quadro)
        self.assertIn(ed.tema, quadro)                       # tema no cabeçalho

    def test_clique_na_moldura_e_no_painel_nao_pinta(self):
        ed = js.Editor(js.Sprite(16, 16), tela=(80, 24))
        lay = ed._layout()
        ed.tratar(mouse("esq", lay["canvas_x"], lay["grid_y"]))       # moldura
        ed.tratar(mouse("esq", lay["bx"] + 3, lay["grid_y"] + 2))    # prévia
        ed.tratar(mouse("esq", lay["bx"] + lay["bloco"] - 3, 5))     # ferramentas
        self.assertFalse(ed.sujo)

    def test_clique_na_segunda_linha_da_paleta(self):
        ed = js.Editor(js.Sprite(4, 4), tela=(100, 40))
        for i in range(5):
            ed._hex("#%06x" % (i * 1000 + 7))
        alvo = ed.entradas()[js.PAL_POR_LINHA + 2]
        ed.tratar(mouse("esq", *paleta_xy(ed, js.PAL_POR_LINHA + 2)))
        self.assertEqual(ed.cor_atual(), alvo)

    def test_quadro_cobre_a_tela_sem_estourar(self):
        for tela in ((80, 24), (72, 24), (100, 40)):
            ed = js.Editor(js.Sprite(16, 16), tela=tela)
            linhas = linhas_visiveis(ed.desenhar())
            self.assertEqual(sorted(linhas), list(range(1, tela[1] + 1)), tela)
            for n, texto in linhas.items():
                self.assertEqual(len(texto), tela[0], (tela, n))

    def test_ajuda_cabe_na_largura(self):
        for tela in ((80, 24), (72, 24)):
            ed = js.Editor(js.Sprite(16, 16), tela=tela)
            linhas = linhas_visiveis(ed.desenhar())
            ajuda = linhas[23] + linhas[24]
            self.assertIn("q sai", ajuda)
            self.assertIn("espaço", ajuda) if tela[0] >= 80 else None

    def test_quadro_incremental_so_redesenha_o_que_muda(self):
        ed = js.Editor(js.Sprite(16, 16), tela=(80, 24))
        cheio = ed.desenhar()
        self.assertIn("JSprites", cheio)
        quieto = ed.desenhar()
        self.assertLess(len(quieto), 100)                    # nada mudou
        ed.tratar(("tecla", "dir"))
        mexido = ed.desenhar()
        self.assertIn("[]", mexido)                          # cursor novo
        self.assertLess(len(mexido), len(cheio) // 2)
        ed.tela = (100, 40)                                  # resize: quadro cheio
        self.assertIn("JSprites", ed.desenhar())

    def test_status_e_prompt(self):
        ed = js.Editor(js.Sprite(16, 16), tela=(80, 24))
        ed.sel = ed.entradas().index(VERMELHO)
        self.assertIn(VERMELHO, ed.desenhar())               # cor atual na barra
        ed.tratar(("tecla", "h"))
        quadro = ed.desenhar()
        self.assertIn("cor hex", quadro)
        self.assertIn("enter ok", quadro)


def _tema_falso(bg_deep, focus):
    return dict(bg_deep=bg_deep, bg="#111111", bg_alt="#222222", bg_hover="#333333",
                border_idle="#444444", fg_bright="#eeeeee", secondary="#aaaaaa",
                dim="#777777", focus=focus, red="#ff0000", yellow="#ffff00",
                green="#00ff00", cyan="#00ffff", on_accent="#000000",
                on_bright="#000000", label="Falso", light=False)


class TestTemaJDev(unittest.TestCase):
    def setUp(self):
        self._tema_antes = (dict(js.TEMA), js.TEMA_NOME)
        self.addCleanup(self._restaurar)

    def _restaurar(self):
        js.TEMA, js.TEMA_NOME = self._tema_antes

    def _jtheme_falso(self):
        return types.SimpleNamespace(
            THEMES={"um": _tema_falso("#101010", "#aa0000"),
                    "dois": _tema_falso("#f0e0d0", "#00aa00")},
            ALIASES={"primeiro": "um"},
            T=_tema_falso("#101010", "#aa0000"), NOME="um")

    def test_mapear_papeis_do_jtheme(self):
        m = js._mapear_tema(_tema_falso("#101010", "#aa0000"))
        self.assertEqual(m["fundo"], "#101010")              # bg_deep
        self.assertEqual(m["acento"], "#aa0000")             # focus
        self.assertEqual(m["painel"], "#111111")             # bg
        self.assertEqual(m["xadrez2"], "#333333")            # bg_hover
        self.assertEqual(set(m), set(js._TEMA_EMBUTIDO))     # mesmos papéis

    def test_aplicar_e_ciclar_com_t(self):
        with mock.patch.object(js, "_importar_jtheme", return_value=self._jtheme_falso()):
            self.assertEqual(js.aplicar_tema("primeiro"), "um")   # apelido resolve
            self.assertEqual(js.TEMA["fundo"], "#101010")
            ed = js.Editor(js.Sprite(4, 4), tela=(80, 24))
            self.assertEqual(ed.tema, "um")
            ed.tratar(("tecla", "T"))
            self.assertEqual(ed.tema, "dois")
            self.assertEqual(js.TEMA["fundo"], "#f0e0d0")
            self.assertIn("dois", ed.msg)
            ed.tratar(("tecla", "T"))                             # dá a volta
            self.assertEqual(ed.tema, "um")

    def test_tema_desconhecido_levanta(self):
        with mock.patch.object(js, "_importar_jtheme", return_value=self._jtheme_falso()):
            with self.assertRaises(ValueError):
                js.aplicar_tema("banana")

    def test_sem_jtheme_usa_embutido_e_t_avisa(self):
        with mock.patch.object(js, "_importar_jtheme", return_value=None):
            self.assertEqual(js.aplicar_tema(), js.TEMA_NOME)     # sem forçar: não quebra
            with self.assertRaises(ValueError):
                js.aplicar_tema("gruvbox")                        # forçando: erro claro
            ed = js.Editor(js.Sprite(4, 4), tela=(80, 24))
            ed.tratar(("tecla", "T"))
            self.assertIn("não encontrado", ed.msg)

    def test_cli_tema_invalido_da_erro_limpo(self):
        self.assertEqual(js.main(["--tema", "banana"]), 2)


def _tem_pty():
    try:
        import pty  # noqa: F401
        import termios  # noqa: F401
        return True
    except ImportError:
        return False


class TestAchadosDoMuse(unittest.TestCase):
    """Regressões dos problemas achados no teste de quebra (entrega A)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.ed = js.Editor(js.Sprite(8, 8), tela=(100, 40))

    def digita(self, texto):
        for ch in texto:
            self.ed.tratar(("tecla", ch))

    # -- perde dados --
    def test_gravar_atomico_nao_segue_symlink_plantado(self):
        import os
        vitima = self.tmp / "vitima.txt"
        vitima.write_text("IMPORTANTE")
        (self.tmp / f".alvo.json.{os.getpid()}.tmp").symlink_to(vitima)
        js.gravar_atomico(self.tmp / "alvo.json", "NOVO")
        self.assertEqual(vitima.read_text(), "IMPORTANTE")
        self.assertFalse((self.tmp / "alvo.json").is_symlink())
        self.assertEqual((self.tmp / "alvo.json").read_text(), "NOVO")

    def test_gravar_atomico_mantem_permissao(self):
        alvo = self.tmp / "a.json"
        alvo.write_text("x")
        alvo.chmod(0o600)
        js.gravar_atomico(alvo, "y")
        self.assertEqual(alvo.stat().st_mode & 0o777, 0o600)

    def test_gravar_atomico_nao_deixa_temporario(self):
        js.gravar_atomico(self.tmp / "a.json", "y")
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["a.json"])

    def test_decodificador_processa_lote_grande(self):
        d = js.Decodificador()
        self.assertEqual(len(d.feed(b"a" * 5000)), 5000)
        self.assertEqual(len(d.feed(b"\x1b[<32;10;5M" * 400)), 400)

    def test_decodificador_ainda_descarta_lixo_sem_fim(self):
        d = js.Decodificador()
        d.feed(b"\x1b[" + b"1;" * 5000)
        self.assertFalse(d.pendente)

    def test_tamanho_na_linha_de_comando_deixa_sujo(self):
        arq = self.tmp / "x.json"
        arq.write_text(js.Sprite(4, 4).exportar_json())
        capturado = {}
        with mock.patch.object(js, "rodar", lambda ed: capturado.update(ed=ed)), \
             mock.patch.object(js.sys, "argv", ["JSprites.py", str(arq), "-s", "2x2"]), \
             mock.patch.object(js.sys.stdin, "isatty", return_value=True), \
             mock.patch.object(js.sys.stdout, "isatty", return_value=True), \
             mock.patch.dict(js.os.environ, {"TERM": "xterm"}):
            js.main()
        self.assertTrue(capturado["ed"].sujo)

    def test_emergencia_nao_sobrescreve_recuperacao_antiga(self):
        antiga = self.tmp / "x.recuperado.json"
        antiga.write_text("RECUPERACAO ANTIGA")
        ed = js.Editor(js.Sprite(4, 4), self.tmp / "x.json")
        ed.sujo = True
        novo = ed.salvar_emergencia()
        self.assertEqual(antiga.read_text(), "RECUPERACAO ANTIGA")
        self.assertNotEqual(novo, antiga)
        self.assertTrue(novo.exists())

    def test_colagem_respeita_limite_enquanto_chega(self):
        d = js.Decodificador()
        d.feed(b"\x1b[200~")
        for _ in range(20):
            d.feed(b"x" * 65536)
        self.assertLessEqual(sum(len(p) for p in d._colado), js.COLA_MAX)
        self.assertEqual(d.feed(b"\x1b[201~"), [("colar", "x" * js.COLA_MAX)])

    # -- erro feio --
    def test_prompt_hex_substitui_o_texto_inicial(self):
        self.ed.tratar(("tecla", "h"))
        self.digita("#ff004d")
        self.assertEqual(self.ed.prompt["texto"], "#ff004d")
        self.ed.tratar(("tecla", "enter"))
        self.assertIn("#ff004d", self.ed.sprite.paleta)

    def test_prompt_tamanho_substitui(self):
        self.ed.tratar(("tecla", "r"))
        self.digita("4x5")
        self.ed.tratar(("tecla", "enter"))
        self.assertEqual((self.ed.sprite.largura, self.ed.sprite.altura), (4, 5))

    def test_prompt_backspace_ainda_edita_o_texto_inicial(self):
        self.ed.tratar(("tecla", "r"))
        self.ed.tratar(("tecla", "backspace"))
        self.digita("9")
        self.assertEqual(self.ed.prompt["texto"], "8x9")

    def test_sobrescrever_aceita_s(self):
        arq = self.tmp / "ja.json"
        arq.write_text("velho")
        self.ed.salvar(arq)
        self.digita("s")
        self.ed.tratar(("tecla", "enter"))
        self.assertIn('"pixels"', arq.read_text())

    def test_salvar_como_usa_so_o_nome_digitado(self):
        self.ed.tratar(("tecla", "s"))
        self.assertEqual(self.ed.prompt["texto"], "sprite.json")
        self.digita(str(self.tmp / "heroi.json"))
        self.ed.tratar(("tecla", "enter"))
        self.assertTrue((self.tmp / "heroi.json").exists())

    def test_atalhos_em_maiuscula(self):
        self.ed.tratar(("tecla", "Q"))
        self.assertTrue(self.ed.sair)
        ed = js.Editor(js.Sprite(4, 4), tela=(100, 40))
        ed.tratar(("tecla", "H"))
        self.assertIsNotNone(ed.prompt)

    def test_trocar_paleta_mantem_a_cor_escolhida(self):
        self.ed.tratar(("tecla", "h"))
        self.digita("#123456")
        self.ed.tratar(("tecla", "enter"))
        for _ in range(2):
            self.ed.tratar(("tecla", "p"))
            self.assertEqual(self.ed.cor_atual(), "#123456")

    def test_extensao_maiuscula_carrega_e_exporta(self):
        s = js.Sprite(2, 2)
        s.pintar(0, 0, "#ff004d")
        arq = self.tmp / "a.PY"
        js.gravar_atomico(arq, s.exportar_python())
        self.assertEqual(js.carregar(arq).pixels[0][0], "#ff004d")
        ed = js.Editor(s, tela=(100, 40))
        ed._escrever(self.tmp / "saida.PY", trabalho=False)
        self.assertTrue((self.tmp / "saida.PY").exists())
        self.assertFalse((self.tmp / "saida.PY.json").exists())

    def test_paleta_gigante_no_arquivo_e_limitada(self):
        arq = self.tmp / "h.json"
        arq.write_text(json.dumps({"paleta": ["#%06x" % n for n in range(5000)],
                                   "pixels": [[None]]}))
        self.assertEqual(len(js.carregar(arq).paleta), js.PALETA_MAX)

    # -- só estético --
    def test_arrastar_rapido_faz_linha_continua(self):
        ed = js.Editor(js.Sprite(8, 2), tela=(100, 40))
        ed.sel = ed.entradas().index(VERMELHO)
        x0, y0 = celula_de(ed, 0, 0)
        x5, y5 = celula_de(ed, 5, 0)
        ed.tratar(("mouse", "esq", x0, y0, "press"))
        ed.tratar(("mouse", "esq", x5, y5, "drag"))
        ed.tratar(("mouse", "esq", x5, y5, "release"))
        self.assertEqual(ed.sprite.pixels[0][:7], [VERMELHO] * 6 + [None])

    def test_nome_com_quebra_de_linha_nao_estraga_o_quadro(self):
        ed = js.Editor(js.Sprite(4, 4), Path("/tmp/a\nb.json"), tela=(100, 40))
        self.assertNotIn("a\nb", ed.desenhar())


@unittest.skipUnless(_tem_pty(), "sem pty")
@unittest.skipIf(__import__("os").environ.get("JDEV_TESTES_RAPIDOS") == "1",
                 "JDEV_TESTES_RAPIDOS=1: pula os testes em terminal de verdade (~12 s)")
class TestTerminalDeVerdade(unittest.TestCase):
    """Roda o JSprites de verdade num pseudo-terminal."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.arq = self.dir / "t.json"

    def abrir(self, *args, arq=True):
        import fcntl
        import os
        import pty
        import struct
        import subprocess
        import termios
        cmd = ["python3", "-I", str(_CAMINHO)] + ([str(self.arq)] if arq else []) + list(args)
        env = {"HOME": str(self.dir), "TERM": "xterm-256color", "LANG": "C.UTF-8",
               "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        # openpty + Popen em vez de pty.fork(): a suíte tem threads de outros testes,
        # e fork() de processo com threads pode travar o filho (e avisa no Python 3.12+)
        mestre, escravo = pty.openpty()
        fcntl.ioctl(escravo, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 100, 0, 0))
        self.proc = subprocess.Popen(cmd, stdin=escravo, stdout=escravo, stderr=escravo,
                                     env=env, start_new_session=True, close_fds=True)
        os.close(escravo)
        self.fd, self.pid = mestre, self.proc.pid
        self.addCleanup(self._matar)
        self.saida = self.ler(0.8)

    def _matar(self):
        import os
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        try:
            os.close(self.fd)
        except OSError:
            pass

    def ler(self, tempo=0.4):
        import os
        import select
        import time
        buf, fim = b"", time.time() + tempo
        while time.time() < fim:
            if select.select([self.fd], [], [], 0.05)[0]:
                try:
                    pedaco = os.read(self.fd, 65536)
                except OSError:
                    break
                if not pedaco:
                    break
                buf += pedaco
        return buf

    def enviar(self, dados, espera=0.3):
        import os
        os.write(self.fd, dados)
        return self.ler(espera)

    def esperar_fim(self, tempo=3.0):
        import time
        prazo = time.monotonic() + tempo
        while time.monotonic() < prazo:
            self.ler(0.1)                              # drena a saída enquanto espera
            codigo = self.proc.poll()
            if codigo is not None:
                return codigo
            time.sleep(0.02)                           # ler() pode voltar na hora (fd fechado)
        self.fail("o JSprites não terminou")

    def celula(self, x, y, tam=8):
        ed = js.Editor(js.Sprite(tam, tam), tela=(100, 40))
        return celula_de(ed, x, y)

    def test_fluxo_completo_desenha_salva_e_sai(self):
        self.abrir("-s", "8x8")
        self.assertIn(b"\x1b[?1049h", self.saida)
        self.assertIn(b"JSprites", self.saida)
        mx, my = self.celula(2, 1)
        self.enviar(f"\x1b[<0;{mx};{my}M\x1b[<0;{mx};{my}m".encode())
        self.enviar(b"s")
        final = self.enviar(b"q")
        self.assertEqual(self.esperar_fim(), 0)
        self.assertIn(b"\x1b[?1049l", final)                   # saiu da tela alternativa
        d = json.loads(self.arq.read_text())
        self.assertEqual(d["pixels"][1][2], "#fff1e8")

    def test_mouse_cortado_ao_meio_nao_vira_teclas(self):
        self.abrir("-s", "8x8")
        mx, my = self.celula(3, 3)
        seq = f"\x1b[<0;{mx};{my}M\x1b[<0;{mx};{my}m".encode()
        for i in range(0, len(seq), 3):                        # pedacinhos de 3 bytes
            self.enviar(seq[i:i + 3], 0.08)
        self.enviar(b"s")
        self.enviar(b"q")
        self.assertEqual(self.esperar_fim(), 0)
        d = json.loads(self.arq.read_text())
        pintados = [(x, y) for y, l in enumerate(d["pixels"]) for x, c in enumerate(l) if c]
        self.assertEqual(pintados, [(3, 3)])
        self.assertEqual(d["paleta"], js.PALETAS["pico8"])     # '[' e outras teclas não vazaram

    def test_teclas_estranhas_nao_mexem_em_nada(self):
        self.abrir("-s", "4x4")
        self.enviar(b"\x1b[H\x1b[F\x1b[3~\x1b[5~\x1b[6~\x1b[15~\x1b[2~")
        self.enviar(b"s")
        self.enviar(b"q")
        self.assertEqual(self.esperar_fim(), 0)
        d = json.loads(self.arq.read_text())
        self.assertTrue(all(c is None for l in d["pixels"] for c in l))

    def test_esc_solto_sai(self):
        self.abrir("-s", "4x4")
        self.enviar(b"\x1b", 0.3)
        self.assertEqual(self.esperar_fim(), 0)

    def test_sigterm_com_alteracao_guarda_recuperado_e_restaura_o_terminal(self):
        import os
        import signal
        self.abrir("-s", "4x4")
        self.enviar(b" ")                                      # pinta (sujo)
        os.kill(self.pid, signal.SIGTERM)
        final = self.ler(0.5)
        codigo = self.esperar_fim()
        self.assertEqual(codigo, 143)
        self.assertIn(b"\x1b[?1049l", final)
        self.assertIn(b"\x1b[?25h", final)                     # cursor de volta
        rec = self.dir / "t.recuperado.json"
        self.assertTrue(rec.exists())
        self.assertEqual(js.carregar(rec).pixels[0][0], "#fff1e8")
        self.assertFalse(self.arq.exists())                    # o original nem foi criado

    def test_terminal_fechado_guarda_recuperado(self):
        import os
        self.abrir("-s", "4x4")
        self.enviar(b" ")
        os.close(self.fd)                                      # janela fechou
        self.fd = os.open("/dev/null", os.O_RDONLY)
        self.esperar_fim()
        self.assertTrue((self.dir / "t.recuperado.json").exists())

    def test_sair_de_proposito_nao_deixa_recuperado(self):
        self.abrir("-s", "4x4")
        self.enviar(b" ")
        self.enviar(b"q")                                      # aviso
        self.enviar(b"q")                                      # sai de verdade
        self.assertEqual(self.esperar_fim(), 0)
        self.assertFalse((self.dir / "t.recuperado.json").exists())

    def test_arquivo_invalido_da_erro_limpo(self):
        self.arq.write_text("isso não é json")
        self.abrir()
        saida = self.saida + self.ler(0.3)
        self.assertEqual(self.esperar_fim(), 1)
        self.assertIn("não consegui abrir".encode(), saida)
        self.assertNotIn(b"Traceback", saida)
        self.assertEqual(self.arq.read_text(), "isso não é json")   # não mexeu no arquivo

    def test_abre_o_que_ele_mesmo_salvou(self):
        self.assertIsNotNone(js.Sprite(5, 3).pixels)  # sanidade
        s = js.Sprite(5, 3)
        s.pintar(4, 2, "#00e436")
        self.arq.write_text(s.exportar_json())
        self.abrir()
        self.assertIn(b"5x3", self.saida)
        self.enviar(b"q")
        self.assertEqual(self.esperar_fim(), 0)

    def test_redimensionar_a_janela_nao_quebra(self):
        import fcntl
        import os
        import signal
        import struct
        import termios
        self.abrir("-s", "16x16")
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 10, 30, 0, 0))
        os.kill(self.pid, signal.SIGWINCH)
        pequeno = self.ler(0.6)
        self.assertIn("pequeno demais".encode(), pequeno)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 100, 0, 0))
        os.kill(self.pid, signal.SIGWINCH)
        grande = self.ler(0.6)
        self.assertIn(b"16x16", grande)
        self.enviar(b"q")
        self.assertEqual(self.esperar_fim(), 0)


if __name__ == "__main__":
    unittest.main()
