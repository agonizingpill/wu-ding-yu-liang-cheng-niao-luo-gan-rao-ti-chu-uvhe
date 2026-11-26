from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Column, Float, ForeignKey, Integer,
    String, Table, false,
)

from core.db import metadata
from domain.gauge_pairs_model import gauge_pairs, rain_calibrations  # noqa: F401


rain_estimates = Table('rain_estimates', metadata,
    Column('code', String(64), primary_key=True),
    Column('window_code', String(64), ForeignKey('weight_windows.code'), nullable=False, unique=True),
    Column('gauge', String(160), ForeignKey('roof_gauges.code'), nullable=False),
    Column('minute', String(32), nullable=True, index=True),
    Column('pair_code', String(64), ForeignKey('gauge_pairs.code'), nullable=True),
    Column('calibration_code', String(64), ForeignKey('rain_calibrations.code'), nullable=True),
    Column('comparison_code', String(64), ForeignKey('weight_windows.code'), nullable=True),
    Column('raw_mm', Float, nullable=True),
    Column('comparison_mm', Float, nullable=True),
    Column('estimated_mm', Float, nullable=True),
    Column('estimated_rain_mm', Float, nullable=True),
    Column('estimated_true_rain_mm', Float, nullable=True),
    Column('true_rain_mm', Float, nullable=True),
    Column('estimate_mm', Float, nullable=True),
    Column('factor', Float, nullable=True),
    Column('offset_mm', Float, nullable=True),
    Column('calibration_count', Integer, nullable=False, default=0, server_default='0'),
    Column('evidence_codes', JSON, nullable=True),
    Column('status', String(32), nullable=False, default='待核', server_default='待核'),
    Column('state', String(32), nullable=False, default='待核', server_default='待核'),
    Column('reason', String(255), nullable=True),
    Column('stale', Boolean, nullable=False, default=False, server_default=false()),
    Column('version', Integer, nullable=False, default=1, server_default='1'),
    Column('rain_series_code', String(64), nullable=True),
    CheckConstraint('calibration_count >= 0'),
    CheckConstraint('estimated_mm is null or estimated_mm >= 0'),
)


# 一个雨列通常只使用本签条对应窗的估算；关联表保留多对多追溯能力。
rain_series_estimates = Table('rain_series_estimates', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('series_code', String(64), ForeignKey('rain_series.code'), nullable=False),
    Column('estimate_code', String(64), ForeignKey('rain_estimates.code'), nullable=False),
)
