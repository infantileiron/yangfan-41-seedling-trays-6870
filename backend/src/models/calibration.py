from datetime import datetime

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class Calibration(Base):
    """湿度计零点校准记录。同一台号的新记录生效后，旧记录自动失效。

    offset_bounds 为该台零点偏差的校准范围 [下界, 上界]；
    同台待起盘的基质湿度共用同一个偏差。
    """

    __tablename__ = "calibrations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    station: Mapped[str] = mapped_column(String(60), index=True)
    offset_low: Mapped[float]
    offset_high: Mapped[float]
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    reason: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(160))
    supersedes_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
