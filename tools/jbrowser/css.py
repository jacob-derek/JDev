"""CSS do JBrowser: leitura das regras, cascata e medidas."""
import re

INHERIT = ("color", "font-family", "font-size", "font-weight", "font-style", "line-height",
           "text-align", "text-transform", "white-space")
DEFAULT = """
head,script,style,meta,link,title,template,noscript,svg,select,textarea,input[type=hidden],input[type=range],input[type=checkbox],input[type=radio],[hidden]{display:none}
html,body,div,p,h1,h2,h3,h4,h5,h6,ul,ol,li,pre,blockquote,section,article,header,footer,nav,main,aside,
hr,table,thead,tbody,tr,details,summary,label,figure,form{display:block}
tr{display:flex} td,th{display:block;padding:4px 6px} button{display:inline-block}
body{margin:8px} p,ul,ol,pre,table{margin:10px 0} ul,ol{padding-left:24px} blockquote{padding-left:16px}
h1{font-size:30px;font-weight:700;margin:16px 0} h2{font-size:24px;font-weight:700;margin:14px 0}
h3{font-size:19px;font-weight:700;margin:12px 0} h4{font-weight:700} small{font-size:12px}
b,strong,th{font-weight:700} i,em{font-style:italic} code,pre,kbd{font-family:monospace}
pre{white-space:pre} a{color:#1d5c8f} hr{border-top:1px solid #999;margin:12px 0}
"""
COMPOUND = re.compile(r"\[[^\]]*\]|:[\w-]+|[#.]?[\w-]+|\*")


def blocks(text):
    depth, start, head = 0, 0, ""
    for m in re.finditer(r"[{}]", text):
        if m[0] == "{":
            if depth == 0:
                head, start = text[start:m.start()].split(";")[-1].strip(), m.end()
            depth += 1
        elif depth:
            depth -= 1
            if depth == 0:
                yield head, text[start:m.start()]
                start = m.end()


def sides(name, value):
    v = re.findall(r"(?:[\w-]+\((?:[^()]|\([^()]*\))*\)|\S)+", value)
    if not v:
        return {}
    t, r, b, left = v[0], v[1 % len(v)], v[2 % len(v)], v[3] if len(v) > 3 else v[1 % len(v)]
    return {f"{name}-top": t, f"{name}-right": r, f"{name}-bottom": b, f"{name}-left": left}


def declarations(body):
    out = {}
    for item in body.split(";"):
        key, _, value = item.partition(":")
        key, value = key.strip(), value.strip()
        if not value:
            continue
        important = "!important" in value
        value = value.replace("!important", "").strip()
        new = {key: value}
        if key in ("margin", "padding"):
            new = sides(key, value)
        elif key in ("margin-inline", "padding-inline"):
            base = key.split("-")[0]
            new = {f"{base}-left": value.split()[0], f"{base}-right": value.split()[-1]}
        elif key == "background":
            new = {"background-color": value}
        elif key == "border":
            new = {f"border-{s}": value for s in ("top", "right", "bottom", "left")}
        elif key == "font" and value != "inherit":
            m = re.match(r"(.*?)((?:clamp\([^)]*\)|[\d.]+(?:px|em|rem)))(?:\s*/\s*([\d.]+\w*))?\s+(.*)", value)
            if m:
                new = {"font-size": m[2], "font-family": m[4]}
                weight = re.search(r"\b[1-9]00\b", m[1])
                if weight:
                    new["font-weight"] = weight[0]
                if m[3]:
                    new["line-height"] = m[3]
        for k, v in new.items():
            out[k] = (v, important)
    return out


def parse(text, width, rules=None):
    rules = [] if rules is None else rules
    for head, body in blocks(re.sub(r"/\*.*?\*/", "", text, flags=re.S)):
        if head.startswith("@media"):
            limits = re.findall(r"(min|max)-width:\s*(\d+)px", head)
            if limits and "orientation" not in head and all(
                    width >= int(n) if k == "min" else width <= int(n) for k, n in limits):
                parse(body, width, rules)
            continue
        if head.startswith("@"):
            continue
        decl = declarations(body)
        for selector in head.split(","):
            selector = selector.strip().replace(":root", "html")
            if "::" in selector or re.search(r":(?!first-child|last-child|empty)[a-z-]+", re.sub(r"\[[^\]]*\]", "", selector)):
                continue
            parts = re.sub(r"\s*([>+])\s*", r" \1 ", selector).split()
            if not parts:
                continue
            chain, comb = [], " "
            for part in parts:
                if part in (">", "+"):
                    comb = part
                else:
                    chain.append((comb, COMPOUND.findall(part)))
                    comb = " "
            flat = [p for _, c in chain for p in c]
            spec = (sum(p[0] == "#" for p in flat), sum(p[0] in ".[:" for p in flat),
                    sum(p[0].isalpha() for p in flat))
            rules.append((chain, spec, len(rules), decl))
    return rules


def simple(node, compound):
    for p in compound:
        if p[0] == ".":
            ok = p[1:] in node.attrs.get("class", "").split()
        elif p[0] == "#":
            ok = node.attrs.get("id") == p[1:]
        elif p[0] == "[":
            k, eq, v = p[1:-1].partition("=")
            ok = k in node.attrs and (not eq or node.attrs[k] == v.strip("\"'"))
        elif p == ":empty":
            ok = not node.children
        elif p[0] == ":":
            sib = [c for c in node.parent.children if c.tag != "#text"] if node.parent else [node]
            ok = sib[0 if p == ":first-child" else -1] is node
        else:
            ok = p == "*" or node.tag == p
        if not ok:
            return False
    return True


def matches(node, chain, i):
    if not node or not simple(node, chain[i][1]):
        return False
    if i == 0:
        return True
    comb = chain[i][0]
    if comb == ">":
        return matches(node.parent, chain, i - 1)
    if comb == "+":
        sib = [c for c in node.parent.children if c.tag != "#text"]
        at = next(n for n, c in enumerate(sib) if c is node)
        return at > 0 and matches(sib[at - 1], chain, i - 1)
    up = node.parent
    while up:
        if matches(up, chain, i - 1):
            return True
        up = up.parent
    return False


def resolve(value, variables):
    for _ in range(5):
        value = re.sub(r"var\((--[\w-]+)(?:,([^()]*))?\)", lambda m: variables.get(m[1], m[2] or ""), value)
    return value


def length(value, em, base, default=None):
    if not value:
        return default
    unit = {"px": 1, "em": em, "rem": 16, "vw": 12, "vh": 7.5, "svh": 7.5, "%": base / 100, "ch": em / 2}
    expr = re.sub(r"(\d*\.?\d+)(px|rem|em|vw|svh|vh|ch|%)", lambda m: str(float(m[1]) * unit[m[2]]), value)
    expr = expr.replace("calc", "").replace("clamp(", "_c(")
    if "**" in expr or not re.fullmatch(r"(?:_c|min|max|[\d.+\-*/(), ])+", expr):
        return default
    try:
        env = {"__builtins__": {}, "min": min, "max": max, "_c": lambda a, b, c: max(a, min(b, c))}
        return float(eval(expr, env))
    except Exception:
        return default


def color(value):
    if not value:
        return None
    m = re.search(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", value)
    if m and "color-mix" not in value and "rgb" not in value:
        return m[0] if len(m[0]) == 7 else "#" + "".join(c * 2 for c in m[0][1:])
    return None


def index(rules):
    table = {}
    for rule in rules:
        last = rule[0][-1][1]
        key = next((p for p in last if p[0] == "#"), None) or next((p for p in last if p[0] == "."), None) \
            or next((p for p in last if p[0].isalpha()), "*")
        table.setdefault(key, []).append(rule)
    return table


def apply(node, table, parent=None, variables=None):
    node.parent = parent
    inherited = {k: v for k, v in parent.style.items() if k in INHERIT} if parent else {
        "color": "#222222", "font-size": 16.0, "font-family": "serif"}
    if node.tag == "#text":
        node.style = inherited
        return
    keys = ["*", node.tag, "#" + node.attrs.get("id", "")] + ["." + c for c in set(node.attrs.get("class", "").split())]
    found = [(decl, (spec, order)) for k in keys for chain, spec, order, decl in table.get(k, ())
             if matches(node, chain, len(chain) - 1)]
    merged = {}
    for decl, _rank in sorted(found, key=lambda f: f[1]):
        for k, (v, important) in decl.items():
            if important or not merged.get(k, ("", False))[1]:
                merged[k] = (v, important)
    merged.update(declarations(node.attrs.get("style", "")))
    variables = dict(variables or {})
    variables.update({k: v for k, (v, _) in merged.items() if k.startswith("--")})
    style = dict(inherited)
    for k, (v, _) in merged.items():
        v = resolve(v, variables)
        if v != "inherit" and not k.startswith("--"):
            style[k] = v
    old = inherited["font-size"]
    if isinstance(style["font-size"], str):
        style["font-size"] = length(style["font-size"], old, old, old)
    node.style = style
    for child in node.children:
        apply(child, table, node, variables)
