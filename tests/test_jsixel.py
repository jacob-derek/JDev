"""Sixel: decodificador, codificador com cache, parser do JTerm e detecção de suporte (sem janela)."""
import io
import os
import unittest
from unittest import mock

from tests import _paths  # noqa: F401

from jcore import jsixel

try:
    from PIL import Image
except ImportError:
    Image = None
try:
    import jcore.JTerm as JTerm
except Exception:  # sem pyte/Pillow no ambiente de teste
    JTerm = None

VERMELHO, VERDE, NADA = (255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 0, 0)
# 3 colunas vermelhas (RLE), "$" volta e pinta a 4a de verde, "-" desce e pinta 1 pixel
MIOLO = '0;1;0q#1;2;100;0;0#2;2;0;100;0#1!3~$#2???~-#2@'


def dcs(miolo):
    return f"\x1bP{miolo}\x1b\\"


def png(img):
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def desembrulhar(seq):
    return seq[2:-2]


@unittest.skipUnless(Image is not None, "sem Pillow")
class TestCodec(unittest.TestCase):
    def test_paleta_rle_cifrao_e_hifen(self):
        img = jsixel.decodificar(MIOLO)
        self.assertEqual(img.size, (4, 7))
        self.assertEqual([img.getpixel((x, 0)) for x in range(4)], [VERMELHO] * 3 + [VERDE])
        self.assertEqual(img.getpixel((0, 6)), VERDE)
        self.assertEqual(img.getpixel((1, 6)), NADA)

    def test_fundo_opaco_pelos_raster_attributes(self):
        img = jsixel.decodificar('q"1;1;3;8#1;2;100;0;0@', (10, 20, 30))
        self.assertEqual(img.size, (3, 8))
        self.assertEqual(img.getpixel((2, 7)), (10, 20, 30, 255))

    def test_limites(self):
        self.assertIsNone(jsixel.decodificar("$qm"))                       # DCS que não é Sixel
        self.assertIsNone(jsixel.decodificar('q"1;1;999999;999999~'))
        self.assertIsNone(jsixel.decodificar("q" + "!4096~$" * 2000))      # trabalho sem fim
        self.assertEqual(jsixel.decodificar("q!999999999~").size, (jsixel.MAX_LADO, 6))

    def test_ida_e_volta_e_cache(self):
        orig = Image.new("RGB", (12, 12), (255, 0, 0))
        orig.paste((0, 0, 255), (6, 0, 12, 12))
        dados, antes = png(orig), jsixel.stats["codificacoes"]
        seq = jsixel.codificar(dados, 12, 12)
        self.assertEqual(jsixel.codificar(dados, 12, 12), seq)
        self.assertEqual(jsixel.stats["codificacoes"], antes + 1)
        volta = jsixel.decodificar(desembrulhar(seq))
        self.assertEqual(volta.size, (12, 12))
        self.assertEqual(volta.convert("RGB").tobytes(), orig.tobytes())
        jsixel.codificar(dados, 6, 6)                                      # outro tamanho: recodifica
        self.assertEqual(jsixel.stats["codificacoes"], antes + 2)

    def test_proporcao_no_quadro_exato(self):
        dados = png(Image.new("RGB", (40, 20), (0, 255, 0)))
        for modo, caixa in (("conter", (0, 0, 20, 10)), ("quadrado", (0, 5, 20, 25))):
            alt = 30
            img = jsixel.decodificar(desembrulhar(jsixel.codificar(dados, 20, alt, modo)))
            self.assertEqual(img.size, (20, alt))
            self.assertEqual(img.getchannel("A").getbbox(), caixa)

    def test_suporte(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(jsixel.suportado())
            os.environ["JTERM_SIXEL"] = "1"
            self.assertTrue(jsixel.suportado())
            os.environ["JSIXEL"] = "0"
            self.assertFalse(jsixel.suportado())

    def test_dados_invalidos(self):
        self.assertIsNone(jsixel.codificar(b"nada", 10, 10))


class Tinta:
    ladrilhos: dict = {}


@unittest.skipUnless(JTerm is not None and Image is not None, "JTerm não importável")
class TestJTerm(unittest.TestCase):
    def pane(self, cols=10, linhas=5):
        t = JTerm.PtyPane.__new__(JTerm.PtyPane)
        t.cols, t.rows, t.cw, t.lh = cols, linhas, 4, 6
        t.grade = type("G", (), {"p": Tinta()})()
        t.grade.p.ladrilhos = {}
        t._imagens, t._proximo_ladrilho = JTerm.OrderedDict(), JTerm.LADRILHO_INI
        t.screen = JTerm.TermScreen(cols, linhas, lambda d: None, lambda ln: t.history.append(ln),
                                    lambda: None, lambda s: None)
        t.stream = JTerm.pyte.Stream(t.screen)
        t.history, t.pending, t._dcs, t._dcs_tam, t.alt_saved = [], "", None, 0, None
        return t

    def texto(self, t, y):
        return JTerm.LADRILHO_RE.sub("#", t.screen.display[y]).rstrip()

    def test_texto_antes_e_depois_no_mesmo_bloco(self):
        t = self.pane()
        t.feed("ab" + dcs(MIOLO) + "cd")
        self.assertEqual([self.texto(t, y) for y in range(3)], ["ab#", "  #", "  cd"])

    def test_cortado_em_qualquer_ponto(self):
        tudo = "ab" + dcs(MIOLO) + "cd"
        for i in range(1, len(tudo)):
            t = self.pane()
            t.feed(tudo[:i])
            t.feed(tudo[i:])
            self.assertEqual([self.texto(t, y) for y in range(3)], ["ab#", "  #", "  cd"], i)

    def test_texto_apaga_e_limpeza_nao_deixa_fantasma(self):
        t = self.pane()
        t.feed(dcs(MIOLO))
        t.feed("\x1b[1;1Hx")
        self.assertEqual(self.texto(t, 0), "x")
        t.feed("\x1b[2J")
        self.assertEqual([self.texto(t, y) for y in range(5)], [""] * 5)

    def test_rola_e_vai_para_o_historico(self):
        t = self.pane(linhas=2)
        t.feed("\r\n" + dcs(MIOLO))
        self.assertEqual(len(t.history), 2)
        self.assertEqual(self.texto(t, 0), "#")

    def test_sequencia_cancelada_ou_alheia_nao_engole_texto(self):
        t = self.pane()
        t.feed("\x1bPq#1~\x1b[1mok\x1bP$qm\x1b\\!")
        self.assertEqual(self.texto(t, 0), "ok!")

    def test_mesma_imagem_usa_os_mesmos_codigos(self):
        t = self.pane()
        t.feed(dcs(MIOLO))
        antes = t.screen.display[0]
        t.feed("\x1b[H" + dcs(MIOLO))
        self.assertEqual(t.screen.display[0], antes)
        self.assertEqual(len(t._imagens), 1)


if __name__ == "__main__":
    unittest.main()
