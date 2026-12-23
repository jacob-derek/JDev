"""Playlists e albuns do JPlayer: links, leitura do yt-dlp, biblioteca e tela (sem rede nem mpv)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _paths  # noqa: F401

import jalbuns
import JPlayer

DADOS = {"id": "OLAK5uy_abc", "title": "Album - Iowa", "entries": [
    {"id": "aaaaaaaaaaa", "title": "Um", "channel": "Banda - Topic", "duration": 60},
    None,
    {"id": "bbbbbbbbbbb", "title": "[Private video]"},
    {"id": "ccccccccccc", "title": "Dois", "uploader": "Banda - Topic"}]}


class TestAlbuns(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name, "XDG_CACHE_HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def test_links(self):
        lista = "https://www.youtube.com/playlist?list=OLAK5uy_abc"
        self.assertEqual(jalbuns.link_youtube("music.youtube.com/playlist?list=OLAK5uy_abc&si=x"), lista)
        self.assertEqual(jalbuns.link_youtube("https://youtu.be/aaaaaaaaaaa?list=OLAK5uy_abc"), lista)
        self.assertIn("watch", jalbuns.link_youtube("https://www.youtube.com/watch?v=a&list=RDaaaaaaaa"))
        for busca in ("slipknot iowa", "slipknot", "https://youtube.com.mau.example/x", "-x"):
            self.assertIsNone(jalbuns.link_youtube(busca), busca)

    def test_interpretar(self):
        a = jalbuns.interpretar(DADOS, "u")
        self.assertEqual((a["titulo"], a["artista"]), ("Iowa", "Banda"))
        self.assertEqual([f["titulo"] for f in a["faixas"]], ["Um", "Dois"])
        with self.assertRaises(RuntimeError):
            jalbuns.interpretar({"entries": []}, "u")

    def test_biblioteca(self):
        a = jalbuns.interpretar(DADOS, "u")
        lib = jalbuns.Biblioteca()
        self.assertTrue(lib.guardar(a))
        self.assertFalse(lib.guardar(a))
        self.assertEqual(jalbuns.Biblioteca().albuns, [a])
        lib.remover(a["id"])
        self.assertEqual(jalbuns.Biblioteca().albuns, [])

    def test_arquivo_estragado_nao_e_sobrescrito(self):
        arq = Path(self.tmp.name) / "x.json"
        arq.write_text("{quebrado")
        lib = jalbuns.Biblioteca(arq)
        with self.assertRaises(RuntimeError):
            lib.guardar(jalbuns.interpretar(DADOS, "u"))
        self.assertEqual(arq.read_text(), "{quebrado")

    def test_fluxo_no_app(self):
        saida = []
        with mock.patch.object(JPlayer, "MpvAudio"), mock.patch.object(JPlayer, "fetch_thumb", return_value=None), \
             mock.patch.object(jalbuns, "ler_link", return_value=jalbuns.interpretar(DADOS, "u")), \
             mock.patch.object(JPlayer.os, "write", lambda fd, b: saida.append(b.decode())), \
             mock.patch.object(JPlayer.shutil, "get_terminal_size", return_value=os.terminal_size((100, 30))):
            app = JPlayer.App(Path(self.tmp.name), True)
            app.do_search("youtube.com/playlist?list=OLAK5uy_abc")
            self.assertEqual((app.mode, app.index, len(app.queue)), ("playlist", 0, 2))
            app.on_key("g")
            app.on_key("a")
            app.render()
            app.tiles_thread.join(5)
            app.render()
            self.assertIn("Iowa", "".join(saida))
            app.on_key("\r")
            self.assertEqual((app.view, app.queue[0].title), ("player", "Um"))
            app.on_key("a")
            app.on_key("d")
            self.assertEqual(len(app.lib.albuns), 1)
            app.on_key("d")
            self.assertEqual(app.lib.albuns, [])
        gravado = json.loads((Path(self.tmp.name) / "jplayer" / "albuns.json").read_text())
        self.assertEqual(gravado["albuns"], [])


if __name__ == "__main__":
    unittest.main()
