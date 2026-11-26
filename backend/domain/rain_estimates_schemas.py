from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class FlexibleCommand(BaseModel):
    """兼容多种调用命名；必填约束由服务层按动作解释。"""
    model_config = ConfigDict(extra='allow')

    code: Optional[str] = None
    id: Optional[str] = None
    window_code: Optional[str] = None
    estimate_code: Optional[str] = None
    calibration_code: Optional[str] = None
    pair_code: Optional[str] = None
    gauge: Optional[str] = None
    gauge_a: Optional[str] = None
    gauge_b: Optional[str] = None
    partner_gauge: Optional[str] = None
    comparison_gauge: Optional[str] = None
    minute: Optional[str] = None
    collected_minute: Optional[str] = None
    reason: Optional[str] = None
    clean: Optional[bool] = None
    gauges: Any = None
