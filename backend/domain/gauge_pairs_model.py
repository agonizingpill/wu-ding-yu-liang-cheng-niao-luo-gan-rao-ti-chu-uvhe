from sqlalchemy import (
    JSON, CheckConstraint, Column, Float, ForeignKey, Integer,
    String, Table,
)

from core.db import metadata


# 并排秤配对。gauge_a/gauge_b 不预设主从；估算时按目标窗所在秤决定方向。
gauge_pairs = Table('gauge_pairs', metadata,
    Column('code', String(64), primary_key=True),
    Column('gauge_a', String(160), ForeignKey('roof_gauges.code'), nullable=False),
    Column('gauge_b', String(160), ForeignKey('roof_gauges.code'), nullable=False),
    Column('status', String(32), nullable=False, default='配对有效', server_default='配对有效'),
    Column('note', String(255), nullable=True),
    Column('created_minute', String(32), nullable=True),
)


rain_calibrations = Table('rain_calibrations', metadata,
    Column('code', String(64), primary_key=True),
    Column('pair_code', String(64), ForeignKey('gauge_pairs.code'), nullable=True),
    Column('gauge', String(160), ForeignKey('roof_gauges.code'), nullable=False),
    Column('comparison_gauge', String(160), ForeignKey('roof_gauges.code'), nullable=False),
    Column('factor', Float, nullable=False, default=1.0),
    Column('offset_mm', Float, nullable=False, default=0.0, server_default='0'),
    Column('sample_count', Integer, nullable=False, default=0),
    Column('minutes', JSON, nullable=True),
    Column('evidence_codes', JSON, nullable=True),
    Column('method', String(64), nullable=False, default='paired-total-ratio-v1'),
    Column('status', String(32), nullable=False, default='有效', server_default='有效'),
    Column('reason', String(255), nullable=True),
    CheckConstraint('sample_count >= 0'),
)
