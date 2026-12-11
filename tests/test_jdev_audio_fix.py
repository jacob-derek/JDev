"""jdev-audio-fix.sh: instala o bloco no default.pa do PulseAudio,
limpa o autostart legado e desinstala sem apagar config do usuario."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import _paths

SCRIPT = _paths.RAIZ / "tools" / "jdev-audio-fix.sh"


@unittest.skipUnless(shutil.which("sh"), "sh não encontrado")
class TestJDevAudioFix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        # pactl falso: aplicar() nao pode tocar no PulseAudio de verdade.
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        pactl = bin_dir / "pactl"
        pactl.write_text("#!/bin/sh\necho alsa_output.fake.analog-stereo\nexit 0\n")
        pactl.chmod(0o755)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "JDEV_AUDIO_SINK": "alsa_output.fake.analog-stereo",
            "JDEV_AUDIO_WAIT": "5",
        }
        self.default_pa = self.home / ".config" / "pulse" / "default.pa"

    def tearDown(self):
        self.tmp.cleanup()

    def rodar(self, *args):
        r = subprocess.run(
            ["sh", str(SCRIPT), *args],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_install_cria_default_pa_com_include_e_bloco(self):
        self.rodar("--install")
        texto = self.default_pa.read_text()
        self.assertIn(".include /etc/pulse/default.pa", texto)
        self.assertIn("set-card-profile alsa_card.pci-0000_00_1b.0 output:analog-stereo", texto)
        self.assertIn("set-default-sink alsa_output.fake.analog-stereo", texto)

    def test_install_e_idempotente(self):
        self.rodar("--install")
        self.rodar("--install")
        texto = self.default_pa.read_text()
        self.assertEqual(texto.count("# jdev-audio-fix:begin"), 1)
        self.assertEqual(texto.count("set-card-profile"), 1)

    def test_install_preserva_default_pa_existente(self):
        self.default_pa.parent.mkdir(parents=True)
        self.default_pa.write_text(".include /etc/pulse/default.pa\nload-module module-null-sink\n")
        self.rodar("--install")
        texto = self.default_pa.read_text()
        self.assertIn("load-module module-null-sink", texto)
        self.assertIn("# jdev-audio-fix:begin", texto)

    def test_install_limpa_legado_xdg_e_sway(self):
        autostart = self.home / ".config" / "autostart"
        autostart.mkdir(parents=True)
        (autostart / "jdev-audio-fix.desktop").write_text(
            "[Desktop Entry]\nExec=/bin/sh jdev-audio-fix.sh --apply\n"
        )
        sway = self.home / ".config" / "sway"
        sway.mkdir(parents=True)
        (sway / "config").write_text(
            "bindsym Mod4+Return exec foot\n"
            "# jdev-audio-fix:begin\n"
            'exec /bin/sh "/home/jacob/JDev/tools/jdev-audio-fix.sh" --apply\n'
            "# jdev-audio-fix:end\n"
        )
        self.rodar("--install")
        self.assertFalse((autostart / "jdev-audio-fix.desktop").exists())
        config = (sway / "config").read_text()
        self.assertIn("bindsym Mod4+Return exec foot", config)
        self.assertNotIn("jdev-audio-fix", config)

    def test_uninstall_remove_arquivo_que_so_tinha_o_bloco(self):
        self.rodar("--install")
        self.rodar("--uninstall")
        self.assertFalse(self.default_pa.exists())

    def test_uninstall_preserva_config_do_usuario(self):
        self.default_pa.parent.mkdir(parents=True)
        self.default_pa.write_text(".include /etc/pulse/default.pa\nload-module module-null-sink\n")
        self.rodar("--install")
        self.rodar("--uninstall")
        texto = self.default_pa.read_text()
        self.assertIn("load-module module-null-sink", texto)
        self.assertNotIn("jdev-audio-fix", texto)

    def test_install_xinitrc_antes_do_exec_e_uninstall_remove(self):
        xinitrc = self.home / ".xinitrc"
        xinitrc.write_text("export LANG=pt_BR.UTF-8\nexec dbus-run-session i3\n")
        self.rodar("--install")
        texto = xinitrc.read_text()
        self.assertIn("# jdev-audio-fix:begin", texto)
        self.assertLess(texto.index("# jdev-audio-fix:begin"), texto.index("exec dbus-run-session"))
        self.assertIn("jdev-audio-fix.sh\" --apply", texto)
        # idempotente tambem no xinitrc
        self.rodar("--install")
        self.assertEqual(xinitrc.read_text().count("# jdev-audio-fix:begin"), 1)
        self.rodar("--uninstall")
        texto = xinitrc.read_text()
        self.assertNotIn("jdev-audio-fix", texto)
        self.assertIn("exec dbus-run-session i3", texto)

    def test_apply_espera_a_placa_aparecer(self):
        # pactl que falha nas 2 primeiras tentativas (placa ainda nao
        # descoberta no boot) e depois aceita.
        contador = self.home / "contador"
        pactl = self.home / "bin" / "pactl"
        pactl.write_text(
            "#!/bin/sh\n"
            f'c=$(cat "{contador}" 2>/dev/null || echo 0)\n'
            'if [ "$1" = set-card-profile ]; then\n'
            f'  echo $((c + 1)) > "{contador}"\n'
            '  [ "$c" -ge 2 ] || exit 1\n'
            "fi\n"
            "echo alsa_output.fake.analog-stereo\n"
            "exit 0\n"
        )
        pactl.chmod(0o755)
        saida = self.rodar("--apply")
        self.assertIn("sink=alsa_output.fake.analog-stereo", saida)
        self.assertEqual(contador.read_text().strip(), "3")

    def test_status(self):
        self.assertIn("nao instalado", self.rodar("--status"))
        self.rodar("--install")
        self.assertIn("instalado:", self.rodar("--status"))


if __name__ == "__main__":
    unittest.main()
