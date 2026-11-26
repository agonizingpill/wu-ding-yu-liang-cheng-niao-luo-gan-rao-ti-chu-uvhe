from sqlalchemy import Boolean, CheckConstraint, Column, Float, ForeignKey, Integer, String, Table, false

from core.db import metadata


rain_series = Table('rain_series', metadata,
    Column('code', String(64), primary_key=True),
    Column('gauge', String(160), ForeignKey('roof_gauges.code'), nullable=False),
    Column('flag', String(160), ForeignKey('artifact_flags.code'), nullable=False, unique=True),
    Column('total', Float, nullable=False),
    Column('n_windows', Integer, nullable=False),
    Column('omitted', Integer, nullable=False),
    # 签发后证据撤回时只打更正标记，total 作为签发时快照保留。
    Column('estimate_code', String(64), nullable=True),
    Column('correction_status', String(32), nullable=False, default='正常', server_default='正常'),
    Column('status', String(32), nullable=False, default='有效', server_default='有效'),
    Column('state', String(32), nullable=False, default='有效', server_default='有效'),
    Column('needs_correction', Boolean, nullable=False, default=False, server_default=false()),
    Column('correction_pending', Boolean, nullable=False, default=False, server_default=false()),
    Column('pending_correction', Boolean, nullable=False, default=False, server_default=false()),
    CheckConstraint('total >= 0'),
    CheckConstraint('omitted >= 0'),
    CheckConstraint('n_windows >= 0'),
)
