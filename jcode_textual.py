#!/usr/bin/env python3
"""Protótipo do visual novo do JCode em Textual: abre, edita e salva.

Uso: python3 jcode_textual.py arquivo      (precisa do JCode.py na mesma pasta)
"""
import sys
from pathlib import Path

from rich.segment import Segment
from rich.style import Style
from textual.app import App
from textual.binding import Binding
from textual.strip import Strip
from textual.widgets import Static, TextArea
from textual.widgets.text_area import TextAreaTheme

from JCode import (assinatura_arquivo, calcular_indentacao_enter, codificar_para_salvar,
                   gravar_arquivo, ler_arquivo)

FUNDO, TEXTO, APAGADO, DESTAQUE = "#1a1b26", "#c0caf5", "#3b4261", "#e0af68"
LINHA = "#24283b"
LINGUAGENS = {".py": "python", ".md": "markdown", ".json": "json", ".toml": "toml",
              ".sh": "bash", ".rs": "rust", ".css": "css", ".html": "html"}

TEMA = TextAreaTheme(
    name="caderno",
    base_style=Style(color=TEXTO, bgcolor=FUNDO),
    gutter_style=Style(color="#565f89", bgcolor=FUNDO),
    cursor_style=Style(color=FUNDO, bgcolor=TEXTO),
    cursor_line_style=Style(bgcolor=LINHA),
    cursor_line_gutter_style=Style(color=DESTAQUE, bgcolor=LINHA, bold=True),
    selection_style=Style(bgcolor="#33467c"),
    syntax_styles={
        "keyword": Style(color="#bb9af7"), "keyword.function": Style(color="#bb9af7"),
        "keyword.operator": Style(color="#bb9af7"), "keyword.return": Style(color="#bb9af7"),
        "conditional": Style(color="#bb9af7"), "repeat": Style(color="#bb9af7"),
        "include": Style(color="#bb9af7"), "string": Style(color="#9ece6a"),
        "comment": Style(color="#636da6", italic=True), "number": Style(color="#ff9e64"),
        "function": Style(color="#7aa2f7"), "function.call": Style(color="#7aa2f7"),
        "method.call": Style(color="#7aa2f7"), "class": Style(color="#7dcfff"),
        "operator": Style(color="#89ddff"),
    },
)


class Editor(TextArea):
    """TextArea com guias de bloco (│ └) e marcas de linha atual / continuação."""

    def recuo(self, i):
        """(colunas de recuo, está vazia?). Linha vazia usa o recuo da próxima com texto."""
        total = self.document.line_count
        for j in range(i, min(total, i + 200)):
            linha = self.document.get_line(j).expandtabs(4)
            if linha.strip():
                return len(linha) - len(linha.lstrip()), j != i
        return 0, True

    def bloco_atual(self):
        """(coluna, primeira, última) da guia onde o cursor está, ou None."""
        linha = self.cursor_location[0]
        total = self.document.line_count
        n = self.recuo(linha)[0]
        abre = linha + 1 < total and self.recuo(linha + 1)[0] > n
        col = n if abre else ((n - 1) // 4) * 4
        if col < 0:
            return None
        a = linha + 1 if abre else linha
        b = a
        while a > 0 and a > linha - 1000 and self.recuo(a - 1)[0] > col:
            a -= 1
        while b + 1 < total and b < linha + 1000 and self.recuo(b + 1)[0] > col:
            b += 1
        return col, a, b

    def render_line(self, y):
        tira = super().render_line(y)
        pos = y + self.scroll_offset.y
        mapa = self.wrapped_document._offset_to_line_info
        if pos >= len(mapa):
            return tira
        i, parte = mapa[pos]
        margem = self.gutter_width
        trocas = {}
        if i == self.cursor_location[0]:
            trocas[margem - 1] = ("▌", DESTAQUE)
        elif parte:
            trocas[margem - 1] = ("┊", APAGADO)
        if not parte:
            n, vazia = self.recuo(i)
            prox = self.recuo(i + 1)[0] if i + 1 < self.document.line_count else 0
            atual = self.bloco_atual()
            for col in range(0, n, 4):
                ativa = atual and atual[0] == col and atual[1] <= i <= atual[2]
                fim = not vazia and prox <= col
                trocas[margem + col] = ("└" if fim else "│", DESTAQUE if ativa else APAGADO)

        # reescreve só as células marcadas, mantendo o fundo que já estava lá
        saida, x = [], 0
        for seg in tira:
            estilo = seg.style or Style()
            for c in seg.text:
                troca = trocas.get(x)
                if troca and (c == " " or x < margem):
                    saida.append(Segment(troca[0], estilo + Style(color=troca[1])))
                else:
                    saida.append(Segment(c, estilo))
                x += Segment(c).cell_length
        return Strip(list(Segment.simplify(saida)), tira.cell_length)

    async def _on_key(self, event):
        if event.key == "enter":      # mantém a indentação, como no JCode
            event.stop()
            event.prevent_default()
            linha, col = self.cursor_location
            recuo = calcular_indentacao_enter(self.document.get_line(linha), col)
            inicio, fim = self.selection
            self.replace("\n" + recuo, inicio, fim, maintain_selection_offset=False)
            return
        await super()._on_key(event)


class JCodeProto(App):
    CSS = f"""
    Screen {{ background: {FUNDO}; }}
    Editor {{ border: none; padding: 0; height: 1fr; scrollbar-size-vertical: 1; }}
    Editor:focus {{ border: none; }}
    #rodape {{ height: 1; color: #7982a9; padding: 0 2; }}
    """
    BINDINGS = [
        Binding("ctrl+s", "salvar", priority=True),
        Binding("ctrl+q", "sair", priority=True),
    ]
    ENABLE_COMMAND_PALETTE = False

    def __init__(self, caminho):
        super().__init__()
        self.caminho = Path(caminho)
        self.conteudo = ler_arquivo(self.caminho)
        self.salvo = self.conteudo.texto
        self.assinatura = assinatura_arquivo(self.caminho)
        self.confirmar = None

    def compose(self):
        editor = Editor(soft_wrap=True, show_line_numbers=True, tab_behavior="indent")
        editor.indent_width = 4
        editor.register_theme(TEMA)
        editor.theme = "caderno"
        editor.language = LINGUAGENS.get(self.caminho.suffix.lower())
        editor.load_text(self.conteudo.texto)
        yield editor
        yield Static(id="rodape")

    def on_mount(self):
        self.query_one(Editor).focus()
        self.rodape()

    def rodape(self, aviso=""):
        ed = self.query_one(Editor)
        linha, col = ed.cursor_location
        ponto = " •" if ed.text != self.salvo else ""
        self.query_one("#rodape", Static).update(
            f"❧ {self.caminho.name}{ponto}   {linha + 1}:{col + 1}   {aviso}")

    def on_text_area_selection_changed(self):
        self.rodape()

    def on_text_area_changed(self):
        self.confirmar = None
        self.rodape()

    def action_salvar(self):
        if self.conteudo.erro:
            return self.rodape("leitura falhou: salvar bloqueado")
        if assinatura_arquivo(self.caminho) != self.assinatura and self.confirmar != "salvar":
            self.confirmar = "salvar"
            return self.rodape("mudou no disco! Ctrl+S de novo sobrescreve")
        texto = self.query_one(Editor).text
        c = self.conteudo
        try:
            dados, usado = codificar_para_salvar(texto, c.encoding, c.fim_linha, c.bom)
            gravar_arquivo(self.caminho, dados)
        except OSError as e:
            return self.rodape(f"ERRO AO SALVAR: {e}")
        self.conteudo = c._replace(encoding=usado)
        self.salvo, self.confirmar = texto, None
        self.assinatura = assinatura_arquivo(self.caminho)
        self.rodape("salvo")

    def action_sair(self):
        if self.query_one(Editor).text != self.salvo and self.confirmar != "sair":
            self.confirmar = "sair"
            return self.rodape("não salvo! Ctrl+Q de novo sai sem salvar")
        self.exit()


if __name__ == "__main__":
    if len(sys.argv) != 2 or Path(sys.argv[1]).is_dir():
        sys.exit("Uso: python3 jcode_textual.py arquivo")
    JCodeProto(sys.argv[1]).run()
