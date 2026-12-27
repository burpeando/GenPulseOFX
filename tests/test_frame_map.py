# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Contract tests for mapDstPixelToFrame (mirrors FrameFile.cpp)."""

from __future__ import annotations

import math
import unittest


def map_dst_pixel_to_frame(
    x: int,
    y: int,
    rod: tuple[int, int, int, int],
    sx: float,
    sy: float,
    img_w: int,
    img_h: int,
) -> tuple[int, int] | None:
    sx = sx if sx > 0 else 1.0
    sy = sy if sy > 0 else 1.0
    rx1, ry1, _, _ = rod
    fx = int(math.floor((x - rx1) / sx))
    fy = int(math.floor((y - ry1) / sy))
    if fx < 0 or fx >= img_w or fy < 0 or fy >= img_h:
        return None
    row = img_h - 1 - fy
    return fx, row


class FrameMapTest(unittest.TestCase):
    def test_scale_one_corners(self) -> None:
        rod = (0, 0, 1920, 1080)
        c = map_dst_pixel_to_frame(0, 0, rod, 1.0, 1.0, 1920, 1080)
        self.assertEqual(c, (0, 1079))
        c = map_dst_pixel_to_frame(1919, 1079, rod, 1.0, 1.0, 1920, 1080)
        self.assertEqual(c, (1919, 0))

    def test_scale_half_spans_full_frame(self) -> None:
        rod = (0, 0, 1920, 1080)
        c_min = map_dst_pixel_to_frame(0, 0, rod, 0.5, 0.5, 1920, 1080)
        # 960x540 proxy buffer (scale 0.5 of 1920x1080); last pixel is (959, 539).
        c_max = map_dst_pixel_to_frame(959, 539, rod, 0.5, 0.5, 1920, 1080)
        self.assertEqual(c_min, (0, 1079))
        self.assertEqual(c_max, (1918, 1))


if __name__ == "__main__":
    unittest.main()