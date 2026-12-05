"""Toolbar icons, drawn in code so there are no image files to manage.

Every icon is painted on a 64 x 64 canvas and scaled by Qt. 3D icons use a
small isometric projection with Z up, X towards the lower left and Y towards
the lower right, the same as the default 3D view.
"""

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

SIZE = 64
BLUE = QColor("#1f6fb5")
LIGHT = QColor("#9cc9ea")
GREY = QColor("#5b6670")
GREEN = QColor("#2a9d8f")
ORANGE = QColor("#e4572e")
FILL = QColor(31, 111, 181, 60)

_C, _S = math.cos(math.radians(30)), math.sin(math.radians(30))


def iso(x, y, z, scale=22.0, cx=32.0, cy=36.0):
    """3D point (unit box coordinates) to icon pixels."""
    return QPointF(cx + (y - x) * _C * scale, cy + (x + y) * _S * scale - z * scale)


def _pen(color, width=3.0, dash=False):
    pen = QPen(color, width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    if dash:
        pen.setDashPattern([2.0, 1.6])
    return pen


def _poly(points, **kw):
    return QPolygonF([iso(*p, **kw) for p in points])


def _text(p, text, rect, color=BLUE, size=17, bold=True):
    font = QFont()
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(color)
    p.drawText(QRectF(*rect), Qt.AlignCenter, text)


def _arrow_head(p, tip, direction, color, size=8.0):
    """Filled triangle at `tip` pointing along `direction` (dx, dy)."""
    dx, dy = direction
    n = math.hypot(dx, dy) or 1.0
    dx, dy = dx / n, dy / n
    left = QPointF(tip.x() - dx * size - dy * size * 0.6, tip.y() - dy * size + dx * size * 0.6)
    right = QPointF(tip.x() - dx * size + dy * size * 0.6, tip.y() - dy * size - dx * size * 0.6)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPolygon(QPolygonF([tip, left, right]))
    p.setBrush(Qt.NoBrush)


# ------------------------------------------------------------- painters
def _grid_lines(p):
    """Plan grid with A / 1 bubbles: the grid lines mode."""
    p.setPen(_pen(GREY, 2.2, dash=True))
    for v in (22, 36, 50):
        p.drawLine(QPointF(v, 14), QPointF(v, 58))
        p.drawLine(QPointF(14, v), QPointF(58, v))
    p.setPen(_pen(BLUE, 2.2))
    p.setBrush(QColor("white"))
    for c in (QPointF(22, 8), QPointF(8, 50)):
        p.drawEllipse(c, 6.5, 6.5)
    p.setBrush(Qt.NoBrush)
    _text(p, "A", (15.5, 1.5, 13, 13), size=10)
    _text(p, "1", (1.5, 43.5, 13, 13), size=10)


def _plane(p, plane, dashed=True, fill=FILL, **kw):
    """One wall of the grid box, with a dashed grid on it."""
    corners = {"xy": [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
               "yz": [(0, 0, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1)],
               "zx": [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)]}[plane]
    p.setPen(Qt.NoPen)
    p.setBrush(fill)
    p.drawPolygon(_poly(corners, **kw))
    p.setBrush(Qt.NoBrush)
    a, b = [k for k in range(3) if "xyz"[k] in plane]
    p.setPen(_pen(LIGHT if dashed else BLUE, 2.0, dash=dashed))
    for t in (1 / 3, 2 / 3, 1.0):
        for along, across in ((a, b), (b, a)):
            s, e = [0.0] * 3, [0.0] * 3
            s[across] = e[across] = t
            e[along] = 1.0
            p.drawLine(iso(*s, **kw), iso(*e, **kw))


def _axes(p, length=1.25, **kw):
    p.setPen(_pen(BLUE, 3.0))
    origin = iso(0, 0, 0, **kw)
    for end in ((length, 0, 0), (0, length, 0), (0, 0, length)):
        tip = iso(*end, **kw)
        p.setPen(_pen(BLUE, 3.0))
        p.drawLine(origin, tip)
        _arrow_head(p, tip, (tip.x() - origin.x(), tip.y() - origin.y()), BLUE, 6.0)


def _grid_box(p):
    for plane in ("xy", "yz", "zx"):
        _plane(p, plane)
    _axes(p)


def _grid_plane(plane):
    def paint(p):
        big = dict(scale=25, cx=32, cy=35)
        _plane(p, plane, fill=QColor(31, 111, 181, 110), **big)
        _axes(p, length=1.12, **big)
        _text(p, plane.upper(), (36, 0, 28, 16), size=13)
    return paint


CUBE = dict(scale=17, cx=32, cy=26)  # view icons: cube above its label


def _cube(p, face=None):
    """Wireframe cube; `face` ("xy", "yz", "zx") is filled to show the view."""
    v = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    if face:
        axis = {"xy": 2, "yz": 0, "zx": 1}[face]
        quad = [c for c in v if c[axis] == 1]   # the visible face the camera looks at
        # order the four corners around the face
        a, b = [k for k in range(3) if k != axis]
        quad.sort(key=lambda c: math.atan2(c[b] - 0.5, c[a] - 0.5))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(31, 111, 181, 140))
        p.drawPolygon(_poly(quad, **CUBE))
        p.setBrush(Qt.NoBrush)
    p.setPen(_pen(GREY, 2.4))
    for i, c1 in enumerate(v):
        for c2 in v[i + 1:]:
            if sum(abs(c1[k] - c2[k]) for k in range(3)) == 1:
                p.drawLine(iso(*c1, **CUBE), iso(*c2, **CUBE))


def _view(face):
    def paint(p):
        _cube(p, face)
        if face:
            _text(p, face.upper(), (0, 47, 64, 17), color=BLUE, size=15)
        else:
            _text(p, "3D", (0, 47, 64, 17), color=BLUE, size=15)
    return paint


def _orbit(p, cx, cy, rx, ry, color=ORANGE, start=200, span=300):
    """Elliptical arc with an arrowhead: rotation."""
    rect = QRectF(cx - rx, cy - ry, 2 * rx, 2 * ry)
    path = QPainterPath()
    path.arcMoveTo(rect, start)
    path.arcTo(rect, start, span)
    p.setPen(_pen(color, 3.2))
    p.drawPath(path)
    end = math.radians(start + span)
    tip = QPointF(cx + rx * math.cos(end), cy - ry * math.sin(end))
    # tangent of the ellipse, in the direction of travel (counter-clockwise)
    _arrow_head(p, tip, (-rx * math.sin(end), -ry * math.cos(end)), color, 8.0)


def _rotate_free(p):
    _orbit(p, 32, 32, 22, 9, start=200, span=290)
    _orbit(p, 32, 32, 9, 22, start=110, span=290)


def _rotate_turntable(p):
    p.setPen(_pen(BLUE, 3.0))
    p.drawLine(QPointF(32, 58), QPointF(32, 10))
    _arrow_head(p, QPointF(32, 6), (0, -1), BLUE, 7.0)
    _orbit(p, 32, 40, 24, 9, start=200, span=300)
    _text(p, "Z", (38, 2, 22, 20), size=15)


def _rotate_axis(axis):
    def paint(p):
        # axis drawn along its direction in the isometric view
        d = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[axis]
        a = iso(*[-0.9 * v for v in d], cx=32, cy=34)
        b = iso(*[0.9 * v for v in d], cx=32, cy=34)
        p.setPen(_pen(BLUE, 3.0))
        p.drawLine(a, b)
        _arrow_head(p, b, (b.x() - a.x(), b.y() - a.y()), BLUE, 7.0)
        if axis == "z":
            _orbit(p, 32, 34, 20, 8, start=200, span=300)
        else:
            # ellipse perpendicular to the axis direction on screen
            angle = math.degrees(math.atan2(b.y() - a.y(), b.x() - a.x()))
            p.save()
            p.translate(32, 34)
            p.rotate(angle)
            _orbit(p, 0, 0, 8, 20, start=110, span=300)
            p.restore()
        _text(p, axis.upper(), (40, 40, 22, 22), size=16)
    return paint


def _grid_data(p):
    """A small table: Grid data."""
    p.setPen(_pen(GREY, 2.4))
    p.setBrush(QColor("white"))
    p.drawRect(QRectF(8, 10, 48, 44))
    p.setBrush(FILL)
    p.drawRect(QRectF(8, 10, 48, 11))
    p.setBrush(Qt.NoBrush)
    for y in (32, 43):
        p.drawLine(QPointF(8, y), QPointF(56, y))
    p.drawLine(QPointF(26, 10), QPointF(26, 54))


def _draw_nodes(p):
    """Grid point with a node being added."""
    p.setPen(_pen(GREY, 2.0, dash=True))
    for v in (18, 46):
        p.drawLine(QPointF(v, 6), QPointF(v, 58))
        p.drawLine(QPointF(6, v), QPointF(58, v))
    p.setPen(Qt.NoPen)
    p.setBrush(GREEN)
    for x, y in ((18, 18), (46, 18), (18, 46)):
        p.drawEllipse(QPointF(x, y), 4.5, 4.5)
    p.setBrush(QColor("#222222"))
    p.drawEllipse(QPointF(46, 46), 7, 7)
    p.setPen(_pen(ORANGE, 3.4))
    p.drawLine(QPointF(46, 28), QPointF(46, 36))
    p.drawLine(QPointF(42, 32), QPointF(50, 32))


def _fill_grid(p):
    """Every grid point gets a node."""
    p.setPen(_pen(GREY, 2.0, dash=True))
    for v in (14, 32, 50):
        p.drawLine(QPointF(v, 6), QPointF(v, 58))
        p.drawLine(QPointF(6, v), QPointF(58, v))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#222222"))
    for x in (14, 32, 50):
        for y in (14, 32, 50):
            p.drawEllipse(QPointF(x, y), 5, 5)


def _two_views(p):
    """Two windows side by side: plan grid on the left, 3D cube on the right."""
    p.setPen(_pen(GREY, 2.4))
    p.setBrush(QColor("white"))
    p.drawRect(QRectF(3, 12, 28, 40))
    p.drawRect(QRectF(33, 12, 28, 40))
    p.setBrush(Qt.NoBrush)
    p.setPen(_pen(LIGHT, 1.8, dash=True))
    for v in (21, 32, 43):
        p.drawLine(QPointF(7, v), QPointF(27, v))
    for v in (10, 17, 24):
        p.drawLine(QPointF(v, 16), QPointF(v, 48))
    small = dict(scale=10, cx=47, cy=34)
    v = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    p.setPen(_pen(BLUE, 2.0))
    for i, c1 in enumerate(v):
        for c2 in v[i + 1:]:
            if sum(abs(c1[k] - c2[k]) for k in range(3)) == 1:
                p.drawLine(iso(*c1, **small), iso(*c2, **small))


def _plan_mode(p):
    """Plan: a floor seen from above, with grid bubbles."""
    p.setPen(_pen(GREY, 2.0, dash=True))
    for v in (16, 32, 48):
        p.drawLine(QPointF(v, 8), QPointF(v, 56))
        p.drawLine(QPointF(8, v), QPointF(56, v))
    p.setPen(_pen(QColor("#4a6fa5"), 4.0))
    p.drawRect(QRectF(16, 16, 32, 32))
    p.drawLine(QPointF(32, 16), QPointF(32, 48))
    p.drawLine(QPointF(16, 32), QPointF(48, 32))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#222222"))
    for x in (16, 32, 48):
        for y in (16, 32, 48):
            p.drawEllipse(QPointF(x, y), 3.2, 3.2)


def _elevation_mode(p):
    """Elevation: a two-storey frame seen from the side, on supports."""
    p.setPen(_pen(GREY, 2.0, dash=True))
    for y in (14, 32):
        p.drawLine(QPointF(4, y), QPointF(60, y))
    p.setPen(_pen(QColor("#4a6fa5"), 4.0))
    for x in (12, 32, 52):
        p.drawLine(QPointF(x, 50), QPointF(x, 14))
    for y in (14, 32):
        p.drawLine(QPointF(12, y), QPointF(52, y))
    p.setPen(Qt.NoPen)
    p.setBrush(GREEN)
    for x in (12, 32, 52):
        p.drawRect(QRectF(x - 5, 50, 10, 8))


def _swap(p):
    """Two arrows: switch between plan and elevation."""
    p.setPen(_pen(BLUE, 4.0))
    p.drawLine(QPointF(10, 22), QPointF(50, 22))
    _arrow_head(p, QPointF(56, 22), (1, 0), BLUE, 11)
    p.setPen(_pen(BLUE, 4.0))
    p.drawLine(QPointF(54, 42), QPointF(14, 42))
    _arrow_head(p, QPointF(8, 42), (-1, 0), BLUE, 11)


MEMBER = QColor("#4a6fa5")


def _pencil(p, x, y):
    """Small orange pencil (tip at x, y): a drawing tool."""
    p.save()
    p.translate(x, y)
    p.rotate(-45)
    p.setPen(Qt.NoPen)
    p.setBrush(ORANGE)
    p.drawRect(QRectF(4, -3.5, 16, 7))
    p.setBrush(QColor("#f6c89f"))
    p.drawPolygon(QPolygonF([QPointF(0, 0), QPointF(4.5, -3.5), QPointF(4.5, 3.5)]))
    p.setBrush(QColor("#5b6670"))
    p.drawRect(QRectF(20, -3.5, 3, 7))
    p.restore()
    p.setBrush(Qt.NoBrush)


def _draw_beam(p):
    """A beam spanning between two column tops, being drawn."""
    p.setPen(_pen(GREY, 1.8, dash=True))
    for x in (10, 46):
        p.drawLine(QPointF(x, 6), QPointF(x, 58))
    p.setPen(_pen(QColor(74, 111, 165, 110), 4.0))
    for x in (10, 46):
        p.drawLine(QPointF(x, 30), QPointF(x, 58))
    p.setPen(_pen(MEMBER, 6.5))
    p.drawLine(QPointF(10, 30), QPointF(46, 30))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#222222"))
    for x in (10, 46):
        p.drawEllipse(QPointF(x, 30), 4.5, 4.5)
    _pencil(p, 46, 30)


def _draw_column(p):
    """A column standing on a support, being drawn."""
    p.setPen(_pen(GREY, 1.8, dash=True))
    p.drawLine(QPointF(4, 12), QPointF(60, 12))
    p.drawLine(QPointF(4, 50), QPointF(60, 50))
    p.setPen(_pen(MEMBER, 7.0))
    p.drawLine(QPointF(24, 12), QPointF(24, 50))
    p.setPen(Qt.NoPen)
    p.setBrush(GREEN)
    p.drawRect(QRectF(16, 50, 16, 9))
    p.setBrush(QColor("#222222"))
    p.drawEllipse(QPointF(24, 12), 4.5, 4.5)
    _pencil(p, 24, 12)


PAINTERS = {
    # grid modes
    "grid:grid": _grid_lines,
    "grid:box": _grid_box,
    "grid:xy": _grid_plane("xy"),
    "grid:yz": _grid_plane("yz"),
    "grid:zx": _grid_plane("zx"),
    # views
    "view:xy": _view("xy"),
    "view:yz": _view("yz"),
    "view:zx": _view("zx"),
    "view:3d": _view(None),
    "view:two": _two_views,
    "mode:3d": _view(None),
    "mode:plan": _plan_mode,
    "mode:elevation": _elevation_mode,
    "mode:swap": _swap,
    # rotation locks
    "rotate:None": _rotate_free,
    "rotate:turntable": _rotate_turntable,
    "rotate:x": _rotate_axis("x"),
    "rotate:y": _rotate_axis("y"),
    "rotate:z": _rotate_axis("z"),
    # grid tools
    "tool:grid_data": _grid_data,
    "tool:draw_nodes": _draw_nodes,
    "tool:fill_grid": _fill_grid,
    "tool:draw_beam": _draw_beam,
    "tool:draw_column": _draw_column,
}


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    """QIcon for a name in PAINTERS (e.g. "grid:box", "rotate:z"); empty if unknown."""
    painter_fn = PAINTERS.get(name)
    if painter_fn is None:
        return QIcon()
    result = QIcon()
    for px in (16, 24, 32, 48, 64):
        pixmap = QPixmap(px, px)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(px / SIZE, px / SIZE)
        painter_fn(p)
        p.end()
        result.addPixmap(pixmap)
    return result
