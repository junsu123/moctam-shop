"""Cài đặt văn phòng (Owner sửa trên Cài đặt → Văn phòng, có audit)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncConnection

from app.domain import store


class Office(BaseModel):
    """Giờ họp giao ban (DECISIONS lần 6: 8:30, 15 phút, số liệu thật, không gọi model)."""

    standup_enabled: bool = True
    standup_time: str = "08:30"  # giờ Việt Nam
    standup_minutes: int = Field(default=15, ge=5, le=30)
    standup_weekdays: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5, 6, 7], min_length=1, max_length=7)  # ISO 1 = Thứ Hai

    @field_validator("standup_time")
    @classmethod
    def check_time(cls, v: str) -> str:
        return store._hhmm(v)

    @field_validator("standup_weekdays")
    @classmethod
    def check_days(cls, v: list[int]) -> list[int]:
        if any(d < 1 or d > 7 for d in v):
            raise ValueError("thứ trong tuần là 1 (Thứ Hai) … 7 (Chủ nhật)")
        return sorted(set(v))


store.register("office", Office)


async def get(conn: AsyncConnection) -> Office:
    v = await store.get_setting(conn, "office")
    assert isinstance(v, Office)
    return v
