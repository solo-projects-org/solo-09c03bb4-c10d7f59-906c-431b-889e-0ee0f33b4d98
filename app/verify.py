"""排名区间 -> [0, 1] 上等宽桶的重叠长度比例分配。

规则（需求原文）：

若 n 个集合成员中有 l 个低于实测、e 个等于实测，则把一份计数均匀摊在

    [l / (n + 1), (l + e + 1) / (n + 1)]

之间，并按该区间与每个等宽桶的重叠长度比例分配。

要点：
- 分母统一是 ``n+1``，所以成员数扩容前后（如 5 -> 11）都落在同一把 [0,1] 尺上；
- 无并列（e=0）时区间恰好是第 l 个排名格 ``[l/(n+1), (l+1)/(n+1)]``；
- 有并列时区间覆盖 ``e+1`` 个排名格的宽度，质量按均匀分布摊开；
- 每个站时的一份计数在所有桶上的分配权重之和恒为 1。

为避免浮点边界误差，所有重叠长度都在公共整数尺度 ``d * B``
（``d = n+1``，``B = 桶数``）上计算，权重用 :class:`fractions.Fraction`
精确累加，输出时再转 float。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Sequence


@dataclass(frozen=True, slots=True)
class RankSegment:
    """一个有效站时（预报与实测俱全）的排名区间参数。

    区间为 ``[l / denom, hi_num / denom]``，其中 ``denom = n + 1``、
    ``hi_num = l + e + 1``。
    """

    station_id: str
    hour_utc: str
    n: int
    l: int
    e: int

    @property
    def denom(self) -> int:
        return self.n + 1

    @property
    def low_num(self) -> int:
        return self.l

    @property
    def high_num(self) -> int:
        return self.l + self.e + 1


def rank_tie_counts(members: Sequence[float], observation: float) -> tuple[int, int, int]:
    """返回 ``(l, e, n)``：低于实测的成员数、等于实测的成员数、成员总数。"""
    n = len(members)
    if n == 0:
        raise ValueError("forecast must contain at least one member")
    lower = 0
    equal = 0
    for member in members:
        if member < observation:
            lower += 1
        elif member == observation:
            equal += 1
    return lower, equal, n


def make_segment(station_id: str, hour_utc: str, members: Sequence[float],
                 observation: float) -> RankSegment:
    """由原始成员温度与实测温度计算排名区间。"""
    l, e, n = rank_tie_counts(members, observation)
    return RankSegment(station_id=station_id, hour_utc=hour_utc, n=n, l=l, e=e)


def bucket_edges(bucket_count: int) -> list[float]:
    """返回 ``B+1`` 个桶边界 ``k/B``（float，仅用于展示）。"""
    if bucket_count < 1:
        raise ValueError("bucket_count must be >= 1")
    return [k / bucket_count for k in range(bucket_count + 1)]


def allocate_counts(segments: Iterable[RankSegment],
                    bucket_count: int) -> list[Fraction]:
    """把每个站时的一份计数按重叠比例分到 B 个等宽桶。

    返回长度为 ``bucket_count`` 的 :class:`Fraction` 列表，
    第 k 项即第 k 个桶 ``[k/B, (k+1)/B]`` 收到的计数（可为分数）。
    """
    if bucket_count < 1:
        raise ValueError("bucket_count must be >= 1")

    counts: list[Fraction] = [Fraction(0, 1) for _ in range(bucket_count)]

    for seg in segments:
        d = seg.denom
        low = seg.low_num
        high = seg.high_num
        if not (0 <= low < high <= d):
            raise ValueError(
                f"invalid rank segment for {seg.station_id}@{seg.hour_utc}: "
                f"n={seg.n} l={seg.l} e={seg.e}"
            )

        # 把区间端点放大到公共整数尺度：真实坐标 x 对应整数 x * d * B。
        # 排名区间 -> [L, H]；第 k 个桶 -> [k*d, (k+1)*d]。
        b = bucket_count
        left_scaled = low * b
        right_scaled = high * b
        interval_span = right_scaled - left_scaled  # = (e + 1) * B，恒正

        # 只遍历与区间可能相交的桶。整数边界处零长度重叠自动被 > 0 过滤。
        first_bucket = left_scaled // d
        last_bucket = (right_scaled - 1) // d
        first_bucket = max(first_bucket, 0)
        last_bucket = min(last_bucket, b - 1)

        for k in range(first_bucket, last_bucket + 1):
            bucket_left = k * d
            bucket_right = (k + 1) * d
            overlap = min(right_scaled, bucket_right) - max(left_scaled, bucket_left)
            if overlap > 0:
                # 权重 = 重叠长度 / 区间总长度（同一尺度下比值）。
                counts[k] += Fraction(overlap, interval_span)

    return counts


def counts_as_floats(counts: Sequence[Fraction]) -> list[float]:
    """精确分数计数转 JSON 友好的 float（最近邻）。"""
    return [float(c) for c in counts]
