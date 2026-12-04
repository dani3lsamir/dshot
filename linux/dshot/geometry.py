"""Small rectangle type for selections, screens and repaint areas (logical or pixel units)."""

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Rect:
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @staticmethod
    def from_points(a: tuple[float, float], b: tuple[float, float]) -> "Rect":
        x0, x1 = sorted((a[0], b[0]))
        y0, y1 = sorted((a[1], b[1]))
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def is_empty(self) -> bool:
        return self.w <= 0 or self.h <= 0

    def contains(self, p: tuple[float, float]) -> bool:
        return not self.is_empty() and self.x <= p[0] <= self.right and self.y <= p[1] <= self.bottom

    def intersected(self, other: "Rect") -> "Rect":
        x0, y0 = max(self.x, other.x), max(self.y, other.y)
        x1, y1 = min(self.right, other.right), min(self.bottom, other.bottom)
        if x1 <= x0 or y1 <= y0:
            return Rect()
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def united(self, other: "Rect") -> "Rect":
        if self.is_empty():
            return other
        if other.is_empty():
            return self
        x0, y0 = min(self.x, other.x), min(self.y, other.y)
        x1, y1 = max(self.right, other.right), max(self.bottom, other.bottom)
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def adjusted(self, dx0: float, dy0: float, dx1: float, dy1: float) -> "Rect":
        return Rect(self.x + dx0, self.y + dy0, self.w - dx0 + dx1, self.h - dy0 + dy1)

    def aligned(self) -> "Rect":
        """Smallest whole-pixel rectangle covering this one."""
        x0, y0 = math.floor(self.x), math.floor(self.y)
        return Rect(x0, y0, math.ceil(self.right) - x0, math.ceil(self.bottom) - y0)

    def rounded(self) -> "Rect":
        return Rect(round(self.x), round(self.y), round(self.w), round(self.h))
