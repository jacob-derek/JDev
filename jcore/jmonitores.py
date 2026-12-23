"""Correspondência entre retângulos de monitores antes/depois de uma mudança de layout.

O JScreens/JCRTC normaliza a disposição para a origem (0, 0): arrastar o VGA um pouco para
cima pode deslocar o HDMI para baixo no espaço absoluto do X, mesmo sem o HDMI ter se mexido
na mesa. As janelas guardam coordenadas absolutas, então o JWM precisa saber quanto cada
monitor andou para levar as janelas dele junto, mantendo a posição relativa na tela física.
"""

from __future__ import annotations

Ret = tuple[int, int, int, int]


def deslocamentos(antes: list[Ret], depois: list[Ret]) -> dict[int, tuple[int, int, int]]:
    """{índice antigo: (índice novo, dx, dy)} casando monitores pelo centro mais próximo.

    Só casa quando a quantidade é a mesma: ligar/desligar monitor é outra história (aí quem
    decide é o arrange, prendendo as janelas na caixa nova). O tamanho entra como desempate
    para uma rotação não casar com o monitor vizinho.
    """
    if not antes or len(antes) != len(depois):
        return {}
    pares = []
    for i, (ax, ay, aw, ah) in enumerate(antes):
        for j, (bx, by, bw, bh) in enumerate(depois):
            dist = abs((ax + aw / 2) - (bx + bw / 2)) + abs((ay + ah / 2) - (by + bh / 2))
            dist += abs(aw - bw) + abs(ah - bh)
            pares.append((dist, i, j))
    usados_a: set[int] = set()
    usados_b: set[int] = set()
    saida: dict[int, tuple[int, int, int]] = {}
    for _dist, i, j in sorted(pares):
        if i in usados_a or j in usados_b:
            continue
        usados_a.add(i)
        usados_b.add(j)
        saida[i] = (j, depois[j][0] - antes[i][0], depois[j][1] - antes[i][1])
    return saida


def _coberto(ret: Ret, monitores: list[Ret]) -> bool:
    """O retângulo inteiro cai sobre algum monitor (pode atravessar a emenda)?"""
    x, y, w, h = ret
    xs = sorted({x, x + w} | {min(max(mx, x), x + w) for mx, _my, mw, _mh in monitores
                              for mx in (mx, mx + mw)})
    ys = sorted({y, y + h} | {min(max(my, y), y + h) for _mx, my, _mw, mh in monitores
                              for my in (my, my + mh)})
    for x1, x2 in zip(xs, xs[1:], strict=False):
        for y1, y2 in zip(ys, ys[1:], strict=False):
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            if not any(mx <= cx < mx + mw and my <= cy < my + mh
                       for mx, my, mw, mh in monitores):
                return False
    return True


def prender_na_uniao(ret: Ret, monitores: list[Ret]) -> Ret:
    """Prende uma janela flutuante às beiradas reais dos monitores.

    A caixa que une os monitores tem vazio (o preto acima/abaixo do HDMI quando ele está
    alinhado pelo meio do VGA em pé). Só olhar o centro da janela deixava ela parar no meio
    do vazio, sem nunca encostar no canto do HDMI. Aqui: se a janela inteira está sobre
    monitores de verdade (inclusive atravessando a emenda), fica; senão ela é puxada para
    dentro do monitor onde ela mais se sobrepõe.
    """
    if not monitores or _coberto(ret, monitores):
        return ret
    x, y, w, h = ret

    def sobreposicao(m: Ret) -> int:
        mx, my, mw, mh = m
        return (max(0, min(x + w, mx + mw) - max(x, mx))
                * max(0, min(y + h, my + mh) - max(y, my)))

    mx, my, mw, mh = max(monitores, key=sobreposicao)
    return (max(mx, min(x, mx + mw - w)) if w <= mw else mx,
            max(my, min(y, my + mh - h)) if h <= mh else my,
            w, h)
