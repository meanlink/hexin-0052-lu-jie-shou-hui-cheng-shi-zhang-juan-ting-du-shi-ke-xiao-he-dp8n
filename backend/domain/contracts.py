from typing import Annotated
from pydantic import BaseModel, Field, StringConstraints

Code = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9-]{2,20}$")]
Millis = Annotated[int, Field(ge=1000, le=90000)]


class Sample(BaseModel):
    sample_code: Code
    rehearsal_code: Code
    position_mm: Annotated[int, Field(ge=0, le=5000)]
    caption_count: Annotated[int, Field(ge=0, le=8)]
    dwell_ms: Millis


class Budget(BaseModel):
    max_run_ms: Annotated[int, Field(ge=10000, le=300000)]


class MarkCheck(BaseModel):
    mark: Code
    actual_ms: Millis


class WithdrawCheck(BaseModel):
    mark: Code
    reason: Annotated[str | None, Field(max_length=200)] = None


class ReplanCheck(BaseModel):
    retrace_id: Annotated[int | None, Field(ge=1)] = None
