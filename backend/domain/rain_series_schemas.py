from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, StringConstraints

class PublishRain(BaseModel):
    # 允许 estimate_code/include_estimate 等兼容字段；服务端只信库内校准结果。
    model_config = ConfigDict(extra="allow")
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    flag: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    estimate_code: Optional[str] = None
    include_estimate: Optional[bool] = None
