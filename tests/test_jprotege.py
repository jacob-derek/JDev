import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jcore.jprotege as j


class T(unittest.TestCase):
    def test_raiz_e_primeiro_nivel(self):
        self.assertTrue(j.eh_protegido("/"))
        self.assertTrue(j.eh_protegido("/etc"))
        self.assertTrue(j.eh_protegido("/usr"))

    def test_home_e_acima(self):
        self.assertTrue(j.eh_protegido(Path.home()))
        self.assertTrue(j.eh_protegido(Path.home().parent))

    def test_pasta_mostrada_e_ancestrais(self):
        with tempfile.TemporaryDirectory() as d:
            casa = Path(d) / "casa"
            sub = casa / "a" / "b"
            sub.mkdir(parents=True)
            with mock.patch.object(Path, "home", return_value=casa):
                self.assertTrue(j.eh_protegido(sub, base=sub))
                self.assertTrue(j.eh_protegido(sub.parent, base=sub))
                self.assertFalse(j.eh_protegido(sub, base=casa))      # filha da pasta mostrada: pode
                self.assertTrue(j.eh_protegido(casa))

    def test_link_nao_protege_alvo(self):
        with tempfile.TemporaryDirectory() as d:
            alvo = Path(d) / "alvo"
            alvo.mkdir()
            link = Path(d) / "link"
            os.symlink(alvo, link)
            with mock.patch.object(Path, "home", return_value=Path("/nao/existe")):
                self.assertFalse(j.eh_protegido(link))

    def test_medir(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x").mkdir()
            (Path(d) / "x" / "a.txt").write_text("12345")
            (Path(d) / "b.txt").write_text("1234567890")
            total, itens, completo = j.medir([Path(d) / "x", Path(d) / "b.txt"])
            self.assertTrue(completo)
            self.assertEqual(itens, 2)          # a.txt (dentro de x) e b.txt
            self.assertGreaterEqual(total, 15)

    def test_medir_limite(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(50):
                (Path(d) / f"{i}").write_text("x")
            _t, _i, completo = j.medir([Path(d)], limite_s=-1)
            self.assertFalse(completo)


if __name__ == "__main__":
    unittest.main()
