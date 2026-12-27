#!/usr/bin/env python3
"""
jterm_diag - diagnóstico de renderização do JTerm (fonte, célula, emojis e ícones).

    python3 jterm_diag.py        # não precisa de display

Mede pelo jgrid, o mesmo desenhista do JTerm: mostra a fonte usada, o tamanho da célula e,
para vários caracteres, quantas células ocupam e qual fonte tem o glifo. A fonte vem de
JFONTE (padrão: monospace). Cole a saída inteira quando pedir ajuda.
"""
import os
import sys

AMOSTRAS = [
    ("ASCII", "0"),
    ("caixa ─│┌", "─│┌"),
    ("nerd pasta", "\uf07b"),
    ("pasta 📁", "📁"),
    ("arquivo 📄", "📄"),
    ("check ✓", "✓"),
    ("check ✅", "✅"),
    ("estrela ⭐", "⭐"),
    ("python 🐍", "🐍"),
]


def main():
    try:
        import PIL

        from jcore.jgrid import Pintor, _caminho_fonte, _tem, celulas
    except ImportError as exc:
        sys.exit(f"jterm_diag: não consegui importar o jgrid ({exc}). Dependência: pip install pillow")
    familia = os.environ.get("JFONTE", "monospace")
    print(f"Python {sys.version.split()[0]}  Pillow {PIL.__version__}")
    print(f"Fonte do terminal (JFONTE): {familia}")
    print(f"Arquivo da fonte: {_caminho_fonte(familia, False, False) or 'fc-match falhou (fonte embutida do Pillow)'}")
    print()
    pintor = Pintor(10, 2, 12, "#ffffff", "#000000", 0)
    for tamanho in (10, 12, 14, 16):
        pintor.mudar_fonte(tamanho)
        print(f"tamanho {tamanho}: célula {pintor.cw}x{pintor.ch}px")
    print()
    pintor.mudar_fonte(12)
    print(f"{'amostra':<14}{'células':>8}  fonte do glifo")
    for nome, texto in AMOSTRAS:
        usadas = []
        for ch in texto:
            fonte, colorida = pintor._fonte_para(ch, False, False)
            if colorida or _tem(fonte, ch):
                arq = os.path.basename(str(getattr(fonte, "path", "embutida")))
            else:
                arq = "NENHUMA (vira quadradinho)"
            if arq not in usadas:
                usadas.append(arq)
        print(f"{nome:<14}{len(celulas(texto)):>8}  {', '.join(usadas)}")


if __name__ == "__main__":
    main()
