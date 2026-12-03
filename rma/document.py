"""Small HTML tree for public, server-rendered pages; no browser/API dependency."""
from html.parser import HTMLParser
import json


class Node:
    def __init__(self, tag="root", attrs=(), parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs), parent
        self.children = []

    def text(self):
        return " ".join(c if isinstance(c, str) else c.text() for c in self.children
                        if isinstance(c, str) or c.tag not in {"script", "style"})

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()


class Document(HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
            "meta", "param", "source", "track", "wbr"}

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = self.current = Node()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in self.VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        node = self.current
        while node.parent is not None:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


def embedded(html):
    doc = Document(html)
    result = {"ng_state": None, "ld_json": [], "meta": {}, "raw_html": html}
    for node in doc.root.walk():
        a = node.attrs
        if node.tag == "script":
            raw = "".join(c for c in node.children if isinstance(c, str))
            try:
                value = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if a.get("type", "").lower() == "application/ld+json":
                result["ld_json"].append(value)
            elif a.get("id") in {"ng-state", "__NEXT_DATA__"}:
                result["ng_state"] = value
        elif node.tag == "title":
            result["meta"]["title"] = node.text().strip()
        elif node.tag == "meta" and a.get("name", a.get("property")):
            result["meta"][a.get("name", a.get("property"))] = a.get("content", "")
        elif node.tag == "link" and a.get("rel") == "canonical":
            result["meta"]["canonical"] = a.get("href", "")
    return result
