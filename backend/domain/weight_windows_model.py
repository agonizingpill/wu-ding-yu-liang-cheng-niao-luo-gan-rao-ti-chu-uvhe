from sqlalchemy import JSON, Boolean, CheckConstraint, Column, Float, String, Table, false, true

from core.db import metadata


weight_windows = Table('weight_windows', metadata,
    Column('code', String(64), primary_key=True),
    Column('gauge', String(160), nullable=False),
    Column('probes', JSON, nullable=False),
    Column('rain_mm', Float, nullable=False),
    Column('protected', Boolean, nullable=False),
    Column('state', String(160), nullable=False),
    # 采集分钟用于并排秤补配；minute 是兼容旧命名的同一规范化值。
    Column('collected_minute', String(32), nullable=True, index=True),
    Column('minute', String(32), nullable=True),
    Column('collected_at', String(160), nullable=True),
    Column('clean', Boolean, nullable=False, default=False, server_default=false()),
    Column('no_interference', Boolean, nullable=False, default=False, server_default=false()),
    Column('interference_free', Boolean, nullable=False, default=False, server_default=false()),
    Column('clean_confirmed', Boolean, nullable=False, default=False, server_default=false()),
    Column('confirmed_clean', Boolean, nullable=False, default=False, server_default=false()),
    Column('undisturbed', Boolean, nullable=False, default=False, server_default=false()),
    Column('active', Boolean, nullable=False, default=True, server_default=true()),
    Column('withdrawn', Boolean, nullable=False, default=False, server_default=false()),
    Column('revoked', Boolean, nullable=False, default=False, server_default=false()),
    Column('cancelled', Boolean, nullable=False, default=False, server_default=false()),
    Column('withdrawal_reason', String(255), nullable=True),
    CheckConstraint('rain_mm >= 0'),
)
