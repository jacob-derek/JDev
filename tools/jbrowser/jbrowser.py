#!/usr/bin/env python3
"""JBrowser 0.7: motor proprio (urllib + tkinter) para o local; WebKitGTK (jweb.py) para a web."""
import html
import re
import sys
from pathlib import Path
import tkinter as tk
import tkinter.font as tkfont
from urllib.parse import parse_qs, quote, unquote, urldefrag, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

import css
import jsweb
import jweb
import jyt
from layout import Painter

VOID = {"br", "hr", "img", "meta", "link", "input", "source", "wbr", "area", "base", "col", "embed"}
TOKEN = re.compile(r"<!--.*?-->|<(script|style)\b.*?</\1\s*>|<[!/a-zA-Z](?:\"[^\"]*\"|'[^']*'|[^'\">])*>|[^<]+|<",
                   re.S | re.I)
ATTR = re.compile(r"([^\s=/>]+)(?:\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+))?")


class Node:
    def __init__(self, tag, attrs=None, text=""):
        self.tag, self.attrs, self.text, self.children = tag, attrs or {}, text, []


def parse(source):
    root = Node("root")
    stack = [root]
    for m in TOKEN.finditer(source):
        tok = m.group(0)
        if m.group(1) or tok.startswith(("<!", "<?")):
            continue
        if tok.startswith("</"):
            name = tok[2:-1].strip().lower()
            for i in range(len(stack) - 1, 0, -1):
                if stack[i].tag == name:
                    del stack[i:]
                    break
        elif tok.startswith("<") and len(tok) > 1:
            parts = tok[1:-1].rstrip("/").split(None, 1)
            if not parts:
                continue
            tag = parts[0].lower()
            attrs = {k.lower(): html.unescape(v.strip("\"'"))
                     for k, v in ATTR.findall(parts[1] if len(parts) > 1 else "")}
            if tag in ("p", "li") and stack[-1].tag == tag:
                stack.pop()
            node = Node(tag, attrs)
            stack[-1].children.append(node)
            if tag not in VOID and not tok.endswith("/>") and len(stack) < 200:
                stack.append(node)
        else:
            stack[-1].children.append(Node("#text", text=html.unescape(tok)))
    return root


def inline(text):
    codes = []

    def keep(m):
        codes.append(m.group(1))
        return f"\0{len(codes) - 1}\0"

    text = html.escape(re.sub(r"`([^`]+)`", keep, text.replace("\0", "")))
    text = re.sub(r"!?\[([^\]]*)\]\(([^)\s]+)[^)]*\)", r'<a href="\2">\1</a>', text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*([^*\s][^*]*)\*", r"<i>\1</i>", text)
    return re.sub("\0(\\d+)\0", lambda m: f"<code>{html.escape(codes[int(m.group(1))])}</code>", text)


def markdown(source):
    out, para, code = [], [], None

    def flush():
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()

    for line in source.splitlines():
        s = line.strip()
        if s.startswith("```"):
            flush()
            if code is None:
                code = []
            else:
                out.append(f"<pre>{html.escape(chr(10).join(code))}</pre>")
                code = None
        elif code is not None:
            code.append(line)
        elif m := re.match(r"(#{1,6})\s+(.*)", s):
            flush()
            n = min(len(m[1]), 4)
            out.append(f"<h{n}>{inline(m[2])}</h{n}>")
        elif re.fullmatch(r"(-{3,}|\*{3,})", s):
            flush()
            out.append("<hr>")
        elif m := re.match(r"([-*+]|\d+\.)\s+(.*)", s):
            flush()
            out.append(f"<li>{inline(m[2])}</li>")
        elif s.startswith("|"):
            flush()
            if not re.fullmatch(r"[|\s:-]+", s):
                out.append(f"<div>{inline(s.strip('|').replace('|', ' | '))}</div>")
        elif s.startswith(">"):
            flush()
            out.append(f"<blockquote><i>{inline(s.lstrip('> '))}</i></blockquote>")
        elif not s:
            flush()
        else:
            para.append(s)
    flush()
    if code is not None:
        out.append(f"<pre>{html.escape(chr(10).join(code))}</pre>")
    return "".join(out)


def load(url, data=None):
    if "://" not in url:
        path = Path(url).expanduser()
        url = path.resolve().as_uri() if path.exists() or url.startswith(("/", "~", ".")) else "https://" + url
    url = urldefrag(url)[0]
    if url.startswith("file://"):
        path = Path(unquote(url[7:]))
        if path.is_dir():
            index = next((path / n for n in ("INDEX.md", "README.md", "index.html") if (path / n).exists()), None)
            if index is None:
                items = "".join(f'<li><a href="{quote(p.name)}{"/" if p.is_dir() else ""}">{html.escape(p.name)}</a></li>'
                                for p in sorted(path.iterdir()))
                return path.as_uri() + "/", items
            url = index.as_uri()
    if not url.startswith(("http://", "https://", "file://")):
        raise ValueError("endereco nao suportado")
    with urlopen(Request(url, data=data, headers={"User-Agent": "JBrowser/0.7"}), timeout=10) as r:
        charset = r.headers.get_content_charset() or "utf-8"
        final, text = r.geturl(), r.read(2_000_000).decode(charset, "replace")
    return final, markdown(text) if final.lower().endswith(".md") else text


def has_text(node):
    if node.tag in ("head", "script", "style", "noscript", "title"):
        return False
    if node.tag == "input":
        return node.attrs.get("type") != "hidden"
    return bool(node.text.strip()) or any(map(has_text, node.children))


def explain_blank(url, source):
    """Troca a tela branca por um aviso quando a pagina depende de JavaScript."""
    parts = urlsplit(url)
    google = re.fullmatch(r"(www\.)?google(\.[a-z]{2,3}){1,2}", parts.netloc) and parts.path == "/search"
    if not google and has_text(parse(source)):
        return source
    query = parse_qs(parts.query).get("q", [""])[0]
    link = ""
    if query:
        other = "https://lite.duckduckgo.com/lite/?" + urlencode({"q": query})
        link = f'<p><a href="{html.escape(other)}">Pesquisar "{html.escape(query)}" no DuckDuckGo</a></p>'
    return ("<h2>Esta pagina precisa de JavaScript</h2>"
            "<p>O JBrowser ainda nao roda JavaScript de sites da internet.</p>" + link)


class Cached:
    """Guarda as medidas da fonte: cada pergunta ao Tk custa caro."""
    def __init__(self, font):
        self.font, self.widths, self.sizes = font, {}, {}

    def measure(self, text):
        if text not in self.widths:
            self.widths[text] = self.font.measure(text)
        return self.widths[text]

    def metrics(self, name):
        if name not in self.sizes:
            self.sizes[name] = self.font.metrics(name)
        return self.sizes[name]


class Browser:
    def __init__(self, win, url, proprio=False):
        self.proprio = proprio
        self.win, self.url, self.tree, self.history, self.fonts = win, "", Node("root"), [], {}
        win.title("JBrowser")
        win.geometry("1200x750")
        top = tk.Frame(win)
        top.pack(fill="x")
        tk.Button(top, text="<", command=self.back).pack(side="left")
        self.bar = tk.Entry(top)
        self.bar.pack(side="left", fill="x", expand=True)
        self.bar.bind("<Return>", lambda e: self.typed(self.bar.get().strip()))
        self.canvas = tk.Canvas(win, bg="#f4efe6", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resized)
        self.canvas.bind("<Button-1>", self.clicked)
        self.links, self.timers, self.width, self.measured, self.items = {}, {}, 0, {}, {}
        self.canvas.bind("<Button-4>", lambda e: self.scroll(-3))
        self.canvas.bind("<Button-5>", lambda e: self.scroll(3))
        win.bind("<Control-l>", lambda e: (self.bar.focus(), self.bar.select_range(0, "end")))
        self.page, self.focus = None, None
        self.canvas.bind("<Key>", self.key)
        self.go(url)

    def typed(self, text):
        """Barra de endereco: o que nao parece endereco vira pesquisa."""
        address = "://" in text or text.startswith(("/", "~", ".", "localhost")) or Path(text).exists() \
            or (" " not in text and "." in text)
        if text.startswith("yt "):
            self.go("yt:" + quote(text[3:].strip()))
        elif text:
            self.go(text if address else ("https://lite.duckduckgo.com/lite/?" if self.proprio else "https://duckduckgo.com/?")
                    + urlencode({"q": text}))

    def field(self, node):
        kind = node.attrs.get("type", "submit" if node.tag == "button" else "text")
        if node.tag == "input" and kind not in ("submit", "button"):
            old = None if self.focus is None else find_field(self.tree, self.focus, bool(self.page))
            if old:
                old.focused = False
            self.focus = node.nid if self.page else node
            self.canvas.focus_set()
            self.draw()
        elif not self.page and kind == "submit":
            self.submit(node, node)

    def submit(self, node, button=None):
        form = node.parent
        while form and form.tag != "form":
            form = form.parent
        if not form:
            return
        values = []

        def collect(n):
            kind = n.attrs.get("type", "text")
            skip = (kind in ("submit", "button") and n is not button) or (
                kind in ("checkbox", "radio") and "checked" not in n.attrs)
            if n.tag == "input" and n.attrs.get("name") and not skip:
                values.append((n.attrs["name"], n.attrs.get("value", "")))
            for c in n.children:
                collect(c)

        collect(form)
        target = urljoin(self.url, form.attrs.get("action") or self.url)
        if not target.startswith(("http://", "https://")):
            return
        if form.attrs.get("method", "get").lower() == "post":
            self.go(target, data=urlencode(values).encode())
        else:
            self.go(target.split("?")[0] + "?" + urlencode(values))

    def key(self, event):
        if self.focus is None:
            return
        node = find_field(self.tree, self.focus, bool(self.page))
        if not node:
            return
        old = value = node.attrs.get("value", "")
        if event.keysym == "BackSpace":
            value = value[:-1]
        elif event.state & 4 and event.keysym.lower() == "v":
            try:
                value += self.win.clipboard_get().replace("\n", " ")
            except tk.TclError:
                pass
        elif event.char and event.char.isprintable() and not event.state & 4:
            value += event.char
        if event.keysym == "Escape":
            self.focus = None
        names = {"Return": "Enter", "Escape": "Escape", "Up": "ArrowUp", "Down": "ArrowDown"}
        name = names.get(event.keysym, "")
        node.attrs["value"] = value
        if value == old and not name:
            return
        if node in self.items:
            self.canvas.itemconfigure(self.items[node], text=value + ("" if self.focus is None else "|"))
        if self.page:
            def send(key=""):
                self.run_js(lambda: self.page.type(node.nid, value, key))
            if name:
                if "type" in self.timers:
                    self.win.after_cancel(self.timers.pop("type"))
                    send()
                send(name)
            else:
                self.later("type", 250, send)
        elif name == "Enter":
            self.submit(node)

    def go(self, url, remember=True, data=None):
        if "type" in self.timers:
            self.win.after_cancel(self.timers.pop("type"))
        handled = jyt.handle(url)
        try:
            alvo = url if "://" in url or url.startswith("yt:") else jweb.normalizar(url)
            if not handled and not self.proprio and data is None and jweb.rota(alvo) == "web":
                erro = jweb.abrir(alvo)
                if not erro:
                    return
                raise RuntimeError(erro + "\nOu abra com --proprio.")
            final, source = handled if handled else load(url, data)
        except Exception as e:
            final, source = url, f"<h1>Erro</h1><p>{html.escape(str(e))}</p>"
        if final.startswith(("http://", "https://")):
            source = explain_blank(final, source)
        if remember and self.url:
            self.history.append(self.url)
        self.url, self.tree, self.page, self.focus = final, parse(source), None, None
        self.sheet = css.parse(css.DEFAULT, 1200)
        if final.startswith("file://"):
            self.load_styles(source)
        self.table = css.index(self.sheet)
        # JavaScript so em arquivos locais por enquanto
        if final.startswith("file://") and jsweb.SCRIPT.search(source):
            try:
                self.page = jsweb.Page(unquote(final[7:]), source, parse, Node)
                self.tree = self.page.tree()
            except Exception as e:
                self.tree = parse(f"<h1>Erro no JavaScript</h1><pre>{html.escape(str(e))}</pre>")
        self.bar.delete(0, "end")
        self.bar.insert(0, final)
        self.draw()
        self.canvas.yview_moveto(0)

    def back(self):
        if self.history:
            self.go(self.history.pop(), remember=False)

    def click(self, nid):
        self.run_js(lambda: self.page.click(nid))

    def run_js(self, action):
        before = after = ""
        try:
            before = self.page.ctx.eval("location.href")
            href = action() or ""
            after = self.page.ctx.eval("location.href")
            self.tree = self.page.tree()
            wanted = self.page.ctx.eval("__takeFocus()")
            if wanted:
                self.focus = wanted
                self.canvas.focus_set()
        except Exception as e:
            href, self.tree = "", parse(f"<h1>Erro no JavaScript</h1><pre>{html.escape(str(e))}</pre>")
        self.draw()
        # trocou de capitulo: pula o sumario e vai para o texto
        if before != after:
            self.canvas.yview_moveto(0)
        if href.startswith(("http://", "https://")) and not href.startswith(jsweb.ORIGIN):
            self.go(href)

    def follow(self, href):
        if isinstance(href, tuple):
            return self.field(href[1])
        if isinstance(href, int):
            return self.click(href)
        if href.startswith("ytplay:"):
            err = jyt.play(href[7:])
            if err:
                self.go("yt:" + quote(err))
            return
        if href.startswith("yt:"):
            return self.go(href)
        # paginas da web nao podem abrir arquivos locais
        target = urljoin(self.url, href)
        parts = urlsplit(target)
        # o DuckDuckGo embrulha os resultados num redirecionamento
        if parts.netloc.endswith("duckduckgo.com") and parts.path == "/l/":
            target = parse_qs(parts.query).get("uddg", [target])[0]
        if target.startswith(("http://", "https://")) or self.url.startswith("file://"):
            self.go(target)

    def scroll(self, n):
        self.canvas.yview_scroll(n, "units")

    def load_styles(self, source):
        page = Path(unquote(self.url[7:]))
        for tag in re.findall(r"<link\b[^>]*>", source, re.I):
            m = re.search(r"href\s*=\s*[\"']([^\"']+\.css)[\"']", tag, re.I)
            if not m or "://" in m[1]:
                continue
            ref = m[1]
            roots = page.parents if ref.startswith("/") else [page.parent]
            found = next((d / ref.lstrip("/") for d in roots if (d / ref.lstrip("/")).is_file()), None)
            if found:
                css.parse(found.read_text(errors="replace"), 1200, self.sheet)

    def font(self, family, size, bold, italic):
        key = (family, size, bold, italic)
        if key not in self.fonts:
            # tamanho negativo = pixels
            self.fonts[key] = Cached(tkfont.Font(family=family, size=-size, weight="bold" if bold else "normal",
                                                 slant="italic" if italic else "roman"))
        return self.fonts[key]

    def bind(self, item, href):
        self.links[item] = href

    def clicked(self, event):
        for item in self.canvas.find_withtag("current"):
            if item in self.links:
                self.follow(self.links[item])
                break

    def resized(self, event):
        # so redesenha quando a largura muda e a janela para de mexer
        if event.width != self.width:
            self.width = event.width
            self.later("resize", 150, self.draw)

    def later(self, name, ms, action):
        if name in self.timers:
            self.win.after_cancel(self.timers[name])

        def run():
            del self.timers[name]
            action()

        self.timers[name] = self.win.after(ms, run)

    def draw(self):
        self.canvas.delete("all")
        self.links = {}
        width = max(self.canvas.winfo_width(), 200)
        if self.focus is not None:
            node = find_field(self.tree, self.focus, bool(self.page))
            if node:
                node.focused = True
        css.apply(self.tree, self.table)
        self.tree.style["display"] = "block"
        body = find(self.tree, "body")
        if not body:  # Markdown e paginas sem <body> ganham margem
            self.tree.style.update({f"padding-{k}": "32px" for k in ("left", "right", "top")})
        if body:
            self.canvas.config(bg=css.color(body.style.get("background-color")) or "#f4efe6")
        painter = Painter(self.canvas, self.font, self.bind)
        height = painter.box(self.tree, 0, 0, width)[0]
        painter.float_all(width, self.canvas.canvasy(0))
        self.items = painter.fields
        if painter.junk:
            self.canvas.delete(*painter.junk)
        self.canvas.config(scrollregion=(0, 0, width, max(height + 40, self.canvas.winfo_height())),
                           yscrollincrement=20)


def find_field(node, key, by_id):
    if node.tag == "input" and (getattr(node, "nid", None) == key if by_id else node is key):
        return node
    return next((f for f in (find_field(c, key, by_id) for c in node.children) if f), None)


def find(node, tag):
    if node.tag == tag:
        return node
    return next((f for f in (find(c, tag) for c in node.children) if f), None)


def main(args):
    forcar = "proprio" if "--proprio" in args else "web" if "--web" in args else None
    resto = [a for a in args if a not in ("--proprio", "--web")]
    if not resto and forcar != "proprio":
        # inicializacao sem argumento: pagina inicial (jweb.INICIAL), barra focada
        try:
            jweb.main()
        except jweb.FaltaDependencia as e:
            sys.exit(f"{e}\nOu rode: jbrowser --proprio {jweb.INICIAL}")
        return
    # --proprio sem argumento mantem um alvo leve para o motor proprio
    texto = " ".join(resto) or "example.com"
    url = jweb.normalizar(texto)
    if jweb.rota(url, forcar) == "web":
        try:
            jweb.main(url)
        except jweb.FaltaDependencia as e:
            sys.exit(f"{e}\nOu rode: jbrowser --proprio {texto}")
        return
    window = tk.Tk()
    Browser(window, url, proprio=forcar == "proprio")
    window.mainloop()


def _cli(args) -> int:
    if "-h" in args or "--help" in args:
        print('uso: jbrowser.py [-h] [--proprio | --web] [URL ou busca]')
        return 0
    flags = [a for a in args if a.startswith("-") and a != "-" and a not in ("--proprio", "--web")]
    if flags:
        print(f"jbrowser: opção desconhecida: {flags[0]} (veja --help)", file=sys.stderr)
        return 2
    try:
        main(args)
    except tk.TclError as exc:
        if not str(exc).startswith(("no display name", "couldn't connect to display")):
            raise
        print("jbrowser: sem interface gráfica (DISPLAY ausente ou inacessível).", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
