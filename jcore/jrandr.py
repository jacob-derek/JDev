"""jrandr: shim fino sobre o jcrtc (o JWM ainda importa `jrandr`).

O motor de RandR vive no jcrtc: variantes *_current (sem re-sondar saídas), sem subprocess, sem xrandr.
Aqui só sobra a interface antiga:

    monitores(dpy, raiz)  ->  ([(x, y, w, h)], primário ou None, nomes conectados) ou None se falhar
    EVENTOS               ->  máscara para raiz.xrandr_select_input(EVENTOS)

Código novo importa o jcrtc direto.
"""
from jcore.jcrtc import EVENTOS, monitores

__all__ = ["EVENTOS", "monitores"]
