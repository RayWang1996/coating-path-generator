#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
硅脂涂敷路径生成器 GUI 版 v2.0 - 任意区域支持
Silicone Grease Coating Path Generator - Arbitrary Region Edition

功能：
- 图像描边定义任意区域边界
- 顶点坐标表格精确微调
- 圆形螺钉孔参数化避让
- 实时路径预览与覆盖率统计
- 一键生成汇川6轴机械臂程序

打包命令：
    pyinstaller --onefile --noconsole --name CoatingPathGenerator main_gui_v2.py
"""

import sys
import math
import os
import csv
from dataclasses import dataclass, field
from typing import List, Tuple, Optional
from enum import Enum

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QComboBox, QPushButton, QGroupBox,
    QFormLayout, QSpinBox, QDoubleSpinBox, QTableWidget, QTableWidgetItem,
    QFileDialog, QMessageBox, QSplitter, QFrame, QScrollArea,
    QHeaderView, QTabWidget, QTextEdit, QCheckBox, QProgressBar,
    QGraphicsView, QGraphicsScene, QGraphicsPixmapItem, QGraphicsEllipseItem,
    QGraphicsLineItem, QGraphicsPolygonItem, QGraphicsPathItem,
    QGraphicsItem, QGraphicsRectItem, QGraphicsTextItem,
    QInputDialog, QDialog, QDialogButtonBox, QSlider,
    QSplitter, QStatusBar, QToolBar, QAction, QMenu, QMenuBar,
    QPlainTextEdit, QCompleter, QStyledItemDelegate
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QPointF, QRectF, QLineF
from PyQt5.QtGui import (
    QFont, QIcon, QPalette, QColor, QPixmap, QImage, QPainter, QPen,
    QBrush, QPolygonF, QPainterPath, QTransform, QCursor, QKeyEvent,
    QWheelEvent, QMouseEvent, QPolygon, QLinearGradient
)

import matplotlib
matplotlib.use('Qt5Agg')
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.figure import Figure
import matplotlib.patches as patches
from matplotlib.patches import Circle, Polygon

import numpy as np


# ==================== 枚举定义 ====================

class PathPattern(Enum):
    SNAKE = "snake"
    SPIRAL = "spiral"
    HYBRID = "hybrid"

    @classmethod
    def choices(cls):
        return {
            cls.SNAKE: "平行线填充 (Zigzag)",
            cls.SPIRAL: "回型填充 (Spiral)",
            cls.HYBRID: "混合填充 (外圈回型+内圈平行线)"
        }

class AvoidStrategy(Enum):
    SKIP = "skip"
    DETOUR = "detour"
    OFFSET = "offset"

    @classmethod
    def choices(cls):
        return {
            cls.SKIP: "断点跳过 (抬升-空移-下降)",
            cls.DETOUR: "边缘绕行 (沿孔边缘绕行)",
            cls.OFFSET: "路径偏移 (整体微调避开孔)"
        }


# ==================== 几何数据类 ====================

@dataclass
class Point2D:
    x: float
    y: float

    def __add__(self, other):
        return Point2D(self.x + other.x, self.y + other.y)

    def __sub__(self, other):
        return Point2D(self.x - other.x, self.y - other.y)

    def __mul__(self, scalar):
        return Point2D(self.x * scalar, self.y * scalar)

    def dot(self, other):
        return self.x * other.x + self.y * other.y

    def cross(self, other):
        return self.x * other.y - self.y * other.x

    def length(self):
        return math.hypot(self.x, self.y)

    def normalize(self):
        l = self.length()
        if l == 0:
            return Point2D(0, 0)
        return Point2D(self.x / l, self.y / l)

    def to_qpointf(self):
        return QPointF(self.x, self.y)

    @staticmethod
    def from_qpointf(qp):
        return Point2D(qp.x(), qp.y())


@dataclass
class PolygonRegion:
    """多边形区域定义"""
    vertices: List[Point2D]
    name: str = "Region"

    def is_valid(self) -> bool:
        return len(self.vertices) >= 3

    def area(self) -> float:
        n = len(self.vertices)
        if n < 3:
            return 0
        area = 0
        for i in range(n):
            j = (i + 1) % n
            area += self.vertices[i].x * self.vertices[j].y
            area -= self.vertices[j].x * self.vertices[i].y
        return abs(area) / 2.0

    def centroid(self) -> Point2D:
        n = len(self.vertices)
        cx = cy = 0
        for p in self.vertices:
            cx += p.x
            cy += p.y
        return Point2D(cx / n, cy / n)

    def bounding_box(self) -> Tuple[float, float, float, float]:
        xs = [p.x for p in self.vertices]
        ys = [p.y for p in self.vertices]
        return (min(xs), min(ys), max(xs), max(ys))

    def width(self) -> float:
        bb = self.bounding_box()
        return bb[2] - bb[0]

    def height(self) -> float:
        bb = self.bounding_box()
        return bb[3] - bb[1]

    def edges(self) -> List[Tuple[Point2D, Point2D]]:
        edges = []
        n = len(self.vertices)
        for i in range(n):
            edges.append((self.vertices[i], self.vertices[(i+1) % n]))
        return edges

    def contains_point(self, p: Point2D) -> bool:
        n = len(self.vertices)
        inside = False
        j = n - 1
        for i in range(n):
            vi = self.vertices[i]
            vj = self.vertices[j]
            if ((vi.y > p.y) != (vj.y > p.y)) and \
               (p.x < (vj.x - vi.x) * (p.y - vi.y) / (vj.y - vi.y + 1e-10) + vi.x):
                inside = not inside
            j = i
        return inside

    def offset_inward(self, distance: float) -> 'PolygonRegion':
        if len(self.vertices) < 3:
            return PolygonRegion([])
        new_vertices = []
        n = len(self.vertices)
        for i in range(n):
            prev = self.vertices[(i - 1) % n]
            curr = self.vertices[i]
            next_p = self.vertices[(i + 1) % n]
            e1 = Point2D(curr.x - prev.x, curr.y - prev.y).normalize()
            e2 = Point2D(next_p.x - curr.x, next_p.y - curr.y).normalize()
            # 内角平分线：-e1 + e2（e1 入边反向后与出边 e2 的中线，指向多边形内侧）
            bisector = Point2D(-e1.x + e2.x, -e1.y + e2.y)
            if bisector.length() < 1e-6:
                bisector = Point2D(-e1.y, e1.x)
            bisector = bisector.normalize()
            sin_half = math.sqrt(max(0, (1 - e1.dot(e2)) / 2))
            offset_dist = distance / sin_half if sin_half > 1e-6 else distance
            new_vertices.append(Point2D(
                curr.x + bisector.x * offset_dist,
                curr.y + bisector.y * offset_dist
            ))
        return PolygonRegion(new_vertices)


@dataclass
class ScrewHole:
    x: float
    y: float
    diameter: float

    @property
    def radius(self): return self.diameter / 2.0

    def safe_zone_radius(self, safe_margin: float):
        return self.radius + safe_margin

    def contains_point(self, p: Point2D) -> bool:
        return math.hypot(p.x - self.x, p.y - self.y) < self.radius

    def safe_zone_contains(self, p: Point2D, safe_margin: float) -> bool:
        return math.hypot(p.x - self.x, p.y - self.y) < self.safe_zone_radius(safe_margin)


@dataclass
class CoatingParams:
    region: PolygonRegion = field(default_factory=lambda: PolygonRegion([]))
    bead_width: float = 3.0
    spacing: float = 5.0
    coating_speed: float = 3.0
    z_coating: float = -1.5
    z_safe: float = 10.0
    z_approach: float = 2.0
    safe_margin: float = 2.0
    path_pattern: PathPattern = PathPattern.SNAKE
    fill_angle: float = 0.0
    auto_optimize_angle: bool = True
    avoid_strategy: AvoidStrategy = AvoidStrategy.SKIP
    holes: List[ScrewHole] = field(default_factory=list)
    pre_dwell: float = 0.5
    post_dwell: float = 0.3
    boundary_margin: float = 1.5


@dataclass
class PathPoint:
    x: float
    y: float
    z: float
    action: str = "move"
    dwell_time: float = 0.0
    comment: str = ""


# ==================== 核心算法 ====================

class CoatingPathGenerator:
    def __init__(self, params: CoatingParams):
        self.p = params
        self.path: List[PathPoint] = []

    def generate(self) -> List[PathPoint]:
        self.path = []
        if not self.p.region.is_valid():
            return self.path

        angle = self._compute_fill_angle()
        offset_region = self.p.region.offset_inward(
            self.p.bead_width / 2 + self.p.boundary_margin
        )
        if not offset_region.is_valid():
            return self.path

        if self.p.path_pattern == PathPattern.SNAKE:
            segments = self._generate_parallel_lines(offset_region, angle)
        elif self.p.path_pattern == PathPattern.SPIRAL:
            segments = self._generate_spiral(offset_region)
        else:
            segments = self._generate_hybrid(offset_region, angle)

        self._process_segments(segments)
        return self.path

    def _compute_fill_angle(self) -> float:
        if not self.p.auto_optimize_angle:
            return math.radians(self.p.fill_angle)
        bb = self.p.region.bounding_box()
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        return 0.0 if w >= h else math.pi / 2

    def _generate_parallel_lines(self, region: PolygonRegion, angle: float) -> List[Tuple[Point2D, Point2D]]:
        segments = []
        bb = region.bounding_box()
        cos_a, sin_a = math.cos(angle), math.sin(angle)

        projections = [v.x * cos_a + v.y * sin_a for v in region.vertices]
        min_proj, max_proj = min(projections), max(projections)

        c = min_proj + self.p.spacing / 2
        while c <= max_proj:
            intersections = self._line_polygon_intersections(region, cos_a, sin_a, c)
            for i in range(0, len(intersections) - 1, 2):
                p1, p2 = intersections[i], intersections[i + 1]
                if self._segment_clear_of_holes(p1, p2):
                    segments.append((p1, p2))
                else:
                    segments.extend(self._split_segment_for_holes(p1, p2))
            c += self.p.spacing

        return self._zigzag_sort(segments, angle)

    def _line_polygon_intersections(self, region: PolygonRegion, cos_a: float, sin_a: float, c: float) -> List[Point2D]:
        intersections = []
        for v1, v2 in region.edges():
            p1 = v1.x * cos_a + v1.y * sin_a
            p2 = v2.x * cos_a + v2.y * sin_a
            if (p1 - c) * (p2 - c) <= 0 and abs(p1 - p2) > 1e-10:
                t = (c - p1) / (p2 - p1)
                ix = v1.x + t * (v2.x - v1.x)
                iy = v1.y + t * (v2.y - v1.y)
                intersections.append(Point2D(ix, iy))
        perp_x, perp_y = -sin_a, cos_a
        intersections.sort(key=lambda p: p.x * perp_x + p.y * perp_y)
        return intersections

    def _segment_clear_of_holes(self, p1: Point2D, p2: Point2D) -> bool:
        for hole in self.p.holes:
            if self._segment_intersects_hole(p1, p2, hole):
                return False
        return True

    def _segment_intersects_hole(self, p1: Point2D, p2: Point2D, hole: ScrewHole) -> bool:
        safe_r = hole.safe_zone_radius(self.p.safe_margin)
        dist = self._point_to_segment_distance(hole.x, hole.y, p1.x, p1.y, p2.x, p2.y)
        return dist < safe_r

    def _point_to_segment_distance(self, px, py, x1, y1, x2, y2) -> float:
        dx, dy = x2 - x1, y2 - y1
        if dx == 0 and dy == 0:
            return math.hypot(px - x1, py - y1)
        t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    def _split_segment_for_holes(self, p1: Point2D, p2: Point2D) -> List[Tuple[Point2D, Point2D]]:
        events = []
        for hole in self.p.holes:
            pts = self._find_intersection_points(p1, p2, hole)
            for pt in pts:
                t = self._segment_parameter(p1, p2, pt)
                events.append((t, pt))
        events.sort(key=lambda e: e[0])

        segments = []
        current = p1
        for i in range(0, len(events) - 1, 2):
            segments.append((current, events[i][1]))
            current = events[i + 1][1] if i + 1 < len(events) else events[i][1]
        if current != p2:
            segments.append((current, p2))
        return segments

    def _find_intersection_points(self, p1: Point2D, p2: Point2D, hole: ScrewHole) -> List[Point2D]:
        safe_r = hole.safe_zone_radius(self.p.safe_margin)
        dx, dy = p2.x - p1.x, p2.y - p1.y
        a = dx * dx + dy * dy
        if a < 1e-10:
            return []
        b = 2 * (dx * (p1.x - hole.x) + dy * (p1.y - hole.y))
        c = (p1.x - hole.x)**2 + (p1.y - hole.y)**2 - safe_r**2
        disc = b * b - 4 * a * c
        if disc < 0:
            return []
        sqrt_d = math.sqrt(disc)
        points = []
        for t in [(-b - sqrt_d) / (2 * a), (-b + sqrt_d) / (2 * a)]:
            if 0 <= t <= 1:
                points.append(Point2D(p1.x + t * dx, p1.y + t * dy))
        return points

    def _segment_parameter(self, p1: Point2D, p2: Point2D, p: Point2D) -> float:
        dx, dy = p2.x - p1.x, p2.y - p1.y
        if abs(dx) > abs(dy):
            return (p.x - p1.x) / dx if dx != 0 else 0
        return (p.y - p1.y) / dy if dy != 0 else 0

    def _zigzag_sort(self, segments: List[Tuple[Point2D, Point2D]], angle: float) -> List[Tuple[Point2D, Point2D]]:
        if not segments:
            return segments
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        def segment_center(s):
            return (s[0].x + s[1].x) / 2 * cos_a + (s[0].y + s[1].y) / 2 * sin_a
        segments.sort(key=segment_center)
        result = []
        for i, seg in enumerate(segments):
            if i % 2 == 0:
                result.append(seg)
            else:
                result.append((seg[1], seg[0]))
        return result

    def _generate_spiral(self, region: PolygonRegion) -> List[Tuple[Point2D, Point2D]]:
        segments = []
        current_region = region
        iteration = 0
        max_iter = 50
        while current_region.is_valid() and iteration < max_iter:
            verts = current_region.vertices
            n = len(verts)
            for i in range(n):
                p1, p2 = verts[i], verts[(i + 1) % n]
                if self._segment_clear_of_holes(p1, p2):
                    segments.append((p1, p2))
                else:
                    segments.extend(self._split_segment_for_holes(p1, p2))
            current_region = current_region.offset_inward(self.p.spacing)
            iteration += 1
        return segments

    def _generate_hybrid(self, region: PolygonRegion, angle: float) -> List[Tuple[Point2D, Point2D]]:
        spiral_segments = []
        current_region = region
        for _ in range(2):
            if not current_region.is_valid():
                break
            verts = current_region.vertices
            n = len(verts)
            for i in range(n):
                p1, p2 = verts[i], verts[(i + 1) % n]
                if self._segment_clear_of_holes(p1, p2):
                    spiral_segments.append((p1, p2))
                else:
                    spiral_segments.extend(self._split_segment_for_holes(p1, p2))
            current_region = current_region.offset_inward(self.p.spacing)
        parallel_segments = self._generate_parallel_lines(current_region, angle)
        return spiral_segments + parallel_segments

    def _process_segments(self, segments: List[Tuple[Point2D, Point2D]]):
        if not segments:
            return
        self._add_move(0, 0, self.p.z_safe, "移动到安全高度")
        prev_end = None
        for i, (p1, p2) in enumerate(segments):
            is_first = (i == 0)
            connected = (not is_first and prev_end is not None
                         and self._distance(prev_end, p1) <= 0.1)
            if not connected:
                if prev_end is not None:
                    self._add_retract("段间抬升")
                self._add_move(p1.x, p1.y, self.p.z_safe, "空移到段起点上方")
                self._add_approach(p1.x, p1.y, "接近段起点")
                if is_first:
                    self._add_dwell(self.p.pre_dwell, "预压出胶")
                self._add_coating(p1.x, p1.y, "涂敷段起点")
            self._add_coating(p2.x, p2.y, "涂敷段终点")
            prev_end = p2
        self._add_retract("涂敷完成，抬升")
        self._add_move(0, 0, self.p.z_safe, "回到安全位置")

    def _distance(self, p1: Point2D, p2: Point2D) -> float:
        return math.hypot(p1.x - p2.x, p1.y - p2.y)

    def _add_move(self, x: float, y: float, z: float, comment: str = ""):
        self.path.append(PathPoint(x, y, z, "move", comment=comment))

    def _add_approach(self, x: float, y: float, comment: str = ""):
        # 注意：调用方已通过 _add_move 确保在 (x, y, z_safe) 上方，
        # 此处只生成下降动作，避免冗余的 move 点导致编号偏移
        self.path.append(PathPoint(x, y, self.p.z_approach, "approach", comment=f"{comment}-慢速接近"))
        self.path.append(PathPoint(x, y, self.p.z_coating, "approach", comment=f"{comment}-到达涂敷高度"))

    def _add_coating(self, x: float, y: float, comment: str = ""):
        self.path.append(PathPoint(x, y, self.p.z_coating, "coating", comment=comment))

    def _add_retract(self, comment: str = ""):
        if self.path:
            last = self.path[-1]
            self.path.append(PathPoint(last.x, last.y, self.p.z_approach, "retract", comment=f"{comment}-慢速抬升"))
            self.path.append(PathPoint(last.x, last.y, self.p.z_safe, "retract", comment=f"{comment}-回到安全高度"))

    def _add_dwell(self, time: float, comment: str = ""):
        if self.path:
            last = self.path[-1]
            self.path.append(PathPoint(last.x, last.y, last.z, "dwell", dwell_time=time, comment=comment))


# ==================== 汇川程序生成器 ====================

class InovanceProgramGenerator:
    def __init__(self, params: CoatingParams):
        self.p = params

    def generate(self, path: List[PathPoint]) -> str:
        lines = []
        lines.append(";========================================")
        lines.append("; 硅脂涂敷程序 - 自动生成 (任意区域版)")
        lines.append(f"; 路径模式: {self.p.path_pattern.value}")
        lines.append(f"; 避让策略: {self.p.avoid_strategy.value}")
        lines.append(f"; 涂敷速度: {self.p.coating_speed} mm/s")
        lines.append(f"; 条带宽度: {self.p.bead_width} mm")
        lines.append(f"; 条带间距: {self.p.spacing} mm")
        lines.append(";========================================"); lines.append("")
        lines.append(";---------- 变量定义 ----------")
        lines.append(f"VLD v_coating_speed = {self.p.coating_speed}")
        lines.append(f"VLD v_safe_height = {self.p.z_safe}")
        lines.append(f"VLD v_approach_height = {self.p.z_approach}")
        lines.append(f"VLD v_coating_height = {self.p.z_coating}")
        lines.append(f"VLD v_pre_dwell = {self.p.pre_dwell}")
        lines.append(f"VLD v_post_dwell = {self.p.post_dwell}")
        lines.append("")
        lines.append(";---------- 坐标系设置 ----------")
        lines.append("; [TODO] 请根据实际标定结果修改以下工具/工件坐标")
        lines.append("; Tool[0]: 涂胶工具坐标系")
        lines.append("; Wobj[0]: 工件坐标系")
        lines.append("")
        lines.append(";---------- IO定义 ----------")
        lines.append("; [TODO] 请根据实际接线配置胶阀IO")
        lines.append("; DO[1] = 胶阀出胶控制")
        lines.append("; DO[2] = 胶阀回吸控制（如有）")
        lines.append("")
        lines.append(";---------- 主程序 ----------")
        lines.append("PROGRAM Main()"); lines.append("")
        lines.append("    ;--- 初始化 ---")
        lines.append("    DO[1] = OFF    ; 关闭胶阀")
        lines.append("    DO[2] = OFF    ; 关闭回吸")
        lines.append("")
        point_idx = 1
        prev_action = None
        for pt in path:
            # comment 不带前导 ";" —— Movl 行末尾已有分号作为注释定界符
            cmt = f"  {pt.comment}" if pt.comment else ""
            if pt.action == "move":
                lines.append(f"    Movl P{point_idx},V[100],Fine,Tool[0],Wobj[0];{cmt}")
                lines.append(f"    ; P{point_idx} = ({pt.x:.2f}, {pt.y:.2f}, {pt.z:.2f}, 0, 0, 0)")
                point_idx += 1
            elif pt.action == "coating":
                if prev_action != "coating":
                    lines.append(f"    DO[1] = ON     ; 打开胶阀出胶")
                    lines.append(f"    DELAY {self.p.pre_dwell}    ; 预压延时")
                lines.append(f"    Movl P{point_idx},V[v_coating_speed],Fine,Tool[0],Wobj[0];{cmt}")
                lines.append(f"    ; P{point_idx} = ({pt.x:.2f}, {pt.y:.2f}, {pt.z:.2f}, 0, 0, 0)")
                point_idx += 1
            elif pt.action == "approach":
                # 慢速下降接近涂敷面（z_safe → z_approach → z_coating）
                lines.append(f"    Movl P{point_idx},V[50],Fine,Tool[0],Wobj[0];{cmt}")
                lines.append(f"    ; P{point_idx} = ({pt.x:.2f}, {pt.y:.2f}, {pt.z:.2f}, 0, 0, 0)")
                point_idx += 1
            elif pt.action == "retract":
                lines.append(f"    DO[1] = OFF    ; 关闭胶阀")
                lines.append(f"    DELAY {self.p.post_dwell}    ; 收胶延时")
                lines.append(f"    Movl P{point_idx},V[50],Fine,Tool[0],Wobj[0];{cmt}")
                lines.append(f"    ; P{point_idx} = ({pt.x:.2f}, {pt.y:.2f}, {pt.z:.2f}, 0, 0, 0)")
                point_idx += 1
            elif pt.action == "dwell":
                lines.append(f"    DELAY {pt.dwell_time}    ; {pt.comment}")
            prev_action = pt.action
        lines.append("")
        lines.append("    ;--- 程序结束 ---")
        lines.append("    DO[1] = OFF    ; 确保胶阀关闭")
        lines.append("    DO[2] = OFF    ; 确保回吸关闭")
        lines.append("    Movl P_Home,V[100],Fine,Tool[0],Wobj[0]    ; 回到Home点")
        lines.append("    END"); lines.append("")
        lines.append("END_PROGRAM"); lines.append("")
        lines.append(";========================================")
        lines.append("; 点位数据定义区（供参考）")
        lines.append(";========================================")
        lines.append("; [TODO] 以下为程序中使用的点位，请在示教器中精确标定")
        lines.append("; P_Home = 机械臂Home点（请示教确定）")
        point_idx = 1
        for pt in path:
            if pt.action in ["move", "approach", "coating", "retract"]:
                lines.append(f"; P{point_idx} = ({pt.x:.2f}, {pt.y:.2f}, {pt.z:.2f}, 0.00, 0.00, 0.00)")
                point_idx += 1
        lines.append("")
        lines.append(";========================================")
        lines.append("; 程序生成完毕")
        lines.append(";========================================")
        return "\n".join(lines)


# ==================== 图像描边画布 ====================

class RegionEditor(QGraphicsView):
    vertexAdded = pyqtSignal(float, float)
    regionChanged = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.edit_mode = "draw"
        self.vertices: List[Point2D] = []
        self.vertex_items: list = []
        self.edge_items: list = []
        self.hole_items: list = []
        self.bg_pixmap = None

        self.pen_boundary = QPen(QColor("#1a73e8"), 2.5)
        self.pen_edge = QPen(QColor("#34a853"), 2)
        self.pen_hole = QPen(QColor("#ea4335"), 2)
        self.brush_vertex = QBrush(QColor("#1a73e8"))
        self.brush_hole = QBrush(QColor("#ea4335"))
        self.brush_hole_safe = QBrush(QColor(234, 67, 53, 80))

        self.setRenderHints(QPainter.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.ScrollHandDrag)

    def load_image(self, image_path: str):
        pixmap = QPixmap(image_path)
        if pixmap.isNull():
            return False
        if self.bg_pixmap:
            self.scene.removeItem(self.bg_pixmap)
        self.bg_pixmap = QGraphicsPixmapItem(pixmap)
        self.scene.addItem(self.bg_pixmap)
        self.scene.setSceneRect(QRectF(pixmap.rect()))
        self.fitInView(self.scene.sceneRect(), Qt.KeepAspectRatio)
        return True

    def clear_all(self):
        self.vertices = []
        self._clear_graphics()

    def _clear_graphics(self):
        for item in self.vertex_items + self.edge_items + self.hole_items:
            self.scene.removeItem(item)
        self.vertex_items = []
        self.edge_items = []
        self.hole_items = []

    def add_vertex(self, x: float, y: float):
        self.vertices.append(Point2D(x, y))
        self._refresh_graphics()
        self.vertexAdded.emit(x, y)

    def set_vertices(self, vertices: List[Point2D]):
        self.vertices = vertices.copy()
        self._refresh_graphics()

    def get_vertices(self) -> List[Point2D]:
        return self.vertices.copy()

    def _refresh_graphics(self):
        self._clear_graphics()
        n = len(self.vertices)
        if n == 0:
            return
        for i in range(n):
            p1 = self.vertices[i]
            p2 = self.vertices[(i + 1) % n]
            line = QGraphicsLineItem(p1.x, p1.y, p2.x, p2.y)
            line.setPen(self.pen_edge)
            self.scene.addItem(line)
            self.edge_items.append(line)
        for i, p in enumerate(self.vertices):
            ellipse = QGraphicsEllipseItem(p.x - 4, p.y - 4, 8, 8)
            ellipse.setPen(self.pen_boundary)
            ellipse.setBrush(self.brush_vertex)
            ellipse.setZValue(10)
            self.scene.addItem(ellipse)
            self.vertex_items.append(ellipse)
        self.regionChanged.emit()

    def draw_holes(self, holes: List[ScrewHole], safe_margin: float):
        for item in self.hole_items:
            self.scene.removeItem(item)
        self.hole_items = []
        for hole in holes:
            safe_r = hole.safe_zone_radius(safe_margin)
            safe_ellipse = QGraphicsEllipseItem(hole.x - safe_r, hole.y - safe_r, safe_r * 2, safe_r * 2)
            safe_ellipse.setPen(QPen(QColor("#ea4335"), 1.5, Qt.DashLine))
            safe_ellipse.setBrush(self.brush_hole_safe)
            self.scene.addItem(safe_ellipse)
            self.hole_items.append(safe_ellipse)
            r = hole.radius
            hole_ellipse = QGraphicsEllipseItem(hole.x - r, hole.y - r, r * 2, r * 2)
            hole_ellipse.setPen(self.pen_hole)
            hole_ellipse.setBrush(self.brush_hole)
            self.scene.addItem(hole_ellipse)
            self.hole_items.append(hole_ellipse)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.edit_mode == "draw":
            scene_pos = self.mapToScene(event.pos())
            self.add_vertex(scene_pos.x(), scene_pos.y())
            return
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        factor = 1.15
        if event.angleDelta().y() < 0:
            factor = 1.0 / factor
        self.scale(factor, factor)


# ==================== GUI主窗口 ====================

class MplCanvas(FigureCanvas):
    def __init__(self, parent=None, width=8, height=5, dpi=100):
        self.fig = Figure(figsize=(width, height), dpi=dpi, facecolor='#f8f9fa')
        self.axes = self.fig.add_subplot(111)
        super().__init__(self.fig)
        self.setParent(parent)


class CoatingPathGeneratorGUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("硅脂涂敷路径生成器 v2.0 - 任意区域版")
        self.setMinimumSize(1600, 950)
        self.current_params = CoatingParams()
        self.current_path: List[PathPoint] = []

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setSpacing(15)
        main_layout.setContentsMargins(15, 15, 15, 15)

        left_panel = self._create_left_panel()
        main_layout.addWidget(left_panel, 0)

        center_panel = self._create_center_panel()
        main_layout.addWidget(center_panel, 1)

        right_panel = self._create_right_panel()
        main_layout.addWidget(right_panel, 1)

        self.statusBar().showMessage("Ready - Load image or input vertices to define region")
        self._connect_signals()
        self._load_default_holes()

    def _create_left_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMaximumWidth(420)
        layout = QVBoxLayout(panel)
        layout.setSpacing(10)

        title = QLabel("Config")
        title_font = QFont()
        title_font.setPointSize(13)
        title_font.setBold(True)
        title.setFont(title_font)
        title.setStyleSheet("color: #1a73e8; padding: 5px;")
        layout.addWidget(title)

        group_region = QGroupBox("Region Definition")
        group_region.setStyleSheet(self._groupbox_style())
        region_layout = QVBoxLayout(group_region)

        img_layout = QHBoxLayout()
        self.btn_load_image = QPushButton("Load Image")
        self.btn_load_image.setStyleSheet(self._button_style("#6c757d"))
        self.btn_clear_region = QPushButton("Clear")
        self.btn_clear_region.setStyleSheet(self._button_style("#dc3545"))
        img_layout.addWidget(self.btn_load_image)
        img_layout.addWidget(self.btn_clear_region)
        region_layout.addLayout(img_layout)

        self.table_vertices = QTableWidget()
        self.table_vertices.setColumnCount(2)
        self.table_vertices.setHorizontalHeaderLabels(["X(mm)", "Y(mm)"])
        self.table_vertices.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table_vertices.setMaximumHeight(180)
        region_layout.addWidget(QLabel("Vertices (connected in order):"))
        region_layout.addWidget(self.table_vertices)

        btn_v_layout = QHBoxLayout()
        self.btn_add_vertex = QPushButton("Add")
        self.btn_del_vertex = QPushButton("Delete")
        self.btn_import_csv = QPushButton("Import CSV")
        btn_v_layout.addWidget(self.btn_add_vertex)
        btn_v_layout.addWidget(self.btn_del_vertex)
        btn_v_layout.addWidget(self.btn_import_csv)
        region_layout.addLayout(btn_v_layout)

        self.spin_boundary_margin = QDoubleSpinBox()
        self.spin_boundary_margin.setRange(0, 20)
        self.spin_boundary_margin.setDecimals(1)
        self.spin_boundary_margin.setValue(1.5)
        self.spin_boundary_margin.setSuffix(" mm")
        region_layout.addWidget(QLabel("Boundary margin:"))
        region_layout.addWidget(self.spin_boundary_margin)

        layout.addWidget(group_region)

        group_coating = QGroupBox("Coating Params")
        group_coating.setStyleSheet(self._groupbox_style())
        form_coating = QFormLayout(group_coating)

        self.spin_bead = QDoubleSpinBox()
        self.spin_bead.setRange(0.1, 50)
        self.spin_bead.setDecimals(1)
        self.spin_bead.setValue(3.0)
        self.spin_bead.setSuffix(" mm")
        form_coating.addRow("Bead width:", self.spin_bead)

        self.spin_spacing = QDoubleSpinBox()
        self.spin_spacing.setRange(0.1, 100)
        self.spin_spacing.setDecimals(1)
        self.spin_spacing.setValue(5.0)
        self.spin_spacing.setSuffix(" mm")
        form_coating.addRow("Spacing:", self.spin_spacing)

        self.spin_speed = QDoubleSpinBox()
        self.spin_speed.setRange(0.1, 500)
        self.spin_speed.setDecimals(1)
        self.spin_speed.setValue(3.0)
        self.spin_speed.setSuffix(" mm/s")
        form_coating.addRow("Speed:", self.spin_speed)

        self.label_coverage = QLabel("Coverage: 60.0%")
        self.label_coverage.setStyleSheet("color: #28a745; font-weight: bold;")
        form_coating.addRow("", self.label_coverage)

        layout.addWidget(group_coating)

        group_fill = QGroupBox("Fill Strategy")
        group_fill.setStyleSheet(self._groupbox_style())
        form_fill = QFormLayout(group_fill)

        self.combo_pattern = QComboBox()
        for pattern, name in PathPattern.choices().items():
            self.combo_pattern.addItem(name, pattern)
        form_fill.addRow("Pattern:", self.combo_pattern)

        self.check_auto_angle = QCheckBox("Auto optimize angle")
        self.check_auto_angle.setChecked(True)
        form_fill.addRow("", self.check_auto_angle)

        self.spin_fill_angle = QDoubleSpinBox()
        self.spin_fill_angle.setRange(0, 180)
        self.spin_fill_angle.setDecimals(1)
        self.spin_fill_angle.setValue(0.0)
        self.spin_fill_angle.setSuffix(" deg")
        self.spin_fill_angle.setEnabled(False)
        form_fill.addRow("Angle:", self.spin_fill_angle)

        self.combo_strategy = QComboBox()
        for strategy, name in AvoidStrategy.choices().items():
            self.combo_strategy.addItem(name, strategy)
        form_fill.addRow("Avoid:", self.combo_strategy)

        layout.addWidget(group_fill)

        group_z = QGroupBox("Z Heights (mm)")
        group_z.setStyleSheet(self._groupbox_style())
        form_z = QFormLayout(group_z)

        self.spin_z_coating = QDoubleSpinBox()
        self.spin_z_coating.setRange(-50, 50)
        self.spin_z_coating.setDecimals(1)
        self.spin_z_coating.setValue(-1.5)
        form_z.addRow("Coating Z:", self.spin_z_coating)

        self.spin_z_safe = QDoubleSpinBox()
        self.spin_z_safe.setRange(0, 200)
        self.spin_z_safe.setDecimals(1)
        self.spin_z_safe.setValue(10.0)
        form_z.addRow("Safe Z:", self.spin_z_safe)

        self.spin_z_approach = QDoubleSpinBox()
        self.spin_z_approach.setRange(0, 100)
        self.spin_z_approach.setDecimals(1)
        self.spin_z_approach.setValue(2.0)
        form_z.addRow("Approach Z:", self.spin_z_approach)

        layout.addWidget(group_z)

        group_holes = QGroupBox("Screw Holes")
        group_holes.setStyleSheet(self._groupbox_style())
        holes_layout = QVBoxLayout(group_holes)

        self.table_holes = QTableWidget()
        self.table_holes.setColumnCount(3)
        self.table_holes.setHorizontalHeaderLabels(["X(mm)", "Y(mm)", "Dia(mm)"])
        self.table_holes.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table_holes.setMaximumHeight(150)
        holes_layout.addWidget(self.table_holes)

        btn_h_layout = QHBoxLayout()
        self.btn_add_hole = QPushButton("Add")
        self.btn_del_hole = QPushButton("Del")
        self.btn_clear_holes = QPushButton("Clear")
        btn_h_layout.addWidget(self.btn_add_hole)
        btn_h_layout.addWidget(self.btn_del_hole)
        btn_h_layout.addWidget(self.btn_clear_holes)
        holes_layout.addLayout(btn_h_layout)

        self.spin_safe_margin = QDoubleSpinBox()
        self.spin_safe_margin.setRange(0, 50)
        self.spin_safe_margin.setDecimals(1)
        self.spin_safe_margin.setValue(2.0)
        self.spin_safe_margin.setSuffix(" mm")
        holes_layout.addWidget(QLabel("Safe margin:"))
        holes_layout.addWidget(self.spin_safe_margin)

        layout.addWidget(group_holes)

        group_process = QGroupBox("Process")
        group_process.setStyleSheet(self._groupbox_style())
        form_process = QFormLayout(group_process)

        self.spin_pre_dwell = QDoubleSpinBox()
        self.spin_pre_dwell.setRange(0, 10)
        self.spin_pre_dwell.setDecimals(2)
        self.spin_pre_dwell.setValue(0.5)
        self.spin_pre_dwell.setSuffix(" s")
        form_process.addRow("Pre-dwell:", self.spin_pre_dwell)

        self.spin_post_dwell = QDoubleSpinBox()
        self.spin_post_dwell.setRange(0, 10)
        self.spin_post_dwell.setDecimals(2)
        self.spin_post_dwell.setValue(0.3)
        self.spin_post_dwell.setSuffix(" s")
        form_process.addRow("Post-dwell:", self.spin_post_dwell)

        layout.addWidget(group_process)

        btn_group = QWidget()
        btn_layout = QVBoxLayout(btn_group)
        btn_layout.setSpacing(10)

        self.btn_preview = QPushButton("Refresh Preview")
        self.btn_preview.setStyleSheet(self._button_style("#17a2b8"))
        self.btn_preview.setMinimumHeight(40)
        btn_layout.addWidget(self.btn_preview)

        self.btn_generate = QPushButton("Generate Robot Program")
        self.btn_generate.setStyleSheet(self._button_style("#28a745"))
        self.btn_generate.setMinimumHeight(50)
        btn_font = QFont()
        btn_font.setPointSize(12)
        btn_font.setBold(True)
        self.btn_generate.setFont(btn_font)
        btn_layout.addWidget(self.btn_generate)

        layout.addWidget(btn_group)
        layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        scroll.setMaximumWidth(440)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.addWidget(scroll)
        container_layout.setContentsMargins(0, 0, 0, 0)
        return container

    def _create_center_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSpacing(8)

        title = QLabel("Region Editor (Image Trace)")
        title_font = QFont()
        title_font.setPointSize(13)
        title_font.setBold(True)
        title.setFont(title_font)
        title.setStyleSheet("color: #1a73e8; padding: 5px;")
        layout.addWidget(title)

        hint = QLabel("Tip: Load image, then click on image to trace boundary. Right-click to close.")
        hint.setStyleSheet("color: #666; font-size: 11px; padding: 5px; background: #f0f2f5; border-radius: 4px;")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.region_editor = RegionEditor(self)
        self.region_editor.setMinimumSize(500, 400)
        self.region_editor.setStyleSheet("border: 2px solid #ddd; background: #fafbfc;")
        layout.addWidget(self.region_editor, 1)

        quick_layout = QHBoxLayout()
        self.btn_rect_template = QPushButton("Rect Template")
        self.btn_rect_template.setStyleSheet(self._button_style("#6c757d"))
        self.btn_l_template = QPushButton("L-Shape Template")
        self.btn_l_template.setStyleSheet(self._button_style("#6c757d"))
        self.btn_undo_vertex = QPushButton("Undo Vertex")
        self.btn_undo_vertex.setStyleSheet(self._button_style("#ffc107"))
        quick_layout.addWidget(self.btn_rect_template)
        quick_layout.addWidget(self.btn_l_template)
        quick_layout.addWidget(self.btn_undo_vertex)
        quick_layout.addStretch()
        layout.addLayout(quick_layout)

        return panel

    def _create_right_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSpacing(10)

        title = QLabel("Path Preview & Program")
        title_font = QFont()
        title_font.setPointSize(13)
        title_font.setBold(True)
        title.setFont(title_font)
        title.setStyleSheet("color: #1a73e8; padding: 5px;")
        layout.addWidget(title)

        self.canvas = MplCanvas(self, width=10, height=5, dpi=100)
        self.canvas.setStyleSheet("background-color: white; border: 1px solid #ddd; border-radius: 8px;")
        layout.addWidget(self.canvas)

        self.toolbar = NavigationToolbar(self.canvas, self)
        layout.addWidget(self.toolbar)

        self.stats_label = QLabel("Coating length: -- mm | Coverage: --% | Points: --")
        self.stats_label.setStyleSheet("background: #e8f4fd; padding: 10px; border-radius: 6px; font-size: 12px;")
        layout.addWidget(self.stats_label)

        preview_title = QLabel("Program Preview (first 30 lines)")
        preview_title.setFont(title_font)
        preview_title.setStyleSheet("color: #666; padding: 5px;")
        layout.addWidget(preview_title)

        self.text_preview = QTextEdit()
        self.text_preview.setReadOnly(True)
        self.text_preview.setMaximumHeight(200)
        self.text_preview.setStyleSheet("font-family: 'Consolas', monospace; font-size: 10px; background: #f8f9fa;")
        layout.addWidget(self.text_preview)

        return panel

    def _groupbox_style(self) -> str:
        return """
            QGroupBox {
                font-weight: bold;
                border: 1px solid #ddd;
                border-radius: 8px;
                margin-top: 10px;
                padding-top: 10px;
                background: #fafbfc;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
                color: #333;
            }
        """

    def _button_style(self, color: str) -> str:
        return f"""
            QPushButton {{
                background-color: {color};
                color: white;
                border: none;
                border-radius: 6px;
                padding: 8px 16px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {color}dd;
            }}
            QPushButton:pressed {{
                background-color: {color}bb;
            }}
        """

    def _load_default_holes(self):
        default_holes = [
            (40.0, 12.5, 5.0), (180.0, 12.5, 5.0),
            (40.0, 37.5, 5.0), (180.0, 37.5, 5.0),
        ]
        self.table_holes.setRowCount(len(default_holes))
        for i, (x, y, d) in enumerate(default_holes):
            self.table_holes.setItem(i, 0, QTableWidgetItem(str(x)))
            self.table_holes.setItem(i, 1, QTableWidgetItem(str(y)))
            self.table_holes.setItem(i, 2, QTableWidgetItem(str(d)))

    def _connect_signals(self):
        self.btn_load_image.clicked.connect(self._load_image)
        self.btn_clear_region.clicked.connect(self._clear_region)
        self.btn_add_vertex.clicked.connect(self._add_vertex_row)
        self.btn_del_vertex.clicked.connect(self._del_vertex_row)
        self.btn_import_csv.clicked.connect(self._import_csv)
        self.table_vertices.itemChanged.connect(self._on_vertex_changed)
        self.btn_rect_template.clicked.connect(self._load_rect_template)
        self.btn_l_template.clicked.connect(self._load_l_template)
        self.btn_undo_vertex.clicked.connect(self._undo_vertex)
        self.region_editor.vertexAdded.connect(self._on_editor_vertex_added)
        self.btn_add_hole.clicked.connect(self._add_hole)
        self.btn_del_hole.clicked.connect(self._del_hole)
        self.btn_clear_holes.clicked.connect(self._clear_holes)
        self.check_auto_angle.stateChanged.connect(self._toggle_angle_input)
        self.btn_preview.clicked.connect(self._update_preview)
        self.btn_generate.clicked.connect(self._generate_program)
        self.spin_bead.valueChanged.connect(self._update_coverage_label)
        self.spin_spacing.valueChanged.connect(self._update_coverage_label)
        for w in [self.spin_bead, self.spin_spacing, self.combo_pattern, 
                   self.combo_strategy, self.spin_safe_margin, self.spin_boundary_margin]:
            if isinstance(w, QComboBox):
                w.currentIndexChanged.connect(self._update_preview)
            else:
                w.valueChanged.connect(self._update_preview)

    def _update_coverage_label(self):
        bead = self.spin_bead.value()
        spacing = self.spin_spacing.value()
        if spacing > 0:
            coverage = (bead / spacing) * 100
            self.label_coverage.setText(f"Coverage: {coverage:.1f}%")

    def _toggle_angle_input(self, state):
        self.spin_fill_angle.setEnabled(not self.check_auto_angle.isChecked())

    def _load_image(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select Image", "", "Images (*.png *.jpg *.jpeg *.bmp *.tif)"
        )
        if file_path:
            if self.region_editor.load_image(file_path):
                self.statusBar().showMessage(f"Loaded: {os.path.basename(file_path)} - Click to trace")
            else:
                QMessageBox.warning(self, "Error", "Cannot load image")

    def _clear_region(self):
        self.region_editor.clear_all()
        self.table_vertices.setRowCount(0)
        self.statusBar().showMessage("Region cleared")

    def _on_editor_vertex_added(self, x, y):
        row = self.table_vertices.rowCount()
        self.table_vertices.insertRow(row)
        self.table_vertices.setItem(row, 0, QTableWidgetItem(f"{x:.2f}"))
        self.table_vertices.setItem(row, 1, QTableWidgetItem(f"{y:.2f}"))

    def _on_vertex_changed(self, item):
        self._sync_vertices_to_editor()

    def _sync_vertices_to_editor(self):
        vertices = []
        for row in range(self.table_vertices.rowCount()):
            try:
                x = float(self.table_vertices.item(row, 0).text())
                y = float(self.table_vertices.item(row, 1).text())
                vertices.append(Point2D(x, y))
            except (ValueError, AttributeError):
                continue
        self.region_editor.set_vertices(vertices)

    def _add_vertex_row(self):
        row = self.table_vertices.rowCount()
        self.table_vertices.insertRow(row)
        self.table_vertices.setItem(row, 0, QTableWidgetItem("0.0"))
        self.table_vertices.setItem(row, 1, QTableWidgetItem("0.0"))
        self._sync_vertices_to_editor()

    def _del_vertex_row(self):
        rows = sorted(set(idx.row() for idx in self.table_vertices.selectedIndexes()), reverse=True)
        for row in rows:
            self.table_vertices.removeRow(row)
        self._sync_vertices_to_editor()

    def _import_csv(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Import CSV", "", "CSV (*.csv)")
        if not file_path:
            return
        try:
            with open(file_path, 'r') as f:
                reader = csv.reader(f)
                self.table_vertices.setRowCount(0)
                for row_data in reader:
                    if len(row_data) >= 2:
                        row = self.table_vertices.rowCount()
                        self.table_vertices.insertRow(row)
                        self.table_vertices.setItem(row, 0, QTableWidgetItem(row_data[0].strip()))
                        self.table_vertices.setItem(row, 1, QTableWidgetItem(row_data[1].strip()))
            self._sync_vertices_to_editor()
            self.statusBar().showMessage(f"Imported {self.table_vertices.rowCount()} vertices")
        except Exception as e:
            QMessageBox.critical(self, "Import Failed", str(e))

    def _load_rect_template(self):
        length, ok1 = QInputDialog.getDouble(self, "Rect Template", "Length(mm):", 220, 1, 1000, 1)
        if not ok1:
            return
        width, ok2 = QInputDialog.getDouble(self, "Rect Template", "Width(mm):", 50, 1, 1000, 1)
        if not ok2:
            return
        vertices = [Point2D(0, 0), Point2D(length, 0), Point2D(length, width), Point2D(0, width)]
        self._set_vertices(vertices)
        self.statusBar().showMessage(f"Rect template: {length}x{width}")

    def _load_l_template(self):
        w1, ok1 = QInputDialog.getDouble(self, "L-Shape", "Long side(mm):", 200, 1, 1000, 1)
        if not ok1:
            return
        w2, ok2 = QInputDialog.getDouble(self, "L-Shape", "Short side(mm):", 100, 1, 1000, 1)
        if not ok2:
            return
        h1, ok3 = QInputDialog.getDouble(self, "L-Shape", "Long height(mm):", 50, 1, 1000, 1)
        if not ok3:
            return
        h2, ok4 = QInputDialog.getDouble(self, "L-Shape", "Short height(mm):", 50, 1, 1000, 1)
        if not ok4:
            return
        vertices = [
            Point2D(0, 0), Point2D(w1, 0), Point2D(w1, h1),
            Point2D(w2, h1), Point2D(w2, h1 + h2), Point2D(0, h1 + h2)
        ]
        self._set_vertices(vertices)
        self.statusBar().showMessage("L-shape template loaded")

    def _set_vertices(self, vertices: List[Point2D]):
        self.table_vertices.setRowCount(0)
        for p in vertices:
            row = self.table_vertices.rowCount()
            self.table_vertices.insertRow(row)
            self.table_vertices.setItem(row, 0, QTableWidgetItem(f"{p.x:.2f}"))
            self.table_vertices.setItem(row, 1, QTableWidgetItem(f"{p.y:.2f}"))
        self.region_editor.set_vertices(vertices)

    def _undo_vertex(self):
        if self.region_editor.vertices:
            self.region_editor.vertices.pop()
            self.region_editor._refresh_graphics()
            if self.table_vertices.rowCount() > 0:
                self.table_vertices.removeRow(self.table_vertices.rowCount() - 1)

    def _add_hole(self):
        row = self.table_holes.rowCount()
        self.table_holes.insertRow(row)
        self.table_holes.setItem(row, 0, QTableWidgetItem("0.0"))
        self.table_holes.setItem(row, 1, QTableWidgetItem("0.0"))
        self.table_holes.setItem(row, 2, QTableWidgetItem("5.0"))
        self._update_preview()

    def _del_hole(self):
        rows = sorted(set(idx.row() for idx in self.table_holes.selectedIndexes()), reverse=True)
        for row in rows:
            self.table_holes.removeRow(row)
        self._update_preview()

    def _clear_holes(self):
        self.table_holes.setRowCount(0)
        self._update_preview()

    def _get_params(self) -> CoatingParams:
        vertices = []
        for row in range(self.table_vertices.rowCount()):
            try:
                x = float(self.table_vertices.item(row, 0).text())
                y = float(self.table_vertices.item(row, 1).text())
                vertices.append(Point2D(x, y))
            except (ValueError, AttributeError):
                continue
        holes = []
        for row in range(self.table_holes.rowCount()):
            try:
                x = float(self.table_holes.item(row, 0).text())
                y = float(self.table_holes.item(row, 1).text())
                d = float(self.table_holes.item(row, 2).text())
                holes.append(ScrewHole(x, y, d))
            except (ValueError, AttributeError):
                continue
        bead = self.spin_bead.value()
        spacing = self.spin_spacing.value()
        return CoatingParams(
            region=PolygonRegion(vertices, "CoatingRegion"),
            bead_width=bead, spacing=spacing,
            coating_speed=self.spin_speed.value(),
            z_coating=self.spin_z_coating.value(),
            z_safe=self.spin_z_safe.value(),
            z_approach=self.spin_z_approach.value(),
            safe_margin=self.spin_safe_margin.value(),
            path_pattern=self.combo_pattern.currentData(),
            fill_angle=self.spin_fill_angle.value(),
            auto_optimize_angle=self.check_auto_angle.isChecked(),
            avoid_strategy=self.combo_strategy.currentData(),
            holes=holes,
            pre_dwell=self.spin_pre_dwell.value(),
            post_dwell=self.spin_post_dwell.value(),
            boundary_margin=self.spin_boundary_margin.value(),
        )

    def _update_preview(self):
        try:
            params = self._get_params()
            if not params.region.is_valid():
                self.stats_label.setText("Define region boundary first (min 3 vertices)")
                return
            self.region_editor.draw_holes(params.holes, params.safe_margin)
            gen = CoatingPathGenerator(params)
            path = gen.generate()
            self.current_path = path
            self.current_params = params
            coating_len = sum(
                math.hypot(path[i].x - path[i-1].x, path[i].y - path[i-1].y)
                for i in range(1, len(path))
                if path[i].action == "coating" and path[i-1].action == "coating"
            )
            total_area = params.region.area()
            coverage = (coating_len * params.bead_width / total_area) * 100 if total_area > 0 else 0
            coating_pts = len([p for p in path if p.action == "coating"])
            move_pts = len([p for p in path if p.action == "move"])
            self.stats_label.setText(
                f"Length: {coating_len:.1f}mm | Coverage: {coverage:.1f}% | "
                f"Coating: {coating_pts} | Move: {move_pts} | Total: {len(path)} | Area: {total_area:.1f}mm2"
            )
            self._draw_path(params, path)
            prog_gen = InovanceProgramGenerator(params)
            program = prog_gen.generate(path)
            lines = program.split("\n")[:30]
            self.text_preview.setText("\n".join(lines) + "\n...")
        except Exception as e:
            self.stats_label.setText(f"Preview error: {str(e)}")

    def _draw_path(self, params: CoatingParams, path: List[PathPoint]):
        self.canvas.axes.clear()
        ax = self.canvas.axes
        verts = [(p.x, p.y) for p in params.region.vertices]
        if verts:
            verts.append(verts[0])
            xs, ys = zip(*verts)
            ax.plot(xs, ys, 'k-', linewidth=2, label='Boundary')
            ax.fill([p[0] for p in verts], [p[1] for p in verts], alpha=0.05, color='blue')
        offset_region = params.region.offset_inward(params.boundary_margin + params.bead_width / 2)
        if offset_region.is_valid():
            o_verts = [(p.x, p.y) for p in offset_region.vertices]
            if o_verts:
                o_verts.append(o_verts[0])
                oxs, oys = zip(*o_verts)
                ax.plot(oxs, oys, 'g--', linewidth=1, alpha=0.5, label='Effective boundary')
        for h in params.holes:
            ax.add_patch(Circle((h.x, h.y), h.radius, fill=True, facecolor='black', edgecolor='black', zorder=5))
            ax.add_patch(Circle((h.x, h.y), h.safe_zone_radius(params.safe_margin),
                               fill=False, edgecolor='red', linestyle='--', linewidth=1.5, alpha=0.7, zorder=4))
        coating_segments = []
        move_segments = []
        for i in range(len(path) - 1):
            p1, p2 = path[i], path[i+1]
            if p1.action == "coating" and p2.action == "coating":
                coating_segments.append(([p1.x, p2.x], [p1.y, p2.y]))
            elif p1.action in ["coating", "move"] and p2.action in ["coating", "move"]:
                move_segments.append(([p1.x, p2.x], [p1.y, p2.y]))
        for seg in coating_segments:
            ax.plot(seg[0], seg[1], color='#FF6B35', linewidth=2.5, alpha=0.85, zorder=3)
        for seg in move_segments:
            ax.plot(seg[0], seg[1], color='#4ECDC4', linewidth=1.2, linestyle='--', alpha=0.6, zorder=2)
        first_coating = next((p for p in path if p.action == "coating"), None)
        if first_coating:
            ax.scatter([first_coating.x], [first_coating.y], color='green', s=100,
                      marker='o', edgecolors='darkgreen', linewidths=2, zorder=6)
        bb = params.region.bounding_box()
        margin = max(bb[2] - bb[0], bb[3] - bb[1]) * 0.1 + 10
        ax.set_xlim(bb[0] - margin, bb[2] + margin)
        ax.set_ylim(bb[1] - margin, bb[3] + margin)
        ax.set_aspect('equal')
        ax.set_xlabel('X (mm)', fontsize=11)
        ax.set_ylabel('Y (mm)', fontsize=11)
        pattern_name = PathPattern.choices()[params.path_pattern]
        strategy_name = AvoidStrategy.choices()[params.avoid_strategy]
        angle_str = f"{params.fill_angle}deg" if not params.auto_optimize_angle else "Auto"
        ax.set_title(f'{pattern_name} | {strategy_name} | Angle:{angle_str}', fontsize=12, fontweight='bold')
        ax.grid(True, alpha=0.3)
        from matplotlib.lines import Line2D
        legend_elements = [
            Line2D([0], [0], color='#FF6B35', lw=2.5, label='Coating'),
            Line2D([0], [0], color='#4ECDC4', lw=1.2, linestyle='--', label='Move'),
            Line2D([0], [0], marker='o', color='w', markerfacecolor='black', markersize=8, label='Hole'),
            Line2D([0], [0], marker='o', color='w', markerfacecolor='none', markeredgecolor='red',
                   markersize=10, linestyle='--', label=f'Safe(+{params.safe_margin}mm)'),
        ]
        ax.legend(handles=legend_elements, loc='upper right', fontsize=8, framealpha=0.9)
        self.canvas.fig.tight_layout()
        self.canvas.draw()

    def _generate_program(self):
        try:
            if not self.current_path:
                self._update_preview()
            if not self.current_path:
                QMessageBox.warning(self, "Cannot Generate", "Path is empty")
                return
            params = self.current_params
            prog_gen = InovanceProgramGenerator(params)
            program = prog_gen.generate(self.current_path)
            default_name = f"coating_{params.path_pattern.value}_{params.avoid_strategy.value}.txt"
            file_path, _ = QFileDialog.getSaveFileName(self, "Save Program", default_name, "Text Files (*.txt)")
            if file_path:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(program)
                coating_len = sum(
                    math.hypot(self.current_path[i].x - self.current_path[i-1].x,
                              self.current_path[i].y - self.current_path[i-1].y)
                    for i in range(1, len(self.current_path))
                    if self.current_path[i].action == "coating" and self.current_path[i-1].action == "coating"
                )
                total_area = params.region.area()
                coverage = (coating_len * params.bead_width / total_area) * 100 if total_area > 0 else 0
                QMessageBox.information(self, "Success",
                    f"Saved to: {file_path}\n\nLength: {coating_len:.1f}mm\nCoverage: {coverage:.1f}%\nPoints: {len(self.current_path)}")
        except Exception as e:
            QMessageBox.critical(self, "Failed", f"Error: {str(e)}")


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    app.setStyleSheet("""
        QMainWindow { background-color: #f0f2f5; }
        QScrollArea { border: none; background: transparent; }
        QDoubleSpinBox, QSpinBox, QComboBox {
            padding: 5px; border: 1px solid #ccc; border-radius: 4px;
            background: white; min-height: 24px;
        }
        QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid #1a73e8; }
        QTableWidget {
            border: 1px solid #ddd; border-radius: 4px; background: white; gridline-color: #eee;
        }
        QHeaderView::section {
            background: #e8f4fd; padding: 6px; font-weight: bold; border: 1px solid #ddd;
        }
        QTextEdit { border: 1px solid #ddd; border-radius: 4px; }
    """)
    window = CoatingPathGeneratorGUI()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
