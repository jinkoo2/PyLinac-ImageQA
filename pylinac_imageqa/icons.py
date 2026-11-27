"""Drawn icons for the window, taskbar, and buttons."""

from __future__ import annotations

from PyQt5.QtCore import QPoint, QPointF, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygon


def app_pixmap(size: int) -> QPixmap:
    """Navy plate with a phantom ring. Readable at the title-bar size."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    margin = max(1, size // 16)
    painter.setBrush(QColor(31, 58, 95))
    painter.drawRoundedRect(
        margin,
        margin,
        size - 2 * margin,
        size - 2 * margin,
        max(2, size // 5),
        max(2, size // 5),
    )
    center = size / 2.0
    for radius, color in (
        (0.32, QColor(248, 250, 252)),
        (0.22, QColor(56, 189, 248)),
        (0.11, QColor(248, 250, 252)),
    ):
        painter.setBrush(color)
        painter.drawEllipse(QPointF(center, center), size * radius, size * radius)
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(app_pixmap(size))
    return icon


def button_icon(name: str, size: int = 18) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    _paint(painter, name, size)
    painter.end()
    return QIcon(pixmap)


def set_button_icon(button, name: str, size: int = 18) -> None:
    button.setIcon(button_icon(name, size))
    button.setIconSize(QSize(size, size))


def _paint(painter: QPainter, name: str, size: int) -> None:
    ink = QColor(31, 58, 95)
    painter.setPen(QPen(ink, max(1.2, size / 14.0)))
    painter.setBrush(ink)
    if name == "import":
        painter.setBrush(QColor(37, 99, 235))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(3, 2, size - 6, max(5, size // 3), 2, 2)
        painter.drawPolygon(
            QPolygon(
                [
                    QPoint(size // 2, size - 2),
                    QPoint(4, size // 3 + 1),
                    QPoint(size - 4, size // 3 + 1),
                ]
            )
        )
    elif name == "folder":
        painter.setBrush(QColor(232, 176, 54))
        painter.setPen(QPen(QColor(166, 117, 20), 1.2))
        painter.drawRoundedRect(2, 7, size - 4, size - 10, 2, 2)
        painter.drawRoundedRect(2, 4, max(7, size // 3), 5, 2, 2)
    elif name == "settings":
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(71, 85, 105))
        center = size / 2.0
        for step in range(6):
            painter.save()
            painter.translate(center, center)
            painter.rotate(step * 60)
            painter.drawRoundedRect(-2, int(-size * 0.46), 4, int(size * 0.28), 1, 1)
            painter.restore()
        painter.drawEllipse(QPointF(center, center), size * 0.28, size * 0.28)
        painter.setBrush(QColor(243, 244, 246))
        painter.drawEllipse(QPointF(center, center), size * 0.12, size * 0.12)
    elif name == "help":
        painter.setBrush(QColor(37, 99, 235))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(1, 1, size - 2, size - 2)
        painter.setPen(QColor(255, 255, 255))
        font = QFont("Segoe UI")
        font.setPixelSize(max(8, int(size * 0.72)))
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(0, 0, size, size, Qt.AlignCenter, "?")
    elif name == "run":
        painter.setBrush(QColor(22, 163, 74))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon(
            QPolygon([QPoint(5, 3), QPoint(size - 3, size // 2), QPoint(5, size - 3)])
        )
    elif name == "docuforms":
        painter.setBrush(QColor(248, 250, 252))
        painter.setPen(QPen(ink, 1.3))
        painter.drawRoundedRect(3, 2, size - 8, size - 4, 2, 2)
        painter.setPen(QPen(QColor(37, 99, 235), 1.6))
        painter.drawLine(size - 6, size - 3, size - 2, size // 2)
        painter.drawLine(size - 2, size // 2, size - 7, size // 2)
        painter.drawLine(size - 2, size // 2, size - 2, size - 7)
    elif name == "report":
        painter.setBrush(QColor(248, 250, 252))
        painter.setPen(QPen(ink, 1.3))
        painter.drawRoundedRect(4, 2, size - 8, size - 4, 2, 2)
        painter.drawLine(7, 7, size - 6, 7)
        painter.drawLine(7, size // 2, size - 6, size // 2)
        painter.drawLine(7, size - 6, size - 8, size - 6)
    elif name == "view":
        painter.setBrush(QColor(248, 250, 252))
        painter.setPen(QPen(ink, 1.3))
        painter.drawRoundedRect(2, 4, size - 4, size - 8, 2, 2)
        painter.setBrush(QColor(56, 189, 248))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(size / 2.0, size / 2.0), size * 0.16, size * 0.16)
    elif name == "tags":
        painter.setBrush(QColor(248, 250, 252))
        painter.setPen(QPen(ink, 1.3))
        painter.drawRoundedRect(2, 3, size - 7, size - 6, 2, 2)
        painter.setPen(QPen(ink, 1.2))
        painter.drawLine(5, 7, size - 8, 7)
        painter.drawLine(5, size // 2, size - 8, size // 2)
        painter.drawLine(5, size - 6, size - 9, size - 6)
        painter.setBrush(QColor(37, 99, 235))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(size - 4, size - 5), 3.2, 3.2)
    elif name == "moments":
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(37, 99, 235))
        for row in range(3):
            for column in range(3):
                painter.drawEllipse(QPointF(4 + column * (size / 3.2), 4 + row * (size / 3.2)), 1.7, 1.7)
    elif name == "auto":
        painter.setPen(QPen(ink, 1.3))
        painter.setBrush(QColor(248, 250, 252))
        painter.drawEllipse(2, 2, size - 4, size - 4)
        painter.setBrush(ink)
        painter.drawChord(2, 2, size - 4, size - 4, 90 * 16, 180 * 16)
    elif name == "parse":
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(37, 99, 235), 1.8))
        painter.drawEllipse(2, 2, size - 8, size - 8)
        painter.drawLine(size - 7, size - 7, size - 2, size - 2)
    elif name == "empty":
        painter.setBrush(QColor(248, 250, 252))
        painter.setPen(QPen(QColor(185, 28, 28), 1.3))
        painter.drawRoundedRect(4, 5, size - 8, size - 8, 2, 2)
        painter.drawLine(7, 4, size - 7, 4)
        painter.drawLine(7, 8, size - 7, size - 6)
        painter.drawLine(size - 7, 8, 7, size - 6)
    elif name == "user":
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(31, 58, 95))
        painter.drawEllipse(QPointF(size / 2, size * 0.36), size * 0.22, size * 0.22)
        painter.drawChord(2, int(size * 0.48), size - 4, size, 0, 180 * 16)
    elif name == "add":
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(22, 163, 74))
        painter.drawEllipse(1, 1, size - 2, size - 2)
        painter.setPen(QPen(Qt.white, 1.8))
        mid = size // 2
        painter.drawLine(mid, 4, mid, size - 4)
        painter.drawLine(4, mid, size - 4, mid)
    elif name == "remove":
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(185, 28, 28))
        painter.drawEllipse(1, 1, size - 2, size - 2)
        painter.setPen(QPen(Qt.white, 1.8))
        mid = size // 2
        painter.drawLine(4, mid, size - 4, mid)
