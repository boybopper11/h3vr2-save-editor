"""The Storage page drawn as the game's grid: one tile per stored item (with its wiki picture when
there is one), an outline that follows the mouse while placing or moving, and drag to move.

This widget only draws and reports the mouse; InventoryTab decides what fits and changes the
save. Rows are counted from the top of the drawing (row 0 is the top row); the save's rectMin y
counts from the bottom, which InventoryTab converts.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QSizePolicy, QToolTip, QWidget

MAX_CELL = 72
MIN_CELL = 16
LEFT, BOTTOM = 22, 16  # room for the save's own row and column numbers


@dataclass
class Tile:
    number: int  # its place in the tab's tile list
    top: int  # top row of the drawing
    col: int
    w: int
    h: int
    name: str
    item_id: str
    tip: str
    colour: QColor
    text: QColor
    kids: int = 0
    movable: bool = True

    def holds(self, row: int, col: int) -> bool:
        return self.top <= row < self.top + self.h and self.col <= col < self.col + self.w


class StorageGrid(QWidget):
    hovered = Signal(int, int)  # row, col under the mouse
    left = Signal()  # the mouse left the grid
    clicked = Signal(int, int)  # a click (no drag) on row, col
    drag_moved = Signal(int, int, int)  # tile number, top row, col where it would go
    dropped = Signal(int, int, int)  # tile number, top row, col where it was let go
    drag_cancelled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(160)
        self.cols = self.rows = 0
        self.tiles: list[Tile] = []
        self.selected: int | None = None  # tile number
        self.ghost: tuple[int, int, int, int, bool] | None = None  # top, col, w, h, fits
        self.placing = False  # clicks place instead of select, and nothing is dragged
        self.movable = True  # tiles may be dragged (False while read-only)
        self.picture = lambda item_id: None  # item id -> QPixmap or None
        self.grid_colour = QColor("#888888")
        self._press: tuple[QPoint, int, int, int] | None = None  # pos, tile, row offset, col offset
        self.dragging: int | None = None  # tile number being dragged

    # --- contents -----------------------------------------------------------------------------

    def set_page(self, cols: int, rows: int, tiles: list[Tile]) -> None:
        self.cols, self.rows, self.tiles = cols, rows, tiles
        self.selected = None
        self.ghost = None
        self._press = None
        self.dragging = None
        self.update()

    def set_ghost(self, top: int, col: int, w: int, h: int, fits: bool) -> None:
        self.ghost = (top, col, w, h, fits)
        self.update()

    def clear_ghost(self) -> None:
        if self.ghost is not None:
            self.ghost = None
            self.update()

    def select(self, number: int | None) -> None:
        self.selected = number
        self.update()

    def tile_at(self, row: int, col: int) -> Tile | None:
        for t in reversed(self.tiles):  # the one drawn last is on top
            if t.holds(row, col):
                return t
        return None

    def cancel_drag(self) -> None:
        if self.dragging is not None:
            self.dragging = None
            self._press = None
            self.clear_ghost()
            if not self.placing:
                self.unsetCursor()
            self.drag_cancelled.emit()

    # --- geometry -----------------------------------------------------------------------------

    def cell(self) -> int:
        if not self.cols or not self.rows:
            return 0
        c = min((self.width() - LEFT - 2) // self.cols, (self.height() - BOTTOM - 2) // self.rows)
        return max(MIN_CELL, min(MAX_CELL, c))

    def origin(self) -> QPoint:
        c = self.cell()
        x = LEFT + max(0, (self.width() - LEFT - c * self.cols) // 2)
        return QPoint(x, 1)

    def cell_rect(self, row: int, col: int, h: int = 1, w: int = 1) -> QRect:
        c, o = self.cell(), self.origin()
        return QRect(o.x() + col * c, o.y() + row * c, w * c, h * c)

    def cell_at(self, pos: QPoint) -> tuple[int, int] | None:
        c, o = self.cell(), self.origin()
        if not c:
            return None
        col, row = (pos.x() - o.x()) // c, (pos.y() - o.y()) // c
        return (row, col) if 0 <= row < self.rows and 0 <= col < self.cols else None

    # --- mouse --------------------------------------------------------------------------------

    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt name)
        self.setFocus()
        if e.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(e)
        at = self.cell_at(e.position().toPoint())
        tile = self.tile_at(*at) if at is not None and not self.placing else None
        if tile is not None and tile.movable and self.movable:
            self._press = (e.position().toPoint(), tile.number, at[0] - tile.top, at[1] - tile.col)
        else:
            self._press = None
        e.accept()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        pos = e.position().toPoint()
        at = self.cell_at(pos)
        if self._press is not None and self.dragging is None and (e.buttons() & Qt.MouseButton.LeftButton):
            if (pos - self._press[0]).manhattanLength() >= QApplication.startDragDistance():
                self.dragging = self._press[1]
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
        if self.dragging is not None:
            if at is not None:
                _, n, dr, dc = self._press
                self.drag_moved.emit(n, at[0] - dr, at[1] - dc)
            return
        if at is None:
            self.left.emit()
            return
        if not self.placing:
            tile = self.tile_at(*at)
            movable = tile is not None and tile.movable and self.movable
            self.setCursor(Qt.CursorShape.OpenHandCursor if movable else Qt.CursorShape.ArrowCursor)
        self.hovered.emit(*at)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return super().mouseReleaseEvent(e)
        at = self.cell_at(e.position().toPoint())
        if self.dragging is not None:
            _, n, dr, dc = self._press
            self.dragging = None
            self._press = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if at is not None:
                self.dropped.emit(n, at[0] - dr, at[1] - dc)
            else:
                self.clear_ghost()
                self.drag_cancelled.emit()
            return
        self._press = None
        if at is not None:
            self.clicked.emit(*at)

    def leaveEvent(self, e) -> None:  # noqa: N802
        if self.dragging is None:
            self.left.emit()
        super().leaveEvent(e)

    def event(self, e) -> bool:
        if e.type() == e.Type.ToolTip:
            at = self.cell_at(e.pos())
            tile = self.tile_at(*at) if at is not None else None
            if tile is not None and self.dragging is None:
                QToolTip.showText(e.globalPos(), tile.tip, self)
            else:
                QToolTip.hideText()
                e.ignore()
            return True
        return super().event(e)

    # --- drawing ------------------------------------------------------------------------------

    def paintEvent(self, _e) -> None:  # noqa: N802
        if not self.cols or not self.rows:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        c, o = self.cell(), self.origin()
        pal = self.palette()
        whole = QRect(o.x(), o.y(), c * self.cols, c * self.rows)
        p.fillRect(whole, pal.color(QPalette.ColorRole.Base))
        p.setPen(QPen(self.grid_colour, 1))
        for i in range(self.cols + 1):
            p.drawLine(o.x() + i * c, o.y(), o.x() + i * c, o.y() + self.rows * c)
        for i in range(self.rows + 1):
            p.drawLine(o.x(), o.y() + i * c, o.x() + self.cols * c, o.y() + i * c)
        # the save's own numbers: x left to right, y bottom to top
        small = QFont(self.font())
        small.setPointSizeF(max(6.0, small.pointSizeF() * .75))
        p.setFont(small)
        p.setPen(pal.color(QPalette.ColorRole.PlaceholderText))
        for r in range(self.rows):
            p.drawText(QRect(0, o.y() + r * c, LEFT - 4, c),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(self.rows - 1 - r))
        for col in range(self.cols):
            p.drawText(QRect(o.x() + col * c, o.y() + self.rows * c, c, BOTTOM),
                       Qt.AlignmentFlag.AlignCenter, str(col))
        p.setFont(self.font())
        for t in self.tiles:
            self._draw_tile(p, t, c)
        if self.ghost is not None:
            top, col, w, h, ok = self.ghost
            colour = QColor("#7fd18b") if ok else QColor("#ff6a50")
            r = QRectF(self.cell_rect(top, col, h, w)).adjusted(1.5, 1.5, -1.5, -1.5)
            fill = QColor(colour)
            fill.setAlpha(70)
            p.setBrush(fill)
            p.setPen(QPen(colour, 2, Qt.PenStyle.DashLine))
            p.drawRoundedRect(r, 3, 3)
        p.end()

    def _draw_tile(self, p: QPainter, t: Tile, c: int) -> None:
        r = QRectF(self.cell_rect(t.top, t.col, t.h, t.w)).adjusted(2, 2, -2, -2)
        dragged = t.number == self.dragging
        fill = QColor(t.colour)
        if dragged:
            fill.setAlpha(90)
        p.setBrush(fill)
        sel = t.number == self.selected
        p.setPen(QPen(self.palette().color(QPalette.ColorRole.Highlight), 2.5) if sel
                 else QPen(fill.darker(140), 1))
        p.drawRoundedRect(r, 4, 4)
        pix: QPixmap | None = self.picture(t.item_id) if t.item_id else None
        show_name = r.width() >= 58 and r.height() >= 30
        name_h = 15 if show_name else 0
        if pix is not None and not pix.isNull() and r.width() > 8 and r.height() > 8:
            room = r.adjusted(3, 3, -3, -3 - name_h)
            if room.height() < 8:
                room = r.adjusted(3, 3, -3, -3)
            scaled = pix.size().scaled(room.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRectF(0, 0, scaled.width(), scaled.height())
            target.moveCenter(room.center())
            if dragged:
                p.setOpacity(.4)
            p.drawPixmap(target.toRect(), pix)
            p.setOpacity(1)
            if show_name:
                p.setPen(t.text)
                p.drawText(r.adjusted(3, 0, -3, -2), Qt.AlignmentFlag.AlignHCenter
                           | Qt.AlignmentFlag.AlignBottom,
                           p.fontMetrics().elidedText(t.name, Qt.TextElideMode.ElideRight,
                                                      int(r.width()) - 6))
        else:
            p.setPen(t.text)
            p.drawText(r.adjusted(3, 2, -3, -2), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       t.name if r.width() >= 24 else "")
        if t.kids:
            badge = QRectF(r.right() - 22, r.top() + 2, 20, 14)
            p.setBrush(QColor(0, 0, 0, 140))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(badge, 6, 6)
            p.setPen(QColor("#ffffff"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"+{t.kids}")
