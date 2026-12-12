from sqlalchemy import (
    Column, Integer, String, Boolean, BigInteger, DateTime, Text, text,
    ForeignKey, Index,
)
from datetime import datetime
from .database import Base


# ═══════════════════════════════════════════════════════════
#  الاشتراكات — الحساب الموثوق + الاستعادة + ملخّص الزمن
# ═══════════════════════════════════════════════════════════
class Subscription(Base):
    __tablename__ = "subscription_codes"

    # ===== الهوية الأساسية للكود =====
    code = Column(String, primary_key=True, index=True)
    plan_label = Column(String, nullable=False, server_default="اشتراك مفعل")

    is_subscribed = Column(Boolean, nullable=False, server_default=text("TRUE"))
    is_active = Column(Boolean, nullable=False, server_default=text("TRUE"))
    is_trial = Column(Boolean, nullable=False, server_default=text("FALSE"))
    is_lifetime = Column(Boolean, nullable=False, server_default=text("FALSE"))

    duration_minutes = Column(BigInteger, nullable=False, server_default=text("43200"))
    max_contacts = Column(Integer, nullable=True)
    used_contacts = Column(Integer, nullable=False, server_default=text("0"))

    # ===== ربط الكود بالحساب (المرجع الثابت) =====
    # account_id = الإيميل/الهاتف المُطبّع — لا يتغيّر أبداً
    account_id = Column(String(190), nullable=True, index=True)
    account_type = Column(String(16), nullable=True)  # email | phone | pending
    recovery_secret_hash = Column(String(128), nullable=True)  # SHA-256(secret + salt)
    user_fullname = Column(String(120), nullable=True, index=True)

    # ===== المعرفات المرتبطة بالجهاز =====
    bound_user_id = Column(String, nullable=True, index=True)      # المعرف الأصلي عند التفعيل
    current_user_id = Column(String, nullable=True, index=True)    # المعرف الحالي (يتغيّر عند الاستعادة)
    bound_ip = Column(String, nullable=True)                       # للتدقيق فقط — لا يُستخدم للرفض

    # ===== حالة الحساب والاستعادة =====
    account_status = Column(
        String(16), nullable=False, server_default="active"
    )  # active | suspended | expired
    suspended_at = Column(BigInteger, nullable=True)
    restore_requested_at = Column(BigInteger, nullable=True)
    last_restored_at = Column(BigInteger, nullable=True)
    restore_count = Column(Integer, nullable=False, server_default=text("0"))

    # ===== ملخّص الزمن =====
    subscription_started_at = Column(BigInteger, nullable=True)
    subscription_expires_at = Column(BigInteger, nullable=True)
    remaining_minutes = Column(BigInteger, nullable=True)
    # الحقول القديمة تبقى للتوافق
    activated_at = Column(BigInteger, nullable=True)
    expires_at = Column(BigInteger, nullable=True)

    notes = Column(String, nullable=False, server_default="")

    # ===== بصمة الجهاز =====
    device_id = Column(String, nullable=True, server_default="")
    android_id = Column(String, nullable=True)
    install_uuid = Column(String, nullable=True, index=True)
    public_ip = Column(String, nullable=True)
    local_ip = Column(String, nullable=True)
    location_info = Column(String, nullable=True)
    device_model = Column(String, nullable=True)
    os_version = Column(String, nullable=True)
    network_type = Column(String, nullable=True)

    # ===== عدّادات جهات الاتصال =====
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

    __table_args__ = (
        Index("ix_subscription_account_status", "account_id", "account_status"),
        Index("ix_subscription_current_user", "current_user_id"),
    )


# ═══════════════════════════════════════════════════════════
#  سجل الأحداث — سجل الاستخدام الكامل (بدون جدول جديد)
# ═══════════════════════════════════════════════════════════
class CodeUsageLog(Base):
    __tablename__ = "code_usage_logs"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    code = Column(
        String,
        ForeignKey("subscription_codes.code", ondelete="CASCADE"),
        index=True,
        nullable=True,  # قد يكون null لأحداث لا تخص كوداً (مثل CLOCK_TAMPERING)
    )

    # ===== الربط بالحساب (المرجع الثابت) =====
    account_id = Column(String(190), nullable=True, index=True)

    # ===== نوع الحدث ونتيجته =====
    # event_type: CODE_ACTIVATED | CODE_ACTIVATION_FAILED | ACCOUNT_CREATED |
    #             RESTORE_ATTEMPT | RESTORE_SUCCESS | RESTORE_FAILED | RESTORE_ALREADY_ACTIVE |
    #             ACCOUNT_SUSPENDED | ACCOUNT_REACTIVATED | SUBSCRIPTION_EXPIRED |
    #             CLOCK_TAMPERING | NETWORK_CHANGED | SUBSCRIPTION_CHECK
    event_type = Column(String(48), nullable=True, index=True)
    result = Column(String(16), nullable=True, index=True)  # success | failed | blocked | info

    used_by_user_id = Column(String, index=True, nullable=True)  # المعرف وقت الحدث
    used_ip = Column(String, nullable=True)
    device_model = Column(String, nullable=True)
    network_type = Column(String, nullable=True)

    # ===== لقطة زمنية وقت الحدث =====
    duration_minutes = Column(BigInteger, nullable=True)
    remaining_minutes = Column(BigInteger, nullable=True)
    expires_at = Column(BigInteger, nullable=True)

    # ===== تفاصيل مرنة =====
    message = Column(Text, nullable=True)
    metadata_json = Column(Text, nullable=True)

    used_at = Column(
        DateTime(timezone=True),
        default=datetime.utcnow,
        nullable=False,
        index=True,
    )

    __table_args__ = (
        Index("ix_usage_code_id", "code", "id"),
        Index("ix_usage_account_time", "account_id", "used_at"),
        Index("ix_usage_type_time", "event_type", "used_at"),
    )
