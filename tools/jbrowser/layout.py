"""Layout e desenho: blocos, texto corrido, flex em linha e grade simples."""
from css import color, length

SIDES = ("top", "right", "bottom", "left")


class Painter:
    def __init__(self, canvas, font, bind):
        self.c, self.font_for, self.bind = canvas, font, bind
        self.overlays, self.fields, self.junk = [], {}, []

    def font(self, s):
        family = s.get("font-family", "").lower()
        kind = "monospace" if "mono" in family else "serif" if "serif" in family.replace("sans-serif", "") else "sans-serif"
        weight = s.get("font-weight", "400")
        return self.font_for(kind, max(int(s["font-size"]), 8),
                             weight == "bold" or (weight.isdigit() and int(weight) >= 600),
                             s.get("font-style") == "italic")

    def hidden(self, n):
        s = n.style
        return n.tag != "#text" and (s.get("display") == "none" or s.get("opacity") == "0")

    def inline(self, n):
        return n.tag == "#text" or n.style.get("display", "inline") == "inline"

    def px(self, n, key, base, default=0.0):
        return length(n.style.get(key), n.style["font-size"], base, default)

    def words(self, n, link, bg=None):
        """(palavra, estilo, link, fundo) de um trecho corrido."""
        if self.hidden(n):
            return
        if n.tag == "input":
            button = n.attrs.get("type") in ("submit", "button")
            text = n.attrs.get("value", "")
            if getattr(n, "focused", False):
                text += "|"
            elif not text:
                text = n.attrs.get("placeholder", "") or ("Enviar" if button else "")
            yield text, n.style, ("field", n), "button" if button else "field"
            return
        if n.tag == "#text":
            s = n.parent.style if n.parent else n.style
            text = n.text.upper() if s.get("text-transform") == "uppercase" else n.text
            for w in text.split():
                yield w, s, link, bg
        elif n.tag == "br":
            yield None, n.style, None, None
        else:
            link = self.target(n, link)
            bg = color(n.style.get("background-color")) or bg
            for c in n.children:
                yield from self.words(c, link, bg)

    def backdrop(self, n):
        """Cor atras do campo. Precisa ter alguma: no Tk, caixa vazia so recebe clique na borda."""
        while n:
            found = color(n.style.get("background-color"))
            if found:
                return found
            n = n.parent
        return "#ffffff"

    def target(self, n, link):
        if n.tag == "button" and not getattr(n, "nid", None):
            return ("field", n)
        if n.tag in ("a", "button"):
            return getattr(n, "nid", None) or n.attrs.get("href") or link
        return link

    def natural(self, n):
        """Largura que o elemento teria sem quebrar linha."""
        if self.hidden(n):
            return 0
        if n.tag == "#text":
            s = n.parent.style
            return self.font(s).measure(" ".join(n.text.split()) + " ") if n.text.strip() else 0
        if n.tag == "input":
            return 200
        fixed = self.px(n, "width", 0, None)
        if fixed:
            return fixed
        widths = [self.natural(c) for c in n.children]
        row = n.style.get("display") in ("flex", "inline-flex") and n.style.get("flex-direction") != "column"
        if row or all(self.inline(c) for c in n.children):
            inner = sum(widths) + (self.px(n, "gap", 0) * max(sum(w > 0 for w in widths) - 1, 0) if row else 0)
        else:
            inner = max(widths, default=0)
        inner += self.px(n, "padding-left", 0) + self.px(n, "padding-right", 0) + 2
        return max(inner, self.px(n, "min-width", 0))

    def flow(self, items, x, y, width, link, align):
        cx, line, row, top = x, 0, [], y
        run = None  # [x, palavras, fonte, cor, link]

        def emit():
            nonlocal run
            if run:
                item = self.c.create_text(run[0], y, text=" ".join(run[1]), font=run[2].font, anchor="nw", fill=run[3])
                row.append(item)
                if run[4]:
                    self.bind(item, run[4])
                run = None

        def end():
            nonlocal cx, y, line, row
            emit()
            shift = {"center": 0.5, "right": 1}.get(align, 0) * max(x + width - cx, 0)
            for item in row:
                self.c.move(item, shift, 0)
            y, cx, line, row = y + line, x, 0, []

        for node in items:
            for word, s, href, bg in self.words(node, link):
                if word is None:
                    end()
                    continue
                f = self.font(s)
                w = f.measure(word)
                height = f.metrics("linespace")
                lh = s.get("line-height")
                height = max(height, length(lh + "em" if lh and lh.replace(".", "").isdigit() else lh,
                                            s["font-size"], s["font-size"], height))
                field = bg in ("field", "button")
                if field:
                    w = max(w + 12, min(240, width) if bg == "field" else 0)
                    height = max(height, f.metrics("linespace") + 8)
                if cx + w > x + width and cx > x:
                    end()
                if field or bg:
                    emit()
                if field:
                    box = self.c.create_rectangle(cx, y, cx + w, y + f.metrics("linespace") + 6, width=1,
                                                  outline="#999999", fill=self.backdrop(href[1]))
                    row.append(box)
                    self.bind(box, href)
                    item = self.c.create_text(cx + 6, y + 3, text=word, font=f.font, anchor="nw",
                                              fill=color(s.get("color")) or "#222222")
                    row.append(item)
                    self.bind(item, href)
                    self.fields[href[1]] = item
                    cx += w + 6
                    line = max(line, height)
                    continue
                if bg:
                    row.append(self.c.create_rectangle(cx - 2, y, cx + w + 2, y + f.metrics("linespace"), fill=bg, width=0, outline=""))
                ink = color(s.get("color")) or "#222222"
                if run and (run[2] is not f or run[3] != ink or run[4] != href):
                    emit()
                if run:
                    run[1].append(word)
                else:
                    run = [cx, [word], f, ink, href]
                cx += w + f.measure(" ")
                line = max(line, height)
        end()
        return y - top

    def box(self, n, x, y, width, link=None, fill_width=True):
        """Desenha um elemento; devolve (altura total, retangulo de fundo)."""
        if self.hidden(n):
            return 0, None
        s, link = n.style, self.target(n, link)
        m = {k: self.px(n, f"margin-{k}", width) for k in SIDES}
        p = {k: self.px(n, f"padding-{k}", width) for k in SIDES}
        w = width - m["left"] - m["right"]
        fixed = self.px(n, "width", width, None)
        if s.get("width") == "max-content" or (not fill_width and s.get("display", "").startswith("inline")):
            fixed = self.natural(n)
        limit = self.px(n, "max-width", width, None)
        w = min(v for v in (w, fixed, limit) if v is not None)
        left = x + m["left"]
        if n.parent and n.parent.style.get("align-items") == "center" and n.parent.style.get("flex-direction") == "column":
            left += max(width - m["left"] - m["right"] - w, 0) / 2
        top = y + m["top"]
        bg = color(s.get("background-color"))
        rect = self.c.create_rectangle(0, 0, 0, 0, width=0, outline="", fill=bg or "")
        if not bg:
            self.junk.append(rect)
        if link and bg:
            self.bind(rect, link)
        ix, iw = left + p["left"], max(w - p["left"] - p["right"], 20)
        cy = top + p["top"]
        kids = [c for c in n.children if not self.hidden(c) and not (c.tag == "#text" and not c.text.strip())]
        self.overlays += [c for c in kids if c.tag != "#text" and c.style.get("position") == "fixed"]
        kids = [c for c in kids if c.tag == "#text" or c.style.get("position") != "fixed"]
        display = s.get("display", "inline")
        if n.tag == "input":
            cy += self.flow([n], ix, cy, iw, link, None)
        elif s.get("white-space") == "pre" and n.tag == "pre":
            cy += self.pre(n, ix, cy)
        elif display in ("flex", "inline-flex") and s.get("flex-direction") != "column":
            inner = max(self.px(n, "height", 0), self.px(n, "min-height", 0)) - p["top"] - p["bottom"]
            cy += self.row(n, kids, ix, cy, iw, link, tall=inner if s.get("align-items") == "center" else 0)
        elif display == "grid" and len(s.get("grid-template-columns", "").split()) > 1:
            cy += self.row(n, kids, ix, cy, iw, link, equal=len(s["grid-template-columns"].split()))
        else:
            run = []
            for c in kids + [None]:
                if c is not None and self.inline(c) and s.get("flex-direction") != "column":
                    run.append(c)
                    continue
                if run:
                    cy += self.flow(run, ix, cy, iw, link, s.get("text-align"))
                    run = []
                if c is not None:
                    cy += self.box(c, ix, cy, iw, link, fill_width=False)[0]
        if n.tag == "li":
            self.c.create_text(left - 14, top + p["top"], text="•", anchor="nw", font=self.font(s).font,
                               fill=color(s.get("color")) or "#222222")
        height = cy + p["bottom"] - top
        height = max(height, self.px(n, "min-height", width), self.px(n, "height", width) if not kids and "%" not in s.get("height", "") else 0)
        self.c.coords(rect, left, top, left + w, top + height)
        for side in SIDES:
            line = s.get(f"border-{side}", "")
            ink = color(line) or (color(s.get("border-color")) if line else None)
            if ink:
                a, b, d, e = left, top, left + w, top + height
                self.c.create_line(*{"top": (a, b, d, b), "bottom": (a, e, d, e),
                                     "left": (a, b, a, e), "right": (d, b, d, e)}[side], fill=ink)
        return m["top"] + height + m["bottom"], rect

    def float_all(self, width, top):
        for n in self.overlays:
            w = min(self.px(n, "width", width, width), width)
            right = self.px(n, "right", width, None)
            x = width - w - right if right is not None else 0
            self.box(n, x, top + self.px(n, "top", width), w)

    def row(self, n, kids, x, y, width, link, equal=0, tall=0):
        if not kids:
            return 0
        gap = self.px(n, "gap", width)
        if n.tag == "tr":
            need = [max(self.natural(k), 24) for k in kids]
            free, widths = width - gap * (len(kids) - 1), [0] * len(kids)
            # colunas estreitas ficam do seu tamanho; as largas dividem o resto
            for left, i in enumerate(sorted(range(len(kids)), key=need.__getitem__)):
                widths[i] = min(need[i], free / (len(kids) - left))
                free -= widths[i]
        elif equal:
            count = equal
            widths = [(width - gap * (count - 1)) / count] * len(kids)
        else:
            widths, flexible = [], []
            for i, k in enumerate(kids):
                st = k.style
                basis = None if k.tag == "#text" else self.px(k, "width", width, None)
                grows = k.tag != "#text" and st.get("flex", "").split(" ")[0] not in ("", "0", "none")
                if grows:
                    flexible.append(i)
                    widths.append(0)
                else:
                    widths.append(basis if basis is not None else min(self.natural(k), width))
            free = width - sum(widths) - gap * (len(kids) - 1)
            for i in flexible:
                widths[i] = max(free / len(flexible), 40)
            if free < 0 and not flexible:
                widths = [v * width / (sum(widths) + gap * (len(kids) - 1)) for v in widths]
            elif not flexible and n.style.get("justify-content") == "space-between" and len(kids) > 1:
                gap += free / (len(kids) - 1)
        cx, tallest, rects, spans, start = x, 0, [], [], y
        if n.style.get("justify-content") == "center":
            cx += max(width - sum(widths) - gap * (len(kids) - 1), 0) / 2
        for i, (k, w) in enumerate(zip(kids, widths)):
            first = self.c.create_line(0, 0, 0, 0, fill="")
            if k.tag == "#text":
                h = self.flow([k], cx, y, w + 4, link, None)
            else:
                h, rect = self.box(k, cx, y, w, link)
                rects.append(rect)
            spans.append((first, self.c.create_line(0, 0, 0, 0, fill=""), h))
            self.junk += spans[-1][:2]
            tallest = max(tallest, h)
            cx += w + gap
            if equal and (i + 1) % equal == 0 and i + 1 < len(kids):
                cx, y, tallest = x, y + tallest + gap, 0
        if n.style.get("align-items") == "center":
            tallest = max(tallest, tall)
            for first, last, h in spans:
                for item in range(first, last):
                    self.c.move(item, 0, (tallest - h) / 2)
        # colunas com fundo vao ate o fim da linha (barra lateral)
        if n.style.get("align-items") != "center" and not equal:
            for rect in rects:
                at = self.c.coords(rect) if rect else None
                if at:
                    self.c.coords(rect, at[0], at[1], at[2], max(at[3], y + tallest))
        return y - start + tallest

    def pre(self, n, x, y):
        def inner(c):
            if c.tag == "#text":
                return c.text
            return "" if self.hidden(c) or "code-label" in c.attrs.get("class", "") else "".join(map(inner, c.children))
        f, top = self.font(n.style), y
        for line in inner(n).expandtabs(4).strip("\n").split("\n"):
            self.c.create_text(x, y, text=line, font=f.font, anchor="nw", fill=color(n.style.get("color")) or "#222222")
            y += f.metrics("linespace") + 2
        return y - top
