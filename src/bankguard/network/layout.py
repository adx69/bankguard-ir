"""Deterministic column layout for small graphs, drawn as inline SVG by a template. No script, no library."""

from dataclasses import dataclass, field

KIND_LABEL = {"customer": "Customer", "device": "Device", "address": "Network address", "payee": "Payee"}


@dataclass
class Node:
    node_id: str
    kind: str  # customer, device, address, payee
    label: str
    focus: bool = False  # belongs to the incident or ring being viewed
    flags: list[str] = field(default_factory=list)
    href: str | None = None
    x: float = 0
    y: float = 0
    side: str = "start"  # where the label sits: end (left of node), middle (above), start (right)

    @property
    def title(self) -> str:
        extra = f" ({'; '.join(self.flags)})" if self.flags else ""
        return f"{KIND_LABEL.get(self.kind, self.kind)} {self.label}{extra}"


@dataclass
class Edge:
    a: str
    b: str
    style: str  # focus, context, alert
    note: str


@dataclass
class Drawing:
    nodes: list[Node]
    edges: list[tuple[Node, Node, Edge]]
    width: int
    height: int
    headings: list[tuple[float, str]]


def columns(cols: list[tuple[str, list[Node]]], edges: list[Edge], width: int = 900, gap: int = 60) -> Drawing:
    """Place each column top to bottom. Later columns are ordered by the mean row of their neighbours,
    which keeps most lines from crossing."""
    placed: dict[str, Node] = {}
    neighbours: dict[str, set[str]] = {}
    for e in edges:
        neighbours.setdefault(e.a, set()).add(e.b)
        neighbours.setdefault(e.b, set()).add(e.a)
    xs = [width * (i + 0.5) / len(cols) for i in range(len(cols))]
    sides = ["end", *["middle"] * (len(cols) - 2), "start"] if len(cols) > 1 else ["start"]
    for x, side, (_, nodes) in zip(xs, sides, cols, strict=True):
        def centre(n: Node) -> float:
            ys = [placed[m].y for m in neighbours.get(n.node_id, ()) if m in placed]
            return sum(ys) / len(ys) if ys else float("inf")

        ordered = sorted(nodes, key=lambda n: (centre(n), n.kind, n.label)) if placed else nodes
        for row, n in enumerate(ordered):
            n.x, n.y, n.side = x, 70 + row * gap, side
            placed[n.node_id] = n
    lines = [(placed[e.a], placed[e.b], e) for e in edges if e.a in placed and e.b in placed]
    tallest = max((len(nodes) for _, nodes in cols), default=1)
    return Drawing(list(placed.values()), lines, width, 70 + max(tallest, 1) * gap,
                   [(x, heading) for x, (heading, _) in zip(xs, cols, strict=True)])
