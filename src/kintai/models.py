"""データモデル。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


@dataclass(frozen=True)
class Employee:
    id: str
    name: str


@dataclass(frozen=True)
class Break:
    id: int
    start: datetime
    end: Optional[datetime]


@dataclass
class Record:
    """1回の勤務(出勤〜退勤)。退勤前は clock_out が None。"""

    id: int
    employee_id: str
    clock_in: datetime
    clock_out: Optional[datetime]
    note: str = ""
    breaks: List[Break] = field(default_factory=list)
