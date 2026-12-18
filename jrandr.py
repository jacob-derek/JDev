"""RandR sem subprocess: monitores conectados, retângulos e primário, direto pelo Xlib.

`xrandr --query` custa ~158 ms nesta máquina porque RRGetScreenResources RE-SONDA as saídas
(DDC/EDID do VGA e do HDMI), e esse sondar trava o Xorg inteiro. As variantes *_current só leem o
estado já conhecido do servidor: microssegundos, sem sondar nada, sem fork.

Uso:  dados = monitores(dpy, raiz)   ->  (retângulos, primário, nomes) ou None
      raiz.xrandr_select_input(EVENTOS)  ->  o X passa a avisar (ScreenChange/RRNotify) quando algo mudar
"""
from Xlib.ext import randr

EVENTOS = (randr.RRScreenChangeNotifyMask | randr.RRCrtcChangeNotifyMask
           | randr.RROutputChangeNotifyMask)


def monitores(dpy, raiz):
    """([(x, y, w, h)], primário (x, y, w, h) ou None, nomes das saídas conectadas) ou None se falhar."""
    try:
        res = raiz.xrandr_get_screen_resources_current()
        ts = res.config_timestamp
        prim_id = raiz.xrandr_get_output_primary().output
        rects, nomes, prim = [], [], None
        for saida in res.outputs:
            info = dpy.xrandr_get_output_info(saida, ts)
            if info.connection != randr.Connected:
                continue
            nome = info.name.decode(errors="replace") if isinstance(info.name, bytes) else str(info.name)
            nomes.append(nome)
            if not info.crtc:
                continue
            crtc = dpy.xrandr_get_crtc_info(info.crtc, ts)
            if not (crtc.width and crtc.height):
                continue
            r = (crtc.x, crtc.y, crtc.width, crtc.height)
            if r not in rects:
                rects.append(r)
            if saida == prim_id:
                prim = r
        return rects, prim, tuple(sorted(nomes))
    except Exception:
        return None
