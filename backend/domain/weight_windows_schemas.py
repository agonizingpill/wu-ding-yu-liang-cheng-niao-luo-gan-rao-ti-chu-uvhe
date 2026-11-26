from typing import Annotated, Any, Optional

from pydantic import BaseModel, ConfigDict, FiniteFloat, StringConstraints

class NoteWindow(BaseModel):
    # 保留额外字段：不同调用方可能使用 collected_minute/collected_at 等命名。
    model_config = ConfigDict(extra="allow")
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    gauge: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    probes: list | dict
    rain_mm: FiniteFloat
    collected_minute: Any = None
    minute: Any = None
    collected_at: Any = None


class ProtectWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    protected: bool
