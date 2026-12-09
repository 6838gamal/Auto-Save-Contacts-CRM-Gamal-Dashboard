from sqlalchemy import (
    Column, Integer, String, Boolean, BigInteger, DateTime, Text, text,
    ForeignKey, Index,
)
from datetime import datetime
from .database import Base


class Subscription(Base):
    __tablename__ = "subscription_codes"

    code = Column(String, primary_key=True, index=True)
    plan_label = Column(String, nullable=False, server_default="اشتراك مفعل")

    is_subscribed = Column(Boolean, nullable=False, server_default=text("TRUE"))
    is_active = Column(Boolean, nullable=False, server_default=text("TRUE"))
    is_trial = Column(Boolean, nullable=False, server_default=text("FALSE"))
    is_lifetime = Column(Boolean, nullable=False, server_default=text("FALSE"))

    duration_minutes = Column(BigInteger, nullable=False, server_default=text("43200"))
    max_contacts = Column(Integer, nullable=True)
    used_contacts = Column(Integer, nullable=False, server_default=text("0"))

    bound_user_id = Column(String, nullable=True, index=True)
    bound_ip = Column(String, nullable=True)

    # ✨✨ جديد: الاسم الرباعي
    user_fullname = Column(String(120), nullable=True, index=True)

    activated_at = Column(BigInteger, nullable=True)
    expires_at = Column(BigInteger, nullable=True)

    notes = Column(String, nullable=False, server_default="")

    device_id = Column(String, nullable=True, server_default="")
    android_id = Column(String, nullable=True)
    install_uuid = Column(String, nullable=True, index=True)
    public_ip = Column(String, nullable=True)
    local_ip = Column(String, nullable=True)
    location_info = Column(String, nullable=True)
    device_model = Column(String, nullable=True)
    os_version = Column(String, nullable=True)
    network_type = Column(String, nullable=True)

    saved_contacts_count = Column(Integer, nullable=False, server_default=text("0"))
    free_contacts_used = Column(Integer, nullable=False, server_default=text("0"))
    free_contacts_limit = Column(Integer, nullable=False, server_default=text("100"))
    free_tier_exhausted = Column(Boolean, nullable=False, server_default=text("FALSE"))

    app_version = Column(String, nullable=True, server_default="1.0")

    first_seen = Column(DateTime(timezone=True), nullable=True, server_default=text("NOW()"))
    last_seen = Column(DateTime(timezone=True), nullable=True, server_default=text("NOW()"))

    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
        onupdate=datetime.utcnow,
    )


class CodeUsageLog(Base):
    __tablename__ = "code_usage_logs"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    code = Column(
        String,
        ForeignKey("subscription_codes.code", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    used_by_user_id = Column(String, index=True, nullable=True)
    used_ip = Column(String, nullable=True)
    used_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)

    __table_args__ = (Index("ix_usage_code_id", "code", "id"),)


# ═══════════════════════════════════════════════════════════
#  ✨✨ جديد: جهات الاتصال
# ═══════════════════════════════════════════════════════════
class Contact(Base):
    __tablename__ = "contacts"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    device_id = Column(String, index=True, nullable=False)
    name = Column(String(120), nullable=True)
    phone = Column(String(40), nullable=True, index=True)
    email = Column(String(120), nullable=True)
    notes = Column(String, nullable=True)
    extra_json = Column(Text, nullable=True)
    saved_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))

    __table_args__ = (
        Index("ix_contacts_device_saved", "device_id", "saved_at"),
    )
