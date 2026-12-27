"""JWM: a mensagem de queda do JDesk nunca passa do limite (nada de "4/3")."""
import types
import unittest
from unittest import mock

try:
    import jcore.JWM as JWM
except (ImportError, SystemExit):   # sem python-xlib
    JWM = None


@unittest.skipIf(JWM is None, "sem python-xlib")
class TestQuedasDoJDesk(unittest.TestCase):
    def test_tres_reinicios_e_desiste_na_quarta_queda(self):
        wm = types.SimpleNamespace(running=True, _desk_quedas=[], desktop_proc=None, desktop_id=None,
                                   _start_desktop=mock.Mock(), arrange=mock.Mock())
        with self.assertLogs(JWM.log, "WARNING") as logs:
            for _ in range(4):
                wm.desktop_proc = mock.Mock(returncode=1, poll=mock.Mock(return_value=1))
                JWM.JWM._check_desktop(wm)
        texto = "\n".join(logs.output)
        self.assertEqual(wm._start_desktop.call_count, 3)
        self.assertIn("reinício 3/3", texto)
        self.assertNotIn("4/3", texto)
        self.assertIn("caiu 4 vezes", texto)


if __name__ == "__main__":
    unittest.main()
