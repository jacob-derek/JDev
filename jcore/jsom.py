"""jsom - sons curtos da interface do JDev.

Os arquivos vivem em ``assets/sounds/`` na raiz do repositório (ao lado de
``assets/icons/``). Tocar um som nunca bloqueia quem chamou: cada som é um
processo filho destacado (sessão própria, sem stdin/stdout/stderr) que toca e
morre; uma threadzinha só espera o filho para não deixar zumbi. Vários sons
podem tocar ao mesmo tempo, cada um no seu processo, sem disputar trava nem
barramento. Sem player instalado, sem arquivo ou com ``JDEV_SONS=0``, vira
silêncio: som de interface nunca derruba o programa.

Players tentados, nesta ordem: paplay e pw-play (PulseAudio/PipeWire), aplay
(ALSA) e ffplay (ffmpeg). O primeiro que existir é lembrado.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PASTA = RAIZ / "assets" / "sounds"

# nome lógico -> arquivo em assets/sounds/
SONS = {
    "janela-abrir": "window-open.wav",
    "painel-abrir": "panel-open.wav",
    "painel-fechar": "panel-close.wav",
    "intro": "session-intro.wav",
    "notificacao": "notification.wav",
    "clique": "ui-click.wav",
    "mosaico": "tile-move.wav",
    "mosaico-alt": "tile-move-alt.wav",
    # Mexer no mosaico: toque macio de desktop, na família dos sons do
    # Cinnamon/Mint (tile/switch) -- corpo grave-médio, ataque arredondado,
    # volume baixo, nada de clique de jogo. A direção vai no contorno:
    # cima sobe um pouco, baixo desce, esquerda/direita pendem no estéreo.
    "mosaico-cima": "tile-suave-cima.wav",
    "mosaico-direita": "tile-suave-direita.wav",
    "mosaico-esquerda": "tile-suave-esquerda.wav",
    "mosaico-baixo": "tile-suave-baixo.wav",
}

# Direção (seta ou hjkl) -> som de mexer o mosaico naquela direção.
MOSAICO_DIRECOES = {
    "up": "mosaico-cima", "k": "mosaico-cima",
    "right": "mosaico-direita", "l": "mosaico-direita",
    "left": "mosaico-esquerda", "h": "mosaico-esquerda",
    "down": "mosaico-baixo", "j": "mosaico-baixo",
}

_PLAYERS = ("paplay", "pw-play", "aplay", "ffplay")
_player: str | None = None
_player_procurado = False
_trava = threading.Lock()


def caminho(nome: str) -> Path | None:
    """Arquivo do som lógico `nome`; None se o nome não existe."""
    arquivo = SONS.get(nome)
    return PASTA / arquivo if arquivo else None


def comando(player: str, arquivo: Path) -> list[str]:
    """Linha de comando do player para tocar `arquivo` uma vez e sair."""
    if player == "ffplay":
        return [player, "-nodisp", "-autoexit", "-loglevel", "quiet", str(arquivo)]
    if player == "aplay":
        return [player, "-q", str(arquivo)]
    return [player, str(arquivo)]          # paplay / pw-play


def _achar_player(which=shutil.which) -> str | None:
    global _player, _player_procurado
    with _trava:
        if not _player_procurado:
            _player_procurado = True
            _player = next((p for p in _PLAYERS if which(p)), None)
        return _player


def _esperar(proc) -> None:
    try:
        proc.wait()
    except Exception:
        pass


def tocar(nome: str, *, popen=subprocess.Popen, which=shutil.which) -> bool:
    """Toca o som lógico `nome` sem bloquear. True se um player foi disparado.

    Nunca levanta: nome desconhecido, arquivo ausente, nenhum player ou
    JDEV_SONS=0/JDEV_SOM=0 simplesmente não tocam nada.
    """
    if os.environ.get("JDEV_SONS", "1") == "0" or os.environ.get("JDEV_SOM", "1") == "0":
        return False
    arquivo = caminho(nome)
    if arquivo is None or not arquivo.is_file():
        return False
    player = _achar_player(which)
    if player is None:
        return False
    try:
        proc = popen(comando(player, arquivo), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)
    except (OSError, ValueError):
        return False
    # O filho é destacado e morre sozinho; a thread só colhe o cadáver (sem
    # zumbi) e não segura a UI. Um som por processo: tocar vários ao mesmo
    # tempo é só disparar vários.
    threading.Thread(target=_esperar, args=(proc,), daemon=True).start()
    return True


def tocar_mosaico(direcao: str, **kw) -> bool:
    """Toque suave conforme a direção em que o mosaico mexeu.

    Mesmo caminho leve de tocar(): processo destacado, sem esperar, e o
    mudo/volume do sistema (e JDEV_SONS=0) continuam mandando. Direção
    desconhecida é silêncio, nunca erro na tecla.
    """
    nome = MOSAICO_DIRECOES.get(str(direcao).strip().lower())
    return tocar(nome, **kw) if nome else False
