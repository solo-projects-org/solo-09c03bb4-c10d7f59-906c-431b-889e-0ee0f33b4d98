"""UTC 小时归一化与 UTC 日期范围换算。

所有站时都以规范形式 ``YYYY-MM-DDTHH:MM:SSZ`` 存储（整点，分秒为 0），
因此字符串字典序与时间序一致，可以直接做范围比较。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

HOUR_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def normalize_hour(value: datetime | str) -> str:
    """把 datetime 或 ISO-8601 字符串归一化为 UTC 整点的规范字符串。"""
    if isinstance(value, datetime):
        dt = value
    else:
        text = value.strip()
        if not text:
            raise ValueError("hour must not be empty")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)

    if dt.tzinfo is None:
        # 不带时区的时间按 UTC 处理（接口约定所有时间均为 UTC）。
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    dt = dt.replace(minute=0, second=0, microsecond=0)
    return dt.strftime(HOUR_FORMAT)


def utc_day_bounds(start_date: date, end_date: date) -> tuple[str, str]:
    """返回闭开区间 ``[start 00:00 UTC, end+1天 00:00 UTC)`` 的规范字符串。

    查询传入的是 UTC 日期范围，起止日期均按整天、含端点处理。
    """
    if end_date < start_date:
        raise ValueError("end_date must be on or after start_date")
    lower = f"{start_date.isoformat()}T00:00:00Z"
    upper = (end_date + timedelta(days=1)).isoformat() + "T00:00:00Z"
    return lower, upper
