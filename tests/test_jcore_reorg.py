"""Smoke tests for package imports and launch paths introduced by the jcore/ move."""
import json
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import _paths

RAIZ = _paths.RAIZ
MODULOS = """jtheme jwall jcatsprite jpopup jbye jipc jfcore jrcore jrandr jcrtc jprotege jlog
JToast jbirds jbrilho jcat jdoodles jhello jbash jtxau JTerm JShell JCode JFiles JRun
JDesk JBar JDock JWM""".split()
APP_DEPS = all(importlib.util.find_spec(n) is not None
               for n in ("tkinter", "Xlib", "pyte", "prompt_toolkit"))


@unittest.skipUnless(APP_DEPS, "dependências de UI/X11 não instaladas")
class TestImportsPacote(unittest.TestCase):
    def test_modulos_importam_com_cwd_fora_do_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            codigo = (
                "import importlib, json, pathlib; "
                f"nomes={MODULOS!r}; "
                "mods=[importlib.import_module('jcore.'+n) for n in nomes]; "
                "print(json.dumps([str(pathlib.Path(m.__file__).resolve()) for m in mods]))"
            )
            env = {**os.environ, "HOME": str(home), "PYTHONPATH": str(RAIZ), "PYTHONDONTWRITEBYTECODE": "1"}
            r = subprocess.run([sys.executable, "-c", codigo], cwd=tmp, env=env,
                               capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        arquivos = json.loads(r.stdout)
        self.assertEqual(len(arquivos), len(MODULOS))
        self.assertTrue(all(Path(p).parent == RAIZ / "jcore" for p in arquivos), arquivos)

    def test_descritores_de_aplicativos_resolvem_para_jcore(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            codigo = (
                "import json; from pathlib import Path; "
                "from jcore.JDesk import achar; "
                "from jcore.JTerm import BASE_DIR; "
                "from jcore.JShell import JCODE,JFILES; "
                "from jcore.JWM import APP_DIR; "
                "from jcore.JDock import AQUI; "
                "print(json.dumps([achar('JFiles.py'),BASE_DIR,str(JCODE),str(JFILES),"
                "str(APP_DIR),str(AQUI / 'JRun.py')]))"
            )
            env = {**os.environ, "HOME": str(home), "PYTHONPATH": str(RAIZ), "PYTHONDONTWRITEBYTECODE": "1"}
            r = subprocess.run([sys.executable, "-c", codigo], cwd=tmp, env=env,
                               capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        paths = [Path(p).resolve() for p in json.loads(r.stdout)]
        self.assertEqual(paths, [RAIZ / "jcore" / "JFiles.py", RAIZ / "jcore",
                                 RAIZ / "jcore" / "JCode.py", RAIZ / "jcore" / "JFiles.py",
                                 RAIZ, RAIZ / "jcore" / "JRun.py"])


class TestLaunchers(unittest.TestCase):
    def test_lancador_jcore_funciona_sem_pythonpath_de_outro_diretorio(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "HOME": tmp, "PYTHONDONTWRITEBYTECODE": "1"}
            env.pop("PYTHONPATH", None)
            r = subprocess.run([str(RAIZ / "jdev-python"), "JTerm", "--help"], cwd=tmp, env=env,
                               capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("JTerminal", r.stdout)

    def test_jdesk_importa_visualizador_pelo_pacote_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            codigo = "from jcore.JDesk import SlidesPane; assert SlidesPane is not None"
            env = {**os.environ, "HOME": tmp, "PYTHONPATH": str(RAIZ), "PYTHONDONTWRITEBYTECODE": "1"}
            r = subprocess.run([sys.executable, "-c", codigo], cwd=tmp, env=env,
                               capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_jwm_session_executa_jcore_jwm_e_exporta_raiz(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "JDev"
            core = app / "jcore"
            core.mkdir(parents=True)
            shutil.copy(RAIZ / "jwm-session", app / "jwm-session")
            marker = Path(tmp) / "launch.json"
            (core / "JWM.py").write_text(
                "import json,os,sys; "
                "open(os.environ['JCORE_MARKER'],'w').write(json.dumps([sys.argv[1:],sys.path]))\n",
                encoding="utf-8")
            env = {**os.environ, "HOME": tmp, "XDG_CACHE_HOME": str(Path(tmp) / "cache"),
                   "JCORE_MARKER": str(marker), "JCOMPOSITOR": "nenhum", "JBUS": "0",
                   "JBIRDS": "0", "JHELLO": "0", "JDOODLES": "0",
                   "DBUS_SESSION_BUS_ADDRESS": "test-session"}
            env.pop("PYTHONPATH", None)
            r = subprocess.run(["sh", str(app / "jwm-session"), "--no-ui"], env=env,
                               capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            args, search = json.loads(marker.read_text(encoding="utf-8"))
            self.assertEqual(args, ["--no-ui"])
            self.assertIn(str(app), search)

    def test_jfiles_picker_encaminha_scripts_do_pacote(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            args_file, path_file = Path(tmp) / "args", Path(tmp) / "pythonpath"
            fake_python = bin_dir / "python3"
            fake_python.write_text(
                "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$JCORE_ARGS\"\n"
                "printf '%s' \"$PYTHONPATH\" > \"$JCORE_PATH\"\n", encoding="utf-8")
            fake_python.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                   "JCORE_ARGS": str(args_file), "JCORE_PATH": str(path_file)}
            env.pop("JPICKER_TERM", None)
            r = subprocess.run(["sh", str(RAIZ / "jfiles-picker"), "1", "1", "0",
                                "/tmp/sugestao", str(Path(tmp) / "out")],
                               env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(r.returncode, 0, f"stdout={r.stdout!r} stderr={r.stderr!r}")
            args = args_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(args[0], str(RAIZ / "jcore" / "JTerm.py"))
            self.assertEqual(args[1], "python3")
            self.assertEqual(args[2], str(RAIZ / "jcore" / "JFiles.py"))
            self.assertIn("--pick", args)
            self.assertIn("--multiple", args)
            self.assertIn("--dir", args)
            self.assertEqual(path_file.read_text(encoding="utf-8").split(os.pathsep)[0], str(RAIZ))


if __name__ == "__main__":
    unittest.main()
