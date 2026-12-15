"""Roda o JavaScript de paginas locais. O site e servido num endereco virtual (sem servidor)."""
import json
import re
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

ORIGIN = "http://jb.local"
SCRIPT = re.compile(r"<script\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
STORAGE = Path.home() / ".local/share/jbrowser/storage.json"


class Page:
    def __init__(self, path, source, parse, node):
        import quickjs
        self.parse, self.node = parse, node
        path = Path(path).resolve()
        scripts = SCRIPT.findall(source)
        # raiz do site: a pasta onde os caminhos que comecam com "/" existem
        first = next((s for s in scripts if s.startswith("/")), None)
        self.root = next((d for d in path.parents if first and (d / first[1:]).is_file()), path.parent)
        url = f"{ORIGIN}/{path.relative_to(self.root).as_posix()}"
        self.ctx = quickjs.Context()
        for name, fn in (("__parse", lambda s: json.dumps(self.to_data(parse(s)))), ("__read", self.read),
                         ("__join", urljoin), ("__load", self.load_storage), ("__save", self.save_storage)):
            self.ctx.add_callable(name, fn)
        self.ctx.eval((Path(__file__).with_name("dom.js")).read_text())
        self.ctx.eval(f"__boot({json.dumps(url)}, {json.dumps(json.dumps(self.to_data(parse(source))))})")
        for src in scripts:
            result = json.loads(self.read(urljoin(url, src)))
            if result["ok"]:
                self.ctx.eval(result["body"])
        self.settle()

    def read(self, url):
        parts = urlsplit(url)
        path = (self.root / unquote(parts.path).lstrip("/")).resolve()
        ok = url.startswith(ORIGIN + "/") and path.is_relative_to(self.root) and path.is_file()
        return json.dumps({"ok": ok, "body": path.read_text(errors="replace") if ok else ""})

    def load_storage(self):
        try:
            return STORAGE.read_text()
        except OSError:
            return "{}"

    def save_storage(self, data):
        STORAGE.parent.mkdir(parents=True, exist_ok=True)
        STORAGE.write_text(data)

    def to_data(self, n):
        if n.tag == "#text":
            return {"x": n.text}
        return {"t": n.tag, "a": n.attrs, "c": [self.to_data(c) for c in n.children]}

    def to_node(self, d):
        if "x" in d:
            return self.node("#text", text=d["x"])
        n = self.node(d["t"], d["a"])
        n.nid = d["n"]
        n.children = [self.to_node(c) for c in d["c"]]
        return n

    def settle(self):
        for _ in range(500):
            while self.ctx.execute_pending_job():
                pass
            if not self.ctx.eval("__tick()"):
                break

    def tree(self):
        return self.to_node(json.loads(self.ctx.eval("__dump()")))

    def type(self, nid, value, key):
        self.ctx.eval(f"__type({int(nid)}, {json.dumps(value)}, {json.dumps(key)})")
        self.settle()

    def click(self, nid):
        href = self.ctx.eval(f"__click({int(nid)})")
        self.settle()
        return href
