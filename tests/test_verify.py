"""核心分配算法的手工算例与性质测试。"""

from __future__ import annotations

from fractions import Fraction

import pytest

from app.verify import (
    RankSegment,
    allocate_counts,
    bucket_edges,
    make_segment,
    rank_tie_counts,
)


def seg(n: int, l: int, e: int, station: str = "S", hour: str = "h") -> RankSegment:
    return RankSegment(station_id=station, hour_utc=hour, n=n, l=l, e=e)


def test_all_members_above_observation_b5_all_mass_first_bucket():
    # n=4, l=0, e=0 -> [0, 1/5]，B=5 的桶 0 恰好就是该区间。
    counts = allocate_counts([seg(4, 0, 0)], 5)
    assert counts == [Fraction(1), Fraction(0), Fraction(0), Fraction(0), Fraction(0)]


def test_observation_between_members_splits_two_buckets_half():
    # 成员 [1,2,3,4]，实测 2.5 -> l=2,e=0 -> [2/5,3/5]=[0.4,0.6]
    counts = allocate_counts([seg(4, 2, 0)], 10)
    assert counts[4] == Fraction(1, 2)
    assert counts[5] == Fraction(1, 2)
    assert sum(counts) == 1


def test_ties_spread_equally_over_three_buckets():
    # 成员 [1,2,2,3]，实测 2 -> l=1,e=2 -> [1/5, 4/5]
    # B=5 时正好覆盖桶 1/2/3（[.2,.4],[.4,.6],[.6,.8]），各 1/3。
    counts = allocate_counts([seg(4, 1, 2)], 5)
    assert counts[1] == counts[2] == counts[3] == Fraction(1, 3)
    assert counts[0] == counts[4] == Fraction(0)
    assert sum(counts) == 1


def test_partial_overlap_weights_by_length():
    # [0.1, 0.3] 对应 n=9,l=1,e=1（denom=10, hi=3）；B=10 与桶1、桶2各重叠一半。
    counts = allocate_counts([seg(9, 1, 1)], 10)
    assert counts[1] == Fraction(1, 2)
    assert counts[2] == Fraction(1, 2)
    assert sum(counts) == 1


def test_interval_crosses_many_buckets_with_uneven_overlap():
    # [0.25, 0.75]：n=3 -> denom=4, l=1, e=1 -> [1/4, 3/4]；B=10。
    # 缩放尺度 d*B=40：L=10,H=30，桶宽 d=4（整数单位）。
    # 桶2 [8,12] 重叠2；桶3 [12,16] 重叠4；桶4 4；桶5 4；桶6 4；桶7 [28,32] 重叠2。
    # 总跨度 20 -> 权重 1/10, 1/5,1/5,1/5,1/5,1/10。
    counts = allocate_counts([seg(3, 1, 1)], 10)
    expected = {2: Fraction(1, 10), 3: Fraction(1, 5), 4: Fraction(1, 5),
                5: Fraction(1, 5), 6: Fraction(1, 5), 7: Fraction(1, 10)}
    for k, v in expected.items():
        assert counts[k] == v
    assert sum(counts) == 1


def test_bucket_count_one_always_receives_full_count():
    for s in [seg(1, 0, 0), seg(5, 2, 1), seg(11, 11, 0)]:
        counts = allocate_counts([s], 1)
        assert counts[0] == 1


@pytest.mark.parametrize("b", [2, 3, 4, 7, 8, 10, 13, 50, 200])
def test_many_segments_total_counts_equals_station_hours(b):
    # 合法组合：l in 0..5；e=1 仅在 l<=4 时出现，保证 l+e<=n=5。
    segments = [
        seg(n=5,
            l=min((i * 7) % 6, 5),
            e=1 if i % 3 == 0 and (i * 7) % 6 < 5 else 0,
            station=f"S{i}")
        for i in range(37)
    ]
    counts = allocate_counts(segments, b)
    assert len(counts) == b
    assert all(c >= 0 for c in counts)
    assert sum(counts) == len(segments)


def test_rank_tie_counts_on_real_values():
    l, e, n = rank_tie_counts([1.0, 2.0, 2.0, 3.0, 4.0], 2.0)
    assert (l, e, n) == (1, 2, 5)
    s = make_segment("S", "h", [1.0, 2.0, 2.0, 3.0, 4.0], 2.0)
    assert (s.low_num, s.high_num, s.denom) == (1, 4, 6)


def test_bucket_edges_unit_interval():
    edges = bucket_edges(4)
    assert edges == [0.0, 0.25, 0.5, 0.75, 1.0]


def test_invalid_bucket_count_rejected():
    with pytest.raises(ValueError):
        allocate_counts([seg(1, 0, 0)], 0)


def test_invalid_segment_parameters_rejected():
    with pytest.raises(ValueError):
        allocate_counts([seg(n=3, l=3, e=2)], 5)  # l+e > n
