#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
硅脂涂敷路径生成器 Tkinter 版 v2.0 - 任意区域支持
Silicone Grease Coating Path Generator - Tkinter Edition
By 王瑞祥

功能：
- 图像描边定义任意区域边界
- 顶点坐标表格精确微调
- 圆形螺钉孔参数化避让
- 实时路径预览与覆盖率统计
- 一键生成汇川6轴机械臂程序

依赖：
    pip install matplotlib numpy pillow
    (tkinter 为 Python 自带)

打包命令：
    pyinstaller --onefile --noconsole --name CoatingPathGenerator main_gui_tkinter.py
"""

import sys
import math
import os
import csv
import time
from dataclasses import dataclass, field
from typing import List, Tuple, Optional
from enum import Enum
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import matplotlib
matplotlib.use('TkAgg')
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
import matplotlib.patches as patches
from matplotlib.patches import Circle, Polygon
from matplotlib.lines import Line2D

import json
import numpy as np
from PIL import Image, ImageTk


# ==================== 枚举定义 ====================

class PathPattern(Enum):
    SNAKE = "snake"
    SPIRAL = "spiral"
    HYBRID = "hybrid"

    @classmethod
    def choices(cls):
        return {
            cls.SNAKE: "蛇形填充 (Zigzag)",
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
            edges.append((self.vertices[i], self.vertices[(i + 1) % n]))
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
    def radius(self):
        return self.diameter / 2.0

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
            self._process_segments(segments, snake_mode=True)
        elif self.p.path_pattern == PathPattern.SPIRAL:
            segments = self._generate_spiral(offset_region)
            self._process_segments(segments, snake_mode=False)
        else:  # HYBRID：外圈螺旋（抬升）+ 内圈平行线（蛇形连续）
            spiral_segs, parallel_segs = self._generate_hybrid(offset_region, angle)
            self._process_segments(spiral_segs, snake_mode=False)
            self._process_segments(parallel_segs, snake_mode=True)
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
        """将穿过孔安全区的线段拆分为避开孔的多个子段（SKIP 策略）"""
        dx, dy = p2.x - p1.x, p2.y - p1.y
        total_len_sq = dx * dx + dy * dy
        if total_len_sq < 1e-10:
            return [(p1, p2)]

        # 收集每个孔在该线段上的阻挡区间 [t_start, t_end] ∈ [0, 1]
        blocked = []
        for hole in self.p.holes:
            safe_r = hole.safe_zone_radius(self.p.safe_margin)
            pts = self._find_intersection_points(p1, p2, hole)
            if len(pts) == 2:
                t1 = self._segment_parameter(p1, p2, pts[0])
                t2 = self._segment_parameter(p1, p2, pts[1])
                blocked.append((min(t1, t2), max(t1, t2)))
            elif len(pts) == 1:
                t = self._segment_parameter(p1, p2, pts[0])
                d1 = math.hypot(p1.x - hole.x, p1.y - hole.y)
                d2 = math.hypot(p2.x - hole.x, p2.y - hole.y)
                if d1 < safe_r:
                    blocked.append((0.0, max(t, 0.0)))   # p1 在安全区内
                elif d2 < safe_r:
                    blocked.append((min(t, 1.0), 1.0))   # p2 在安全区内
            # 0 个交点：线段完全在安全区内或完全在安全区外
            elif math.hypot(p1.x - hole.x, p1.y - hole.y) < safe_r:
                blocked.append((0.0, 1.0))  # 整段都在孔内

        if not blocked:
            return [(p1, p2)]

        # 合并重叠区间
        blocked.sort()
        merged = [blocked[0]]
        for b in blocked[1:]:
            if b[0] <= merged[-1][1] + 1e-9:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b[1]))
            else:
                merged.append(b)

        # 取补集得到安全段
        segments = []
        t = 0.0
        for (b_start, b_end) in merged:
            if b_start > t + 0.001:
                ex = p1.x + b_start * dx
                ey = p1.y + b_start * dy
                segments.append((Point2D(p1.x + t * dx, p1.y + t * dy),
                                 Point2D(ex, ey)))
            t = max(t, b_end)
        if t < 1.0 - 0.001:
            segments.append((Point2D(p1.x + t * dx, p1.y + t * dy), p2))

        return segments if segments else [(p1, p2)]

    def _find_intersection_points(self, p1: Point2D, p2: Point2D, hole: ScrewHole) -> List[Point2D]:
        safe_r = hole.safe_zone_radius(self.p.safe_margin)
        dx, dy = p2.x - p1.x, p2.y - p1.y
        a = dx * dx + dy * dy
        if a < 1e-10:
            return []
        b = 2 * (dx * (p1.x - hole.x) + dy * (p1.y - hole.y))
        c = (p1.x - hole.x) ** 2 + (p1.y - hole.y) ** 2 - safe_r ** 2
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
        prev_area = float('inf')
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
            # 向内偏移一层
            next_region = current_region.offset_inward(self.p.spacing)
            # 终止条件：面积不降反升（翻转）或变为无效
            if not next_region.is_valid() or next_region.area() >= prev_area * 0.99:
                break
            current_region = next_region
            prev_area = current_region.area()
            iteration += 1
        return segments

    def _generate_hybrid(self, region: PolygonRegion, angle: float) -> tuple:
        """返回 (spiral_segments, parallel_segments)，分别处理"""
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
        return spiral_segments, parallel_segments

    def _process_segments(self, segments: List[Tuple[Point2D, Point2D]], snake_mode: bool = False):
        if not segments:
            return
        # 非首个 batch 不重复添加初始移动
        if len(self.path) == 0:
            self._add_move(0, 0, self.p.z_safe, "移动到安全高度")
        prev_end = None
        is_snake = snake_mode
        for i, (p1, p2) in enumerate(segments):
            is_first = (i == 0)
            connected = (not is_first and prev_end is not None
                         and self._distance(prev_end, p1) <= 0.1)
            if not connected:
                if prev_end is not None:
                    turn_clear = self._segment_clear_of_holes(prev_end, p1)
                    if is_snake and turn_clear:
                        # 蛇形转角无孔阻挡 → 直接涂敷连接
                        self._add_coating(p1.x, p1.y, "蛇形转角")
                    elif is_snake and self.p.avoid_strategy == AvoidStrategy.DETOUR:
                        # DETOUR：绕行孔边缘而非抬升
                        self._add_detour(prev_end, p1)
                    else:
                        # SKIP/OFFSET 或非蛇形：抬升避让
                        if prev_end is not None:
                            self._add_retract("段间抬升")
                        self._add_move(p1.x, p1.y, self.p.z_safe, "空移到段起点上方")
                        self._add_approach(p1.x, p1.y, "接近段起点")
                        self._add_coating(p1.x, p1.y, "涂敷段起点")
                else:
                    # 首个线段：需要接近动作
                    self._add_move(p1.x, p1.y, self.p.z_safe, "空移到段起点上方")
                    self._add_approach(p1.x, p1.y, "接近段起点")
                    if is_first:
                        self._add_dwell(self.p.pre_dwell, "预压出胶")
                    self._add_coating(p1.x, p1.y, "涂敷段起点")
            # 涂敷段终点（连接段跳过起点，避免顶点处重复）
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

    def _add_detour(self, prev_end: Point2D, target: Point2D):
        """DETOUR 策略：沿孔安全区边缘绕行（三角绕行简化版）"""
        # 找阻挡的孔
        dx, dy = target.x - prev_end.x, target.y - prev_end.y
        mid = Point2D((prev_end.x + target.x) / 2, (prev_end.y + target.y) / 2)

        best_hole = None
        best_r = 0
        for hole in self.p.holes:
            safe_r = hole.safe_zone_radius(self.p.safe_margin)
            if self._segment_intersects_hole(prev_end, target, hole):
                if safe_r > best_r:
                    best_hole = hole
                    best_r = safe_r

        if best_hole is None:
            self._add_coating(target.x, target.y, "绕行到达")
            return

        safe_r = best_r
        # 垂线方向
        length = math.hypot(dx, dy)
        if length < 0.01:
            self._add_coating(target.x, target.y, "绕行到达")
            return
        px, py = -dy / length, dx / length  # 左垂直方向

        # 判断绕行方向：远离孔中心
        to_hole = Point2D(best_hole.x - mid.x, best_hole.y - mid.y)
        if px * to_hole.x + py * to_hole.y < 0:
            px, py = -px, -py

        dist = safe_r * 1.8  # 绕行距离
        d1 = Point2D(mid.x + px * dist, mid.y + py * dist)
        self._add_coating(d1.x, d1.y, "绕行-拐点")
        self._add_coating(target.x, target.y, "绕行-到达")


# ==================== 汇川机器人程序生成器 ====================

class InovanceProgramGenerator:
    """汇川 IR 机器人程序生成器 (VRC V4R24 / 语言版本 S4.24)

    输出格式参照现场机器人工程 (Rob_1293_Pick):
      - ProgramInfo 程序头 (Version / VRC / Time / RobotName)
      - LP[n] 局部点位定义:  x,y,z,Rx,Ry,Rz; 配置; 附加; Name = LP_xxx;
      - Func func1() ... EndFunc;  由主程序 main.pro 按 ri_SubNumber 调用
      - 指令: Movl/Movj 点位,V[速度],Z[过渡]/Fine,Tool[0],Wobj[0];
              Set 信号,ON/OFF;   Delay T[秒];   ro_Busy / ro_SubDoneNumber 握手
    """

    # ---- 现场参数（按实际机器人修改） ----
    SUBPROGRAM_NUM = 80            # 子程序号，对应 PLC RobotFB 下发的 SubNum
    SUBPROGRAM_FILE = "Sub80_Coating.pro"
    ROBOT_NAME = "IR-R11-90S5-A1D_01740707"   # 机器人型号_序列号（示教器自动写入）
    VALVE_SIGNAL = "GlueValve_WP"  # 胶阀输出信号占位名，替换为现场实际信号
    TOOL = "Tool[0]"
    WOBJ = "Wobj[0]"
    SPEED_FAST = "V[100]"          # 安全高度空移速度
    SPEED_SLOW = "V[50]"           # 接近/抬升速度
    LP_START = 100                 # LP 点位起始编号（避开工程已有 0~99）
    POSE_RX = 180.0                # 姿态占位 (度)，需按实际工具姿态修正
    POSE_RY = 0.0
    POSE_RZ = 0.0
    CFG = "-1, -1, -1, 0"
    ZEROS6 = "0.000000, 0.000000, 0.000000, 0.000000, 0.000000, 0.000000"

    def __init__(self, params: CoatingParams):
        self.p = params

    @staticmethod
    def _fmt_speed(v: float) -> str:
        return f"V[{v:g}]"

    def generate(self, path: List[PathPoint]) -> str:
        now = time.strftime("%Y/%m/%d %H:%M:%S")
        p = self.p

        # 收集需要点位定义的动作（move/approach/coating/retract）
        points = []  # (lp_index, lp_name, x, y, z)
        for i, pt in enumerate([q for q in path if q.action in ("move", "approach", "coating", "retract")]):
            points.append((self.LP_START + i, f"LP_Coat_{i + 1:03d}", pt.x, pt.y, pt.z))

        lines = []
        lines.append("ProgramInfo")
        lines.append('    Version = "S4.24"')
        lines.append('    VRC = "V4R24"')
        lines.append(f'    Time = "{now}"')
        lines.append(f'    RobotName = "{self.ROBOT_NAME}"')
        lines.append("EndProgramInfo")
        lines.append("#========================================")
        lines.append("# 硅脂涂敷程序 - 自动生成 (CoatingPathGenerator Tkinter v2.0)")
        lines.append("# By 王瑞祥")
        lines.append(f"# 路径模式: {p.path_pattern.value} | 避让策略: {p.avoid_strategy.value} | 填充角度: {p.fill_angle:g}°")
        lines.append(f"# 条宽: {p.bead_width:g} mm | 间距: {p.spacing:g} mm | 涂敷速度: {p.coating_speed:g} mm/s")
        lines.append(f"# 涂敷高度: {p.z_coating:g} mm | 接近高度: {p.z_approach:g} mm | 安全高度: {p.z_safe:g} mm")
        if points:
            lines.append(f"# 涂敷点位: {len(points)} 个 (LP[{points[0][0]}] ~ LP[{points[-1][0]}])")
        lines.append(f"# 子程序号: {self.SUBPROGRAM_NUM} (与 PLC RobotFB 下发的 SubNum 对应)")
        lines.append(f"# 使用方法: 另存为 {self.SUBPROGRAM_FILE}, 拷入机器人工程, 在 main.pro 中:")
        lines.append(f'#   Include "{self.SUBPROGRAM_FILE}";')
        lines.append(f"#   If ri_SubNumber == {self.SUBPROGRAM_NUM}")
        lines.append(f"#       If ri_SubStart==ON")
        lines.append(f"#           {self._sub_name()}.func1( );")
        lines.append("# 注意:")
        lines.append(f"#   1. 胶阀信号 {self.VALVE_SIGNAL} 为占位名, 请替换为现场实际输出信号")
        lines.append(f"#   2. 点位姿态 (Rx,Ry,Rz) = {self.POSE_RX:g},{self.POSE_RY:g},{self.POSE_RZ:g} 为占位值, 需按实际工具姿态修正")
        lines.append("#   3. 首次运行请低速空跑确认安全后再实际涂胶")
        lines.append("#========================================")

        # ---- LP 点位定义 ----
        for idx, name, x, y, z in points:
            lines.append(
                f"LP[{idx}] = {x:.6f}, {y:.6f}, {z:.6f}, "
                f"{self.POSE_RX:.6f}, {self.POSE_RY:.6f}, {self.POSE_RZ:.6f}; "
                f"{self.CFG};{self.ZEROS6};Name = {name};"
            )

        # ---- 子程序 ----
        lines.append("Func func1()")
        lines.append("    #发送Busy信号")
        lines.append("    Set ro_Busy,ON;")
        lines.append("    #关闭胶阀")
        lines.append(f"    Set {self.VALVE_SIGNAL},OFF;")
        lines.append("")

        pt_iter = iter(points)
        prev_action = None
        for pt in path:
            if pt.action == "dwell":
                continue  # 预压延时已合并到开胶处
            _, name, _, _, _ = next(pt_iter)
            cmt = f"#{pt.comment}" if pt.comment else ""
            if pt.action == "move":
                lines.append(f"    Movl {name},{self.SPEED_FAST},Z[0],{self.TOOL},{self.WOBJ};{cmt}")
            elif pt.action == "approach":
                lines.append(f"    Movl {name},{self.SPEED_SLOW},Fine,{self.TOOL},{self.WOBJ};{cmt}")
            elif pt.action == "coating":
                if prev_action != "coating":
                    lines.append(f"    #打开胶阀")
                    lines.append(f"    Set {self.VALVE_SIGNAL},ON;")
                    lines.append(f"    Delay T[{p.pre_dwell:g}];#预压延时")
                lines.append(f"    Movl {name},{self._fmt_speed(p.coating_speed)},Fine,{self.TOOL},{self.WOBJ};{cmt}")
            elif pt.action == "retract":
                if prev_action != "retract":
                    lines.append(f"    #关闭胶阀")
                    lines.append(f"    Set {self.VALVE_SIGNAL},OFF;")
                    lines.append(f"    Delay T[{p.post_dwell:g}];#收胶延时")
                lines.append(f"    Movl {name},{self.SPEED_SLOW},Fine,{self.TOOL},{self.WOBJ};{cmt}")
            prev_action = pt.action

        lines.append("")
        lines.append("    #程序结束 - 确保胶阀关闭")
        lines.append(f"    Set {self.VALVE_SIGNAL},OFF;")
        lines.append("    #如需回原点, 取消下行注释")
        lines.append(f"    #Movj P_Home,V[100],Z[0],{self.TOOL},{self.WOBJ};")
        lines.append("    #复位Busy信号")
        lines.append("    Set ro_Busy,OFF;")
        lines.append("    #置位机器人完成程序号")
        lines.append(f"    ro_SubDoneNumber={self.SUBPROGRAM_NUM};")
        lines.append("EndFunc;")
        return "\n".join(lines)

    @staticmethod
    def _sub_name() -> str:
        return f"Sub{InovanceProgramGenerator.SUBPROGRAM_NUM}_Coating"


# ==================== 自定义 Tkinter 组件 ====================

class FloatSpinbox(ttk.Frame):
    """带标签的浮点数输入组件，含微调按钮"""

    def __init__(self, master, label, default=0.0, from_=None, to=None,
                 increment=0.1, decimals=1, suffix='', width=8, **kwargs):
        super().__init__(master, **kwargs)
        self.decimals = decimals
        self.increment = increment
        self.from_ = from_
        self.to = to

        self.var = tk.StringVar(value=f"{default:.{decimals}f}")
        self._callbacks = []

        ttk.Label(self, text=label).pack(side=tk.LEFT, padx=(0, 5))
        vcmd = (self.register(self._validate), '%P')
        self.entry = ttk.Entry(self, textvariable=self.var, width=width,
                               validate='key', validatecommand=vcmd)
        self.entry.pack(side=tk.LEFT)
        self.entry.bind('<FocusOut>', self._on_focus_out)

        # 微调按钮
        btn_frame = ttk.Frame(self)
        btn_frame.pack(side=tk.LEFT, padx=(1, 0))
        s = ttk.Style()
        s.configure('Spin.TButton', padding=(0, 0))
        ttk.Button(btn_frame, text='▴', width=2, style='Spin.TButton',
                   command=self._spin_up).pack()
        ttk.Button(btn_frame, text='▾', width=2, style='Spin.TButton',
                   command=self._spin_down).pack()

        if suffix:
            ttk.Label(self, text=suffix).pack(side=tk.LEFT, padx=(3, 0))

    def _validate(self, value):
        if value == '' or value == '-' or value == '-.':
            return True
        try:
            float(value)
            return True
        except ValueError:
            return False

    def _on_focus_out(self, event=None):
        try:
            val = float(self.var.get())
            if self.from_ is not None:
                val = max(self.from_, val)
            if self.to is not None:
                val = min(self.to, val)
            self.var.set(f"{val:.{self.decimals}f}")
        except ValueError:
            self.var.set(f"{0:.{self.decimals}f}")
        self._fire_callbacks()

    def _spin_up(self):
        try:
            val = float(self.var.get()) + self.increment
            if self.to is not None:
                val = min(self.to, val)
            self.var.set(f"{val:.{self.decimals}f}")
            self._fire_callbacks()
        except ValueError:
            pass

    def _spin_down(self):
        try:
            val = float(self.var.get()) - self.increment
            if self.from_ is not None:
                val = max(self.from_, val)
            self.var.set(f"{val:.{self.decimals}f}")
            self._fire_callbacks()
        except ValueError:
            pass

    def _fire_callbacks(self):
        for cb in self._callbacks:
            cb()

    def get(self):
        try:
            val = float(self.var.get())
            if self.from_ is not None:
                val = max(self.from_, val)
            if self.to is not None:
                val = min(self.to, val)
            return val
        except ValueError:
            return self.from_ if self.from_ is not None else 0.0

    def set(self, value):
        self.var.set(f"{value:.{self.decimals}f}")

    def trace_add(self, callback):
        """添加值变更回调"""
        self._callbacks.append(callback)
        self.var.trace_add('write', lambda *args: callback())


class EditableTreeview(ttk.Treeview):
    """支持双击编辑的 Treeview 表格"""

    def __init__(self, master, columns, column_names, col_widths=None, on_changed=None, **kwargs):
        super().__init__(master, columns=columns, show='headings',
                         selectmode='extended', **kwargs)
        self._columns = columns
        for col, name in zip(columns, column_names):
            self.heading(col, text=name)
        if col_widths:
            for col, w in zip(columns, col_widths):
                self.column(col, width=w, minwidth=40)
        else:
            for col in columns:
                self.column(col, width=100, minwidth=40)

        self._on_changed_callback = on_changed
        self._edit_widget = None
        self.bind('<Double-1>', self._on_double_click)
        self.bind('<Delete>', self._on_delete_key)

    def _on_double_click(self, event):
        region = self.identify_region(event.x, event.y)
        if region != 'cell':
            return
        column = self.identify_column(event.x)
        item = self.identify_row(event.y)
        if not item:
            return
        col_idx = int(column.replace('#', '')) - 1
        col_name = self._columns[col_idx]

        bbox = self.bbox(item, column)
        if not bbox:
            return
        x, y, w, h = bbox

        current_value = self.set(item, column)
        entry = ttk.Entry(self)
        entry.place(x=x, y=y, width=w, height=h)
        entry.insert(0, current_value)
        entry.select_range(0, 'end')
        entry.focus_set()

        def commit(event=None):
            new_value = entry.get()
            self.set(item, column, new_value)
            entry.destroy()
            self._edit_widget = None
            if self._on_changed_callback:
                self._on_changed_callback()

        def cancel(event=None):
            entry.destroy()
            self._edit_widget = None

        entry.bind('<Return>', commit)
        entry.bind('<Escape>', cancel)
        entry.bind('<FocusOut>', commit)
        self._edit_widget = entry

    def _on_delete_key(self, event):
        if self._edit_widget:
            return
        selection = self.selection()
        for item in selection:
            self.delete(item)
        if self._on_changed_callback:
            self._on_changed_callback()

    def add_row(self, values):
        """添加一行"""
        return self.insert('', 'end', values=values)

    def get_all_rows(self) -> List[List[str]]:
        """获取所有行数据"""
        rows = []
        for item in self.get_children():
            row = [self.set(item, col) for col in self._columns]
            rows.append(row)
        return rows

    def clear(self):
        """清空所有行"""
        for item in self.get_children():
            self.delete(item)

    def set_on_changed(self, callback):
        self._on_changed_callback = callback


class ScrollableFrame(ttk.Frame):
    """可滚动的 Frame 容器"""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self.canvas = tk.Canvas(self, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.inner_frame = ttk.Frame(self.canvas)

        self.inner_frame.bind('<Configure>',
                              lambda e: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas_frame = self.canvas.create_window((0, 0), window=self.inner_frame, anchor='nw',
                                                       tags='inner')
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.canvas.bind('<Configure>', self._on_canvas_resize)
        # 滚轮绑定：Canvas、inner_frame 及其所有子控件
        for w in (self.canvas, self.inner_frame):
            w.bind('<MouseWheel>', self._on_mousewheel)
            w.bind('<Button-4>', lambda e: self.canvas.yview_scroll(-1, 'units'))
            w.bind('<Button-5>', lambda e: self.canvas.yview_scroll(1, 'units'))
        # 延迟递归绑定所有子控件（等待 UI 构建完成后）
        self.after(200, self._bind_all_descendants)

    def _bind_all_descendants(self):
        """递归为 inner_frame 的所有后代控件绑定滚轮"""
        def _bind_recursive(widget):
            widget.bind('<MouseWheel>', self._on_mousewheel, add='+')
            widget.bind('<Button-4>',
                        lambda e: self.canvas.yview_scroll(-1, 'units'), add='+')
            widget.bind('<Button-5>',
                        lambda e: self.canvas.yview_scroll(1, 'units'), add='+')
            for child in widget.winfo_children():
                _bind_recursive(child)
        _bind_recursive(self.inner_frame)

    def _on_canvas_resize(self, event):
        self.canvas.itemconfig('inner', width=event.width)

    def _on_mousewheel(self, event):
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), 'units')


# ==================== 标定数据 ====================

@dataclass
class Calibration:
    """图像→mm 坐标标定"""
    origin_px: tuple[float, float] | None = None   # 原点在图片上的像素坐标
    x_point_px: tuple[float, float] | None = None  # X+ 方向点在图片上的像素坐标
    x_distance_mm: float = 0.0                      # X+ 点对应的 mm 距离

    @property
    def is_valid(self) -> bool:
        return self.origin_px is not None and self.x_point_px is not None and self.x_distance_mm > 0

    def px_to_mm(self, px: float, py: float) -> tuple[float, float]:
        """图片像素 → mm 坐标"""
        if not self.is_valid:
            return px, py
        ox, oy = self.origin_px
        xx, xy = self.x_point_px
        x_len = math.hypot(xx - ox, xy - oy)
        if x_len < 1e-6:
            return px, py
        xdx, xdy = (xx - ox) / x_len, (xy - oy) / x_len
        ydx, ydy = -xdy, xdx  # Y = X 逆时针90°
        scale = self.x_distance_mm / x_len  # mm/px
        dx, dy = px - ox, py - oy
        return dx * xdx * scale + dy * xdy * scale, dx * ydx * scale + dy * ydy * scale

    def mm_to_px(self, mx: float, my: float) -> tuple[float, float]:
        """mm 坐标 → 图片像素（逆变换）"""
        if not self.is_valid:
            return mx, my
        ox, oy = self.origin_px
        xx, xy = self.x_point_px
        x_len = math.hypot(xx - ox, xy - oy)
        if x_len < 1e-6:
            return mx, my
        xdx, xdy = (xx - ox) / x_len, (xy - oy) / x_len
        ydx, ydy = -xdy, xdx
        inv_scale = x_len / self.x_distance_mm  # px/mm
        dx = (mx * xdx + my * ydx) * inv_scale
        dy = (mx * xdy + my * ydy) * inv_scale
        return ox + dx, oy + dy

    def to_dict(self) -> dict:
        return {
            'origin_px': list(self.origin_px) if self.origin_px else None,
            'x_point_px': list(self.x_point_px) if self.x_point_px else None,
            'x_distance_mm': self.x_distance_mm,
        }

    @classmethod
    def from_dict(cls, d: dict) -> 'Calibration':
        return cls(
            origin_px=tuple(d['origin_px']) if d.get('origin_px') else None,
            x_point_px=tuple(d['x_point_px']) if d.get('x_point_px') else None,
            x_distance_mm=d.get('x_distance_mm', 0.0),
        )


# ==================== 区域编辑器画布 ====================

class RegionEditor(ttk.Frame):
    """基于 Canvas 的图像描边/区域编辑组件"""

    COLORS = {
        'boundary': '#1a73e8',
        'edge': '#34a853',
        'hole': '#ea4335',
        'vertex': '#1a73e8',
        'vertex_fill': '#1a73e8',
        'hole_fill': '#ea4335',
        'hole_safe': '#ea4335',
    }

    def __init__(self, master, on_vertex_added=None, on_hole_added=None, **kwargs):
        super().__init__(master, **kwargs)
        self._on_vertex_added_callback = on_vertex_added
        self._on_hole_added_callback = on_hole_added

        self.vertices: List[Point2D] = []
        self.holes: List[ScrewHole] = []
        self.safe_margin: float = 2.0
        self.hole_diameter: float = 5.0
        self.edit_mode: str = 'draw'  # 'draw', 'hole', 'pan', 'calibrate'
        self._orig_image: Image.Image | None = None
        self._image_path: str | None = None  # 当前加载的图片路径（用于持久化）
        self.calibration = Calibration()
        self._calib_step: int = 0  # 标定步骤: 0=等待原点, 1=等待X+点
        self._undo_stack: list = []  # [(vertices_snapshot, holes_snapshot, calib_snapshot)]
        self._display_image: Image.Image | None = None  # 当前缩放后的 PIL 图片
        self._photo = None
        self._zoom_level: float = 1.0
        self._pan_start = None
        self._img_item_id = None

        # Canvas
        self.canvas = tk.Canvas(self, bg='#fafbfc', highlightthickness=1,
                                highlightbackground='#ddd')
        self.canvas.pack(fill=tk.BOTH, expand=True)

        # Mouse bindings
        self.canvas.bind('<Button-1>', self._on_click)
        self.canvas.bind('<B1-Motion>', self._on_drag)
        self.canvas.bind('<ButtonRelease-1>', self._on_release)
        self.canvas.bind('<Button-2>', self._on_pan_start)        # 中键按下开始平移
        self.canvas.bind('<B2-Motion>', self._on_pan_drag)        # 中键拖动平移
        self.canvas.bind('<MouseWheel>', self._on_mousewheel)
        self.canvas.bind('<Button-4>', lambda e: self._on_mousewheel_alt(e, 1))
        self.canvas.bind('<Button-5>', lambda e: self._on_mousewheel_alt(e, -1))
        self.canvas.bind('<Configure>', self._on_canvas_resize)

        self._drag_mode = None  # None, 'draw_vertex', 'pan'

    def load_image(self, image_path: str) -> bool:
        """加载背景图片并自适应缩放；自动恢复标定数据"""
        try:
            self._orig_image = Image.open(image_path)
            self._image_path = image_path
            self._zoom_level = 1.0
            self.canvas.delete('all')
            self._fit_image_to_canvas()

            # 尝试加载持久化标定
            calib_path = image_path + '.calib.json'
            if os.path.exists(calib_path):
                try:
                    import json
                    with open(calib_path, 'r', encoding='utf-8') as f:
                        self.calibration = Calibration.from_dict(json.load(f))
                except Exception:
                    self.calibration = Calibration()
            else:
                self.calibration = Calibration()
            self._calib_step = 0

            self._redraw_all()
            return True
        except Exception as e:
            return False

    def _on_canvas_resize(self, event):
        """Canvas 尺寸变化时重新适配图片并重绘叠层"""
        if self._orig_image is not None:
            self._fit_image_to_canvas()
            self._redraw_all()

    def _fit_image_to_canvas(self):
        """将原始图片按 Canvas 可视区域等比例缩放"""
        if self._orig_image is None:
            return
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 10 or ch < 10:
            return  # Canvas 尚未就绪

        iw, ih = self._orig_image.size
        # fit_scale: 使图片恰好填满 Canvas 的缩放比
        margin = 10
        fit_scale = min((cw - margin * 2) / iw, (ch - margin * 2) / ih)
        # 实际缩放 = 适配缩放 × 用户缩放倍率
        scale = fit_scale * self._zoom_level
        new_w, new_h = int(iw * scale), int(ih * scale)
        new_w, new_h = max(new_w, 1), max(new_h, 1)

        if self._display_image and new_w == self._display_image.width and new_h == self._display_image.height:
            return  # 尺寸无变化

        self._display_image = self._orig_image.resize((new_w, new_h), Image.LANCZOS)
        self._photo = ImageTk.PhotoImage(self._display_image)

        # 居中显示；若图片大于 Canvas 则左上角对齐（可滚动查看）
        ox = max(0, (cw - new_w) // 2)
        oy = max(0, (ch - new_h) // 2)

        if self._img_item_id:
            self.canvas.delete(self._img_item_id)
        self._img_item_id = self.canvas.create_image(
            ox, oy, anchor='nw', image=self._photo, tags='bg'
        )
        self.canvas.tag_lower('bg')
        # scrollregion = 图片实际区域，放大后超出 Canvas 可滚动查看
        self.canvas.configure(scrollregion=(0, 0, max(cw, ox + new_w), max(ch, oy + new_h)))

    def clear_all(self):
        """清除所有"""
        self.vertices = []
        self.holes = []
        self._zoom_level = 1.0
        self._orig_image = None
        self._image_path = None
        self._display_image = None
        self._photo = None
        self._img_item_id = None
        self.calibration = Calibration()
        self._calib_step = 0
        self._undo_stack.clear()
        self.canvas.delete('all')

    def _img_to_canvas(self, x: float, y: float) -> tuple[float, float]:
        """图片坐标 → Canvas 坐标"""
        if self._orig_image is None:
            return x, y
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        iw, ih = self._orig_image.size
        margin = 10
        fit_scale = min((cw - margin * 2) / iw, (ch - margin * 2) / ih)
        scale = fit_scale * self._zoom_level
        dw, dh = int(iw * scale), int(ih * scale)
        ox = max(0, (cw - dw) // 2)
        oy = max(0, (ch - dh) // 2)
        return ox + x * scale, oy + y * scale

    def _canvas_to_img(self, cx: float, cy: float) -> tuple[float, float]:
        """Canvas 坐标 → 图片坐标"""
        if self._orig_image is None:
            return cx, cy
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        iw, ih = self._orig_image.size
        margin = 10
        fit_scale = min((cw - margin * 2) / iw, (ch - margin * 2) / ih)
        scale = fit_scale * self._zoom_level
        dw, dh = int(iw * scale), int(ih * scale)
        ox = max(0, (cw - dw) // 2)
        oy = max(0, (ch - dh) // 2)
        return (cx - ox) / scale, (cy - oy) / scale

    def _push_undo(self):
        """保存当前快照到撤销栈"""
        import copy
        snap = (
            copy.deepcopy(self.vertices),
            copy.deepcopy(self.holes),
            copy.deepcopy(self.calibration),
        )
        self._undo_stack.append(snap)
        if len(self._undo_stack) > 50:  # 限制栈深度
            self._undo_stack.pop(0)

    def undo(self) -> bool:
        """撤销上一步操作，返回是否成功"""
        if not self._undo_stack:
            return False
        snap = self._undo_stack.pop()
        self.vertices, self.holes, self.calibration = snap
        self._redraw_all()
        return True

    def add_vertex(self, x: float, y: float):
        """添加一个顶点（x, y 为图片坐标，标定后自动转 mm）"""
        self._push_undo()
        mm_x, mm_y = self.calibration.px_to_mm(x, y)
        self.vertices.append(Point2D(mm_x, mm_y))
        self._redraw_all()
        if self._on_vertex_added_callback:
            self._on_vertex_added_callback(mm_x, mm_y)

    def set_vertices(self, vertices: List[Point2D]):
        """设置所有顶点"""
        self.vertices = vertices.copy()
        self._redraw_all()

    def get_vertices(self) -> List[Point2D]:
        return self.vertices.copy()

    def set_holes(self, holes: List[ScrewHole], safe_margin: float):
        """设置螺钉孔"""
        self.holes = holes
        self.safe_margin = safe_margin
        self._redraw_all()

    def _redraw_all(self):
        """重绘所有图形元素"""
        # 保留背景图片
        all_items = self.canvas.find_all()
        for item_id in all_items:
            tags = self.canvas.gettags(item_id)
            if 'bg' not in tags:
                self.canvas.delete(item_id)
        self._draw_calibration()
        self._draw_edges()
        self._draw_vertices()
        self._draw_holes()

    def _draw_calibration(self):
        """绘制标定标记（原点十字 + X/Y 轴箭头）"""
        if not self.calibration.origin_px:
            if self.edit_mode == 'calibrate':
                hint = "请点击图片上的原点" if self._calib_step == 0 else "请点击 X+ 方向点"
                cw = self.canvas.winfo_width()
                self.canvas.create_text(cw // 2, 25, text=f"标定 — {hint}",
                                        fill='#1a73e8', font=('Arial', 13, 'bold'),
                                        tags='calib_hint')
            return

        ox, oy = self._img_to_canvas(*self.calibration.origin_px)
        # 原点十字
        r = 12
        self.canvas.create_line(ox - r, oy, ox + r, oy, fill='#1a73e8', width=2, tags='calib')
        self.canvas.create_line(ox, oy - r, ox, oy + r, fill='#1a73e8', width=2, tags='calib')
        self.canvas.create_text(ox + 15, oy - 15, text='O(0,0)', fill='#1a73e8',
                                font=('Arial', 9, 'bold'), anchor='sw', tags='calib')

        if self.calibration.x_point_px:
            xx, xy = self._img_to_canvas(*self.calibration.x_point_px)
            # X 轴箭头
            self.canvas.create_line(ox, oy, xx, xy, fill='#dc3545', width=2,
                                    arrow=tk.LAST, tags='calib')
            self.canvas.create_text(xx + 8, xy, text=f'X+ ({self.calibration.x_distance_mm:.0f}mm)',
                                    fill='#dc3545', font=('Arial', 9, 'bold'),
                                    anchor='w', tags='calib')
            # Y 轴 = X 轴逆时针 90°（Canvas 坐标）
            dx, dy = xx - ox, xy - oy
            yx, yy = ox - dy, oy + dx
            self.canvas.create_line(ox, oy, yx, yy, fill='#28a745', width=2,
                                    arrow=tk.LAST, tags='calib')
            self.canvas.create_text(yx + 8, yy, text='Y+', fill='#28a745',
                                    font=('Arial', 9, 'bold'), anchor='w', tags='calib')

    def _draw_edges(self):
        """绘制多边形边"""
        n = len(self.vertices)
        if n < 2:
            return
        for i in range(n):
            p1 = self.vertices[i]
            p2 = self.vertices[(i + 1) % n]
            cx1, cy1 = self._mm_to_canvas(p1.x, p1.y)
            cx2, cy2 = self._mm_to_canvas(p2.x, p2.y)
            self.canvas.create_line(
                cx1, cy1, cx2, cy2,
                fill=self.COLORS['edge'], width=2, tags='edge'
            )

    def _draw_vertices(self):
        """绘制顶点"""
        for i, p in enumerate(self.vertices):
            r = 5
            cx, cy = self._mm_to_canvas(p.x, p.y)
            self.canvas.create_oval(
                cx - r, cy - r, cx + r, cy + r,
                outline=self.COLORS['boundary'], fill=self.COLORS['vertex_fill'],
                width=2, tags='vertex'
            )
            self.canvas.create_text(
                cx + 8, cy - 8, text=str(i + 1),
                fill='#333', font=('Arial', 8, 'bold'), tags='vertex'
            )

    def _draw_holes(self):
        """绘制螺钉孔"""
        if not self.holes:
            return
        scale = self._get_current_scale()
        for hole in self.holes:
            safe_r = hole.safe_zone_radius(self.safe_margin)
            cx, cy = self._mm_to_canvas(hole.x, hole.y)
            sr = safe_r * scale
            self.canvas.create_oval(
                cx - sr, cy - sr, cx + sr, cy + sr,
                outline=self.COLORS['hole_safe'], dash=(4, 4), width=1.5, tags='hole'
            )
            hr = hole.radius * scale
            self.canvas.create_oval(
                cx - hr, cy - hr, cx + hr, cy + hr,
                outline=self.COLORS['hole'], fill=self.COLORS['hole_fill'],
                width=2, tags='hole'
            )
            self.canvas.create_text(
                cx, cy - hr - 8, text=f'φ{hole.diameter:.0f}',
                fill='#666', font=('Arial', 7), tags='hole'
            )

    def _mm_to_canvas(self, mx: float, my: float) -> tuple[float, float]:
        """mm 坐标 → Canvas 坐标"""
        px, py = self.calibration.mm_to_px(mx, my)
        return self._img_to_canvas(px, py)

    def _get_current_scale(self) -> float:
        """获取当前图片→Canvas 缩放比"""
        if self._orig_image is None:
            return 1.0
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        iw, ih = self._orig_image.size
        margin = 10
        fit_scale = min((cw - margin * 2) / iw, (ch - margin * 2) / ih)
        return fit_scale * self._zoom_level

    def _on_click(self, event):
        """左键点击"""
        cx = self.canvas.canvasx(event.x)
        cy = self.canvas.canvasy(event.y)
        img_x, img_y = self._canvas_to_img(cx, cy)

        if self.edit_mode == 'draw':
            self.add_vertex(img_x, img_y)
        elif self.edit_mode == 'hole':
            self.add_hole(img_x, img_y)
        elif self.edit_mode == 'calibrate':
            self._calibrate_click(img_x, img_y)
        elif self.edit_mode == 'pan':
            self.canvas.scan_mark(event.x, event.y)
            self._drag_mode = 'pan'

    def _calibrate_click(self, img_x: float, img_y: float):
        """标定模式点击处理（两步标定）"""
        if self._calib_step == 0:
            self._push_undo()
            self.calibration.origin_px = (img_x, img_y)
            self._calib_step = 1
            self._redraw_all()
        elif self._calib_step == 1:
            self.calibration.x_point_px = (img_x, img_y)
            dist = simpledialog.askfloat("标定 X+ 方向",
                                         f"请输入从原点到该点的 X 方向距离 (mm):",
                                         minvalue=0.1, initialvalue=220.0,
                                         parent=self.winfo_toplevel())
            if dist is None:
                self._calib_step = 0
                self.calibration.origin_px = None
                self._redraw_all()
                return
            self.calibration.x_distance_mm = dist
            self._calib_step = 0

            # 将现有的顶点和孔从像素坐标转换为 mm（标定前它们是像素值）
            if self.vertices:
                # 用新的标定参数重新转换已有顶点
                # 注意：old_vertices 存的是标定前 px_to_mm 的结果（可能仍是像素值）
                # 这里我们保留它们的当前值——如果用户先标定再描边则无需转换
                pass

            # 持久化保存
            if self._image_path:
                calib_path = self._image_path + '.calib.json'
                try:
                    with open(calib_path, 'w', encoding='utf-8') as f:
                        json.dump(self.calibration.to_dict(), f, indent=2)
                except Exception:
                    pass

            self._redraw_all()

    def _on_drag(self, event):
        """左键拖动"""
        if self._drag_mode == 'pan':
            self.canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_release(self, event):
        """鼠标释放"""
        self._drag_mode = None

    def _on_pan_start(self, event):
        """中键按下 — 任意模式下都可平移"""
        self.canvas.scan_mark(event.x, event.y)
        self._drag_mode = 'pan_middle'

    def _on_pan_drag(self, event):
        """中键拖动平移"""
        if self._drag_mode == 'pan_middle':
            self.canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_mousewheel(self, event):
        """鼠标滚轮缩放 (Windows/Mac) — 调整图片缩放级别后重新适配"""
        if event.delta and self._orig_image is not None:
            self._zoom_level *= 1.1 if event.delta > 0 else 0.9
            self._zoom_level = max(0.1, min(self._zoom_level, 10.0))
            self._fit_image_to_canvas()
            self._redraw_all()

    def _on_mousewheel_alt(self, event, direction):
        """鼠标滚轮缩放 (Linux)"""
        if self._orig_image is not None:
            self._zoom_level *= 1.1 if direction > 0 else 0.9
            self._zoom_level = max(0.1, min(self._zoom_level, 10.0))
            self._fit_image_to_canvas()
            self._redraw_all()

    def add_hole(self, x: float, y: float):
        """在图片坐标 (x, y) 处添加一个螺钉孔（标定后自动转 mm）"""
        self._push_undo()
        mm_x, mm_y = self.calibration.px_to_mm(x, y)
        hole = ScrewHole(mm_x, mm_y, self.hole_diameter)
        self.holes.append(hole)
        self._redraw_all()
        if self._on_hole_added_callback:
            self._on_hole_added_callback(mm_x, mm_y, self.hole_diameter)

    def set_edit_mode(self, mode: str):
        """设置编辑模式: 'draw', 'hole', 'calibrate', 'pan'"""
        self.edit_mode = mode
        if mode == 'calibrate':
            self._calib_step = 0  # 每次都从头开始标定
        self._redraw_all()

    def draw_path_overlay(self, path: List[PathPoint], params: CoatingParams):
        """在 Canvas 上叠加绘制涂敷路径（mm 坐标）"""
        self.canvas.delete('path_overlay')
        if not path:
            return

        # 有效边界（虚线）
        offset_region = params.region.offset_inward(
            params.bead_width / 2 + params.boundary_margin)
        if offset_region.is_valid():
            verts = offset_region.vertices
            n = len(verts)
            for i in range(n):
                cx1, cy1 = self._mm_to_canvas(verts[i].x, verts[i].y)
                cx2, cy2 = self._mm_to_canvas(verts[(i+1)%n].x, verts[(i+1)%n].y)
                self.canvas.create_line(cx1, cy1, cx2, cy2, fill='#34a853',
                                        dash=(6, 4), width=1, tags='path_overlay')

        # 涂敷段（橙色粗线）
        for i in range(len(path) - 1):
            p1, p2 = path[i], path[i + 1]
            if p1.action == 'coating' and p2.action == 'coating':
                cx1, cy1 = self._mm_to_canvas(p1.x, p1.y)
                cx2, cy2 = self._mm_to_canvas(p2.x, p2.y)
                self.canvas.create_line(cx1, cy1, cx2, cy2, fill='#FF6B35',
                                        width=3, capstyle='round', tags='path_overlay')

        # 空移段（青色虚线）
        for i in range(len(path) - 1):
            p1, p2 = path[i], path[i + 1]
            if p1.action in ('coating', 'move', 'retract', 'approach') and \
               p2.action in ('coating', 'move', 'retract', 'approach'):
                if not (p1.action == 'coating' and p2.action == 'coating'):
                    cx1, cy1 = self._mm_to_canvas(p1.x, p1.y)
                    cx2, cy2 = self._mm_to_canvas(p2.x, p2.y)
                    self.canvas.create_line(cx1, cy1, cx2, cy2, fill='#4ECDC4',
                                            width=1.5, dash=(4, 3), tags='path_overlay')

        # 起点标记
        first_coating = next((p for p in path if p.action == 'coating'), None)
        if first_coating:
            cx, cy = self._mm_to_canvas(first_coating.x, first_coating.y)
            r = 6
            self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r,
                                    fill='#28a745', outline='#1e7e34',
                                    width=2, tags='path_overlay')
            self.canvas.create_text(cx + 10, cy - 10, text='Start',
                                    fill='#28a745', font=('Arial', 8, 'bold'),
                                    tags='path_overlay')

        # 孔位
        scale = self._get_current_scale()
        for hole in params.holes:
            safe_r = hole.safe_zone_radius(params.safe_margin)
            cx, cy = self._mm_to_canvas(hole.x, hole.y)
            sr = safe_r * scale
            self.canvas.create_oval(cx - sr, cy - sr, cx + sr, cy + sr,
                                    outline='#ea4335', dash=(3, 3), width=1.5,
                                    tags='path_overlay')
            hr = hole.radius * scale
            self.canvas.create_oval(cx - hr, cy - hr, cx + hr, cy + hr,
                                    fill='#333', outline='#111', width=1,
                                    tags='path_overlay')


# ==================== 主应用窗口 ====================

class CoatingPathGeneratorApp:
    """主应用程序 - Tkinter 版"""

    # ── 配色方案 ──
    PALETTE = {
        'bg': '#f0f2f5',
        'panel_bg': '#ffffff',
        'primary': '#1a73e8',
        'success': '#28a745',
        'danger': '#dc3545',
        'warning': '#ffc107',
        'info': '#17a2b8',
        'secondary': '#6c757d',
        'text': '#333333',
        'text_light': '#666666',
        'border': '#dee2e6',
        'header_bg': '#e8f4fd',
    }

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("硅脂涂敷路径生成器 v2.0 — By 王瑞祥")
        self.root.geometry("1600x950")
        self.root.minsize(1200, 700)
        self.root.configure(bg=self.PALETTE['bg'])

        self.current_params = CoatingParams()
        self.current_path: List[PathPoint] = []
        self._suppress_updates = False

        self._setup_styles()
        self._build_ui()
        self._connect_signals()
        self._load_default_holes()
        self._update_status("就绪 - 加载图像或输入顶点来定义区域")

    # ── 样式配置 ──

    def _setup_styles(self):
        style = ttk.Style()
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass

        # 基础配置
        style.configure('TFrame', background=self.PALETTE['bg'])
        style.configure('TLabel', background=self.PALETTE['bg'], foreground=self.PALETTE['text'])
        style.configure('TLabelframe', background=self.PALETTE['panel_bg'], relief='groove',
                        borderwidth=1)
        style.configure('TLabelframe.Label', background=self.PALETTE['panel_bg'],
                        foreground=self.PALETTE['text'], font=('', 10, 'bold'))
        style.configure('TEntry', fieldbackground='white', borderwidth=1, relief='solid')
        style.configure('TCombobox', fieldbackground='white', borderwidth=1)

        # 按钮样式
        style.configure('Primary.TButton', background=self.PALETTE['primary'],
                        foreground='white', borderwidth=0, padding=(16, 8), font=('', 9, 'bold'))
        style.map('Primary.TButton', background=[('active', '#1557b0')])

        style.configure('Success.TButton', background=self.PALETTE['success'],
                        foreground='white', borderwidth=0, padding=(16, 8), font=('', 9, 'bold'))
        style.map('Success.TButton', background=[('active', '#1e7e34')])

        style.configure('Danger.TButton', background=self.PALETTE['danger'],
                        foreground='white', borderwidth=0, padding=(12, 6))
        style.map('Danger.TButton', background=[('active', '#c82333')])

        style.configure('Secondary.TButton', background=self.PALETTE['secondary'],
                        foreground='white', borderwidth=0, padding=(12, 6))
        style.map('Secondary.TButton', background=[('active', '#5a6268')])

        style.configure('Info.TButton', background=self.PALETTE['info'],
                        foreground='white', borderwidth=0, padding=(12, 8))
        style.map('Info.TButton', background=[('active', '#138496')])

        style.configure('Warning.TButton', background=self.PALETTE['warning'],
                        foreground='#333', borderwidth=0, padding=(12, 6))
        style.map('Warning.TButton', background=[('active', '#e0a800')])

        # Treeview 样式
        style.configure('Treeview', background='white', fieldbackground='white',
                        rowheight=26, borderwidth=1)
        style.configure('Treeview.Heading', background=self.PALETTE['header_bg'],
                        foreground=self.PALETTE['text'], font=('', 9, 'bold'),
                        padding=(6, 4))
        style.map('Treeview.Heading', background=[('active', '#d0e4f7')])

        # 标题样式
        style.configure('Title.TLabel', foreground=self.PALETTE['primary'],
                        font=('', 13, 'bold'), background=self.PALETTE['bg'])
        style.configure('Hint.TLabel', foreground=self.PALETTE['text_light'],
                        font=('', 9), background='#f0f2f5')
        style.configure('Stats.TLabel', background='#e8f4fd', foreground=self.PALETTE['text'],
                        font=('', 10), padding=10, relief='solid', borderwidth=1)

        # Labelframe 内部面板
        style.configure('Panel.TFrame', background=self.PALETTE['panel_bg'])

    # ── UI 构建 ──

    def _build_ui(self):
        # 主布局：两栏 PanedWindow（左配置 + 右画布/预览）
        self.paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self.paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 左面板 - 配置参数
        left_panel = self._build_left_panel()
        self.paned.add(left_panel, weight=0)

        # 右面板 - 画布 + 路径预览 + 程序预览（合并原中间和右侧面板）
        right_panel = self._build_main_panel()
        self.paned.add(right_panel, weight=1)

        # 状态栏
        self.status_var = tk.StringVar(value="就绪")
        status_bar = ttk.Frame(self.root, relief='sunken', borderwidth=1)
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)
        ttk.Label(status_bar, textvariable=self.status_var, padding=(10, 4),
                  font=('', 9)).pack(side=tk.LEFT, fill=tk.X)

    def _build_left_panel(self):
        """构建左侧配置面板"""
        outer = ttk.Frame(self.paned, width=420)
        scroll = ScrollableFrame(outer)
        scroll.pack(fill=tk.BOTH, expand=True)
        panel = scroll.inner_frame

        # 标题
        ttk.Label(panel, text="⚙ 配置", style='Title.TLabel').pack(anchor='w', pady=(0, 10))

        # ── 区域定义 ──
        group_region = ttk.Labelframe(panel, text=" 区域定义 ", padding=10)
        group_region.pack(fill=tk.X, pady=(0, 8))

        btn_row1 = ttk.Frame(group_region)
        btn_row1.pack(fill=tk.X, pady=(0, 5))
        self.btn_load_image = ttk.Button(btn_row1, text="📷 加载图像", style='Secondary.TButton',
                                         command=self._load_image)
        self.btn_load_image.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_clear_region = ttk.Button(btn_row1, text="🗑 清除", style='Danger.TButton',
                                           command=self._clear_region)
        self.btn_clear_region.pack(side=tk.LEFT)

        ttk.Label(group_region, text="顶点 (按顺序连接):", font=('', 9)).pack(anchor='w')
        self.table_vertices = EditableTreeview(
            group_region, columns=['x', 'y'],
            column_names=['X (mm)', 'Y (mm)'],
            col_widths=[120, 120],
            on_changed=self._on_vertex_table_changed,
            height=6
        )
        self.table_vertices.pack(fill=tk.X, pady=(3, 5))

        btn_row2 = ttk.Frame(group_region)
        btn_row2.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(btn_row2, text="+ 添加", style='Secondary.TButton',
                   command=self._add_vertex_row).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(btn_row2, text="- 删除", style='Secondary.TButton',
                   command=self._del_vertex_row).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(btn_row2, text="📥 导入CSV", style='Secondary.TButton',
                   command=self._import_csv).pack(side=tk.LEFT)

        self.spin_boundary_margin = FloatSpinbox(
            group_region, label="边界边距:", default=1.5, from_=0, to=20,
            increment=0.5, decimals=1, suffix='mm', width=7
        )
        self.spin_boundary_margin.pack(fill=tk.X, pady=(5, 0))

        # ── 涂敷参数 ──
        group_coating = ttk.Labelframe(panel, text=" 涂敷参数 ", padding=10)
        group_coating.pack(fill=tk.X, pady=(0, 8))

        self.spin_bead = FloatSpinbox(
            group_coating, label="条带宽度:", default=3.0, from_=0.1, to=50,
            increment=0.5, decimals=1, suffix='mm', width=7
        )
        self.spin_bead.pack(fill=tk.X, pady=(0, 5))

        self.spin_spacing = FloatSpinbox(
            group_coating, label="条带间距:", default=5.0, from_=0.1, to=100,
            increment=0.5, decimals=1, suffix='mm', width=7
        )
        self.spin_spacing.pack(fill=tk.X, pady=(0, 5))

        self.spin_speed = FloatSpinbox(
            group_coating, label="涂敷速度:", default=3.0, from_=0.1, to=500,
            increment=1.0, decimals=1, suffix='mm/s', width=7
        )
        self.spin_speed.pack(fill=tk.X, pady=(0, 5))

        self.label_coverage = ttk.Label(group_coating, text="覆盖率: 60.0%",
                                        foreground=self.PALETTE['success'],
                                        font=('', 10, 'bold'))
        self.label_coverage.pack(anchor='w')

        # ── 填充策略 ──
        group_fill = ttk.Labelframe(panel, text=" 填充策略 ", padding=10)
        group_fill.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(group_fill, text="路径模式:").pack(anchor='w')
        self.combo_pattern = ttk.Combobox(group_fill, state='readonly', width=30)
        pattern_choices = PathPattern.choices()
        self.combo_pattern['values'] = list(pattern_choices.values())
        self.combo_pattern.current(0)
        self.combo_pattern.pack(fill=tk.X, pady=(2, 5))

        self.check_auto_angle = tk.BooleanVar(value=True)
        ttk.Checkbutton(group_fill, text="自动优化角度",
                        variable=self.check_auto_angle,
                        command=self._toggle_angle_input).pack(anchor='w')

        self.spin_fill_angle = FloatSpinbox(
            group_fill, label="填充角度:", default=0.0, from_=0, to=180,
            increment=5.0, decimals=1, suffix='deg', width=7
        )
        self.spin_fill_angle.pack(fill=tk.X, pady=(2, 5))
        self.spin_fill_angle.entry.configure(state='disabled')

        # ── Z 轴高度 ──
        group_z = ttk.Labelframe(panel, text=" Z 轴高度 ", padding=10)
        group_z.pack(fill=tk.X, pady=(0, 8))

        self.spin_z_coating = FloatSpinbox(
            group_z, label="涂敷 Z:", default=-1.5, from_=-50, to=50,
            increment=0.5, decimals=1, suffix='mm', width=7
        )
        self.spin_z_coating.pack(fill=tk.X, pady=(0, 5))

        self.spin_z_safe = FloatSpinbox(
            group_z, label="安全 Z:", default=10.0, from_=0, to=200,
            increment=1.0, decimals=1, suffix='mm', width=7
        )
        self.spin_z_safe.pack(fill=tk.X, pady=(0, 5))

        self.spin_z_approach = FloatSpinbox(
            group_z, label="接近 Z:", default=2.0, from_=0, to=100,
            increment=0.5, decimals=1, suffix='mm', width=7
        )
        self.spin_z_approach.pack(fill=tk.X)

        # ── 螺钉孔 ──
        group_holes = ttk.Labelframe(panel, text=" 螺钉孔 ", padding=10)
        group_holes.pack(fill=tk.X, pady=(0, 8))

        self.table_holes = EditableTreeview(
            group_holes, columns=['x', 'y', 'd'],
            column_names=['X (mm)', 'Y (mm)', '直径 (mm)'],
            col_widths=[90, 90, 90],
            on_changed=self._on_hole_table_changed,
            height=4
        )
        self.table_holes.pack(fill=tk.X, pady=(3, 5))

        btn_holes = ttk.Frame(group_holes)
        btn_holes.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(btn_holes, text="+ 添加", style='Secondary.TButton',
                   command=self._add_hole).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(btn_holes, text="- 删除", style='Secondary.TButton',
                   command=self._del_hole).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(btn_holes, text="清空", style='Danger.TButton',
                   command=self._clear_holes).pack(side=tk.LEFT)

        self.spin_safe_margin = FloatSpinbox(
            group_holes, label="安全边距:", default=2.0, from_=0, to=50,
            increment=0.5, decimals=1, suffix='mm', width=7
        )
        self.spin_safe_margin.pack(fill=tk.X)

        # 避让策略（与孔洞设置关联，放在螺钉孔组内）
        ttk.Label(group_holes, text="避让策略:").pack(anchor='w', pady=(5, 0))
        self.combo_strategy = ttk.Combobox(group_holes, state='readonly', width=30)
        strategy_choices = AvoidStrategy.choices()
        self.combo_strategy['values'] = list(strategy_choices.values())
        self.combo_strategy.current(0)
        self.combo_strategy.pack(fill=tk.X, pady=(2, 0))

        # ── 工艺参数 ──
        group_process = ttk.Labelframe(panel, text=" 工艺参数 ", padding=10)
        group_process.pack(fill=tk.X, pady=(0, 8))

        self.spin_pre_dwell = FloatSpinbox(
            group_process, label="预压延时:", default=0.5, from_=0, to=10,
            increment=0.1, decimals=2, suffix='s', width=7
        )
        self.spin_pre_dwell.pack(fill=tk.X, pady=(0, 5))

        self.spin_post_dwell = FloatSpinbox(
            group_process, label="收胶延时:", default=0.3, from_=0, to=10,
            increment=0.1, decimals=2, suffix='s', width=7
        )
        self.spin_post_dwell.pack(fill=tk.X)

        return outer

    def _build_main_panel(self):
        """构建右侧主面板：画布 + 路径叠加预览 + 信息栏 + 程序预览"""
        panel = ttk.Frame(self.paned)
        panel.configure(style='Panel.TFrame')

        # ── 标题行 ──
        header = ttk.Frame(panel)
        header.configure(style='Panel.TFrame')
        header.pack(fill=tk.X, padx=10, pady=(10, 2))
        ttk.Label(header, text="📐 区域编辑器 & 路径预览", style='Title.TLabel',
                  background=self.PALETTE['panel_bg']).pack(side=tk.LEFT)
        ttk.Label(header, text="滚轮缩放 | 中键平移 | 描边模式点击添加顶点",
                  style='Hint.TLabel', background=self.PALETTE['panel_bg']).pack(side=tk.RIGHT)

        # ── 画布（图像 + 路径叠加） ──
        self.region_editor = RegionEditor(panel,
                                          on_vertex_added=self._on_editor_vertex_added,
                                          on_hole_added=self._on_editor_hole_added)
        self.region_editor.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 5))

        # ── 统计信息栏 ──
        self.stats_label = ttk.Label(panel,
                                     text="涂敷长度: -- mm | 覆盖率: --% | 点数: --",
                                     style='Stats.TLabel')
        self.stats_label.pack(fill=tk.X, padx=10, pady=(0, 5))

        # ── 底部工具栏 ──
        toolbar = ttk.Frame(panel)
        toolbar.configure(style='Panel.TFrame')
        toolbar.pack(fill=tk.X, padx=10, pady=(0, 5))

        # 左侧：撤销
        self.btn_undo_vertex = ttk.Button(toolbar, text="↩ 撤销",
                                          style='Warning.TButton',
                                          command=self._undo_vertex)
        self.btn_undo_vertex.pack(side=tk.LEFT, padx=(0, 5))

        # 右侧：模式切换 + 操作按钮
        ttk.Label(toolbar, text="模式:", background=self.PALETTE['panel_bg']).pack(side=tk.LEFT, padx=(5, 2))
        self.mode_var = tk.StringVar(value='draw')
        ttk.Radiobutton(toolbar, text="描边", variable=self.mode_var,
                        value='draw', command=self._toggle_edit_mode).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Radiobutton(toolbar, text="孔洞", variable=self.mode_var,
                        value='hole', command=self._toggle_edit_mode).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Radiobutton(toolbar, text="标定", variable=self.mode_var,
                        value='calibrate', command=self._toggle_edit_mode).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Radiobutton(toolbar, text="平移", variable=self.mode_var,
                        value='pan', command=self._toggle_edit_mode).pack(side=tk.LEFT, padx=(0, 8))

        # 孔洞标点直径
        ttk.Label(toolbar, text="孔径:", background=self.PALETTE['panel_bg']).pack(side=tk.LEFT, padx=(5, 2))
        self.spin_hole_dia = FloatSpinbox(toolbar, label="", default=5.0, from_=0.5, to=50,
                                          increment=0.5, decimals=1, suffix='mm', width=5)
        self.spin_hole_dia.pack(side=tk.LEFT, padx=(0, 10))
        self.spin_hole_dia.trace_add(self._on_hole_diameter_changed)

        self.btn_preview = ttk.Button(toolbar, text="🔄 刷新预览",
                                      style='Info.TButton', command=self._update_preview)
        self.btn_preview.pack(side=tk.RIGHT, padx=(5, 0))
        self.btn_generate = ttk.Button(toolbar, text="⚡ 生成程序",
                                       style='Success.TButton', command=self._generate_program)
        self.btn_generate.pack(side=tk.RIGHT, padx=(5, 0))

        # ── 程序预览（可折叠） ──
        self._prog_visible = tk.BooleanVar(value=False)
        self.btn_toggle_prog = ttk.Button(panel, text="▶ 展开程序预览",
                                          style='Secondary.TButton',
                                          command=self._toggle_program_preview)
        self.btn_toggle_prog.pack(anchor='w', padx=10, pady=(0, 2))

        self.prog_frame = ttk.Frame(panel)
        prog_inner = ttk.Frame(self.prog_frame)
        prog_inner.pack(fill=tk.BOTH, expand=True, padx=10)
        self.text_preview = tk.Text(prog_inner, height=8, font=('Consolas', 9),
                                    bg='#f8f9fa', fg='#333', relief='solid',
                                    borderwidth=1, wrap=tk.NONE, state='disabled')
        self.text_preview.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        prog_scroll = ttk.Scrollbar(prog_inner, orient='vertical', command=self.text_preview.yview)
        prog_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.text_preview.configure(yscrollcommand=prog_scroll.set)

        return panel

    def _toggle_program_preview(self):
        """展开/折叠程序预览"""
        if self._prog_visible.get():
            self.prog_frame.pack_forget()
            self.btn_toggle_prog.configure(text="▶ 展开程序预览")
            self._prog_visible.set(False)
        else:
            self.prog_frame.pack(fill=tk.BOTH, padx=0, pady=(0, 10), expand=False)
            self.btn_toggle_prog.configure(text="▼ 收起程序预览")
            self._prog_visible.set(True)

    # ── 信号连接 ──

    def _connect_signals(self):
        """连接信号/回调"""
        # 涂敷参数变更 → 更新覆盖率标签
        self.spin_bead.trace_add(self._update_coverage_label)
        self.spin_spacing.trace_add(self._update_coverage_label)

        # 自动预览参数
        for w in [self.spin_bead, self.spin_spacing, self.spin_boundary_margin,
                   self.spin_safe_margin]:
            w.trace_add(self._update_preview)

        self.combo_pattern.bind('<<ComboboxSelected>>', lambda e: self._update_preview())
        self.combo_strategy.bind('<<ComboboxSelected>>', lambda e: self._update_preview())

        # Spinbox focus out 时也更新预览
        for spin in [self.spin_bead, self.spin_spacing, self.spin_speed,
                      self.spin_z_coating, self.spin_z_safe, self.spin_z_approach,
                      self.spin_boundary_margin, self.spin_safe_margin,
                      self.spin_pre_dwell, self.spin_post_dwell, self.spin_fill_angle]:
            spin.entry.bind('<FocusOut>', lambda e: self._update_preview(), add='+')

    def _toggle_edit_mode(self):
        """切换区域编辑器模式"""
        self.region_editor.set_edit_mode(self.mode_var.get())

    def _on_hole_diameter_changed(self):
        """孔径变更 → 同步到区域编辑器"""
        self.region_editor.hole_diameter = self.spin_hole_dia.get()

    def _on_editor_hole_added(self, x, y, diameter):
        """编辑器中点击添加孔洞 → 同步到孔洞表格"""
        self.table_holes.add_row((f"{x:.2f}", f"{y:.2f}", f"{diameter:.1f}"))
        self._update_preview()

    def _update_coverage_label(self):
        """更新覆盖率标签"""
        bead = self.spin_bead.get()
        spacing = self.spin_spacing.get()
        if spacing > 0:
            coverage = (bead / spacing) * 100
            self.label_coverage.configure(text=f"覆盖率: {coverage:.1f}%")

    def _toggle_angle_input(self):
        """切换角度输入启用状态"""
        if self.check_auto_angle.get():
            self.spin_fill_angle.entry.configure(state='disabled')
        else:
            self.spin_fill_angle.entry.configure(state='normal')

    def _update_status(self, msg):
        """更新状态栏"""
        self.status_var.set(msg)

    # ── 区域操作 ──

    def _load_image(self):
        """加载图像"""
        file_path = filedialog.askopenfilename(
            title="选择图像",
            filetypes=[("图像文件", "*.png *.jpg *.jpeg *.bmp *.tif"), ("所有文件", "*.*")]
        )
        if file_path:
            if self.region_editor.load_image(file_path):
                self._update_status(f"已加载: {os.path.basename(file_path)} - 点击描边")
            else:
                messagebox.showwarning("错误", "无法加载图像文件")

    def _clear_region(self):
        """清除区域"""
        self.region_editor.clear_all()
        self.table_vertices.clear()
        self._update_status("区域已清除")

    def _on_editor_vertex_added(self, x, y):
        """编辑器中添加顶点后同步到表格"""
        self.table_vertices.add_row((f"{x:.2f}", f"{y:.2f}"))

    def _on_vertex_table_changed(self):
        """顶点表格变更后同步到编辑器"""
        self._sync_vertices_to_editor()

    def _sync_vertices_to_editor(self):
        """从表格同步顶点到编辑器"""
        vertices = []
        for row in self.table_vertices.get_all_rows():
            try:
                x = float(row[0])
                y = float(row[1])
                vertices.append(Point2D(x, y))
            except (ValueError, IndexError):
                continue
        self.region_editor.set_vertices(vertices)

    def _add_vertex_row(self):
        """添加顶点行"""
        self.table_vertices.add_row(("0.0", "0.0"))
        self._sync_vertices_to_editor()

    def _del_vertex_row(self):
        """删除选中的顶点"""
        selection = self.table_vertices.selection()
        for item in selection:
            self.table_vertices.delete(item)
        self._sync_vertices_to_editor()

    def _import_csv(self):
        """导入 CSV"""
        file_path = filedialog.askopenfilename(
            title="导入CSV", filetypes=[("CSV文件", "*.csv"), ("所有文件", "*.*")]
        )
        if not file_path:
            return
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                self.table_vertices.clear()
                for row_data in reader:
                    if len(row_data) >= 2:
                        self.table_vertices.add_row((row_data[0].strip(), row_data[1].strip()))
            self._sync_vertices_to_editor()
            self._update_status(f"已导入 {len(self.table_vertices.get_children())} 个顶点")
        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    def _undo_vertex(self):
        """撤销上一步操作"""
        self.region_editor.undo()
        # 同步 UI
        self._sync_undo_state()

    def _sync_undo_state(self):
        """撤销后同步顶点和孔洞表格"""
        self._suppress_updates = True
        # 同步顶点
        self.table_vertices.clear()
        for v in self.region_editor.vertices:
            self.table_vertices.add_row((f"{v.x:.2f}", f"{v.y:.2f}"))
        # 同步孔洞
        self.table_holes.clear()
        for h in self.region_editor.holes:
            self.table_holes.add_row((f"{h.x:.2f}", f"{h.y:.2f}", f"{h.diameter:.1f}"))
        self._suppress_updates = False
        self._update_preview()

    # ── 螺钉孔操作 ──

    def _load_default_holes(self):
        """加载默认螺钉孔"""
        default_holes = [
            (40.0, 12.5, 5.0), (180.0, 12.5, 5.0),
            (40.0, 37.5, 5.0), (180.0, 37.5, 5.0),
        ]
        for x, y, d in default_holes:
            self.table_holes.add_row((f"{x:.1f}", f"{y:.1f}", f"{d:.1f}"))

    def _add_hole(self):
        """添加螺钉孔"""
        self.table_holes.add_row(("0.0", "0.0", "5.0"))
        self._update_preview()

    def _del_hole(self):
        """删除选中的螺钉孔"""
        selection = self.table_holes.selection()
        for item in selection:
            self.table_holes.delete(item)
        self._update_preview()

    def _clear_holes(self):
        """清空所有螺钉孔"""
        self.table_holes.clear()
        self._update_preview()

    def _on_hole_table_changed(self):
        """螺钉孔表格变更"""
        self._update_preview()

    # ── 参数收集 ──

    def _get_params(self) -> CoatingParams:
        """从UI收集所有参数"""
        vertices = []
        for row in self.table_vertices.get_all_rows():
            try:
                x = float(row[0])
                y = float(row[1])
                vertices.append(Point2D(x, y))
            except (ValueError, IndexError):
                continue

        holes = []
        for row in self.table_holes.get_all_rows():
            try:
                x = float(row[0])
                y = float(row[1])
                d = float(row[2])
                holes.append(ScrewHole(x, y, d))
            except (ValueError, IndexError):
                continue

        # 获取路径模式
        pattern_idx = self.combo_pattern.current()
        patterns = list(PathPattern)
        path_pattern = patterns[pattern_idx] if 0 <= pattern_idx < len(patterns) else PathPattern.SNAKE

        # 获取避让策略
        strategy_idx = self.combo_strategy.current()
        strategies = list(AvoidStrategy)
        avoid_strategy = strategies[strategy_idx] if 0 <= strategy_idx < len(strategies) else AvoidStrategy.SKIP

        return CoatingParams(
            region=PolygonRegion(vertices, "CoatingRegion"),
            bead_width=self.spin_bead.get(),
            spacing=self.spin_spacing.get(),
            coating_speed=self.spin_speed.get(),
            z_coating=self.spin_z_coating.get(),
            z_safe=self.spin_z_safe.get(),
            z_approach=self.spin_z_approach.get(),
            safe_margin=self.spin_safe_margin.get(),
            path_pattern=path_pattern,
            fill_angle=self.spin_fill_angle.get(),
            auto_optimize_angle=self.check_auto_angle.get(),
            avoid_strategy=avoid_strategy,
            holes=holes,
            pre_dwell=self.spin_pre_dwell.get(),
            post_dwell=self.spin_post_dwell.get(),
            boundary_margin=self.spin_boundary_margin.get(),
        )

    # ── 路径预览 ──

    def _update_preview(self):
        """更新路径预览 — 路径直接叠加到 Canvas 上"""
        if self._suppress_updates:
            return
        try:
            params = self._get_params()
            if not params.region.is_valid():
                self.stats_label.configure(text="请先定义区域边界 (至少 3 个顶点)")
                return

            # 更新编辑器中的孔显示
            self.region_editor.set_holes(params.holes, params.safe_margin)

            gen = CoatingPathGenerator(params)
            path = gen.generate()
            self.current_path = path
            self.current_params = params

            # 计算统计
            coating_len = sum(
                math.hypot(path[i].x - path[i - 1].x, path[i].y - path[i - 1].y)
                for i in range(1, len(path))
                if path[i].action == "coating" and path[i - 1].action == "coating"
            )
            total_area = params.region.area()
            coverage = (coating_len * params.bead_width / total_area) * 100 if total_area > 0 else 0
            coating_pts = len([p for p in path if p.action == "coating"])
            move_pts = len([p for p in path if p.action == "move"])
            self.stats_label.configure(
                text=(f"涂敷长度: {coating_len:.1f} mm | 覆盖率: {coverage:.1f}% | "
                      f"涂敷点: {coating_pts} | 空移点: {move_pts} | "
                      f"总点: {len(path)} | 面积: {total_area:.1f} mm²")
            )

            # 路径叠加到 Canvas 上（替换原来的 Matplotlib 绘制）
            self.region_editor.draw_path_overlay(path, params)

            # 程序预览
            prog_gen = InovanceProgramGenerator(params)
            program = prog_gen.generate(path)
            lines = program.split("\n")[:30]
            self.text_preview.configure(state='normal')
            self.text_preview.delete('1.0', tk.END)
            self.text_preview.insert('1.0', "\n".join(lines) + "\n...")
            self.text_preview.configure(state='disabled')

            self._update_status(f"预览就绪 - {len(path)} 个路径点")
        except Exception as e:
            self.stats_label.configure(text=f"预览错误: {str(e)}")

    # ── 程序生成 ──

    def _generate_program(self):
        """生成并保存机器人程序"""
        try:
            if not self.current_path:
                self._update_preview()
            if not self.current_path:
                messagebox.showwarning("无法生成", "路径为空，请先定义区域并生成路径")
                return

            params = self.current_params
            prog_gen = InovanceProgramGenerator(params)
            program = prog_gen.generate(self.current_path)

            default_name = InovanceProgramGenerator.SUBPROGRAM_FILE
            file_path = filedialog.asksaveasfilename(
                title="保存程序", defaultextension=".pro",
                initialfile=default_name,
                filetypes=[("汇川机器人程序 (*.pro)", "*.pro"), ("所有文件", "*.*")]
            )
            if file_path:
                # 与示教器导出的 .pro 一致：UTF-8 无 BOM + CRLF 换行
                with open(file_path, "w", encoding="utf-8", newline="\r\n") as f:
                    f.write(program)

                coating_len = sum(
                    math.hypot(self.current_path[i].x - self.current_path[i - 1].x,
                               self.current_path[i].y - self.current_path[i - 1].y)
                    for i in range(1, len(self.current_path))
                    if self.current_path[i].action == "coating"
                    and self.current_path[i - 1].action == "coating"
                )
                total_area = params.region.area()
                coverage = (coating_len * params.bead_width / total_area) * 100 if total_area > 0 else 0
                messagebox.showinfo(
                    "生成成功",
                    f"已保存到:\n{file_path}\n\n"
                    f"涂敷长度: {coating_len:.1f} mm\n"
                    f"覆盖率: {coverage:.1f}%\n"
                    f"路径点: {len(self.current_path)}"
                )
        except Exception as e:
            messagebox.showerror("生成失败", f"错误: {str(e)}")

    # ── 运行 ──

    def run(self):
        """启动应用"""
        self.root.mainloop()


# ==================== 入口 ====================

def main():
    app = CoatingPathGeneratorApp()
    app.run()


if __name__ == "__main__":
    main()
