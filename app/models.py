# ═══════════════════════════════════════════════════════════════════
#  models.py — النسخة الكاملة
#  يدعم: الاشتراكات + ربط الإيميل/الرقم + رموز الاستعادة + تدقيق إداري
# ═══════════════════════════════════════════════════════════════════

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

    # ===== هوية الكود =====
    code = Column(String, primary_key=True, index=True)
    plan_label = Column(String, nullable=False, server_default="اشتراك مفعل")

    is_subscribed = Column(Boolean, nullable=False, server_default=text("TRUE"))
    is_active = Column(Boolean, nullable=False, server_default=text("TRUE"))
    is_trial = Column(Boolean, nullable=False, server_default=text("FALSE"))
    is_lifetime = Column(Boolean, nullable=False, server_default=text("FALSE"))

    duration_minutes = Column(BigInteger, nullable=False, server_default=text("43200"))
    max_contacts = Column(Integer, nullable=True)
    used_contacts = Column(Integer, nullable=False, server_default=text("0"))

    # ===== الحساب (المرجع الثابت) =====
    account_id = Column(String(190), nullable=True, index=True)
    account_type = Column(String(16), nullable=True)  # email | phone | pending
    recovery_secret_hash = Column(String(128), nullable=True)
    user_fullname = Column(String(120), nullable=True, index=True)

    # ===== المعرفات المرتبطة بالجهاز =====
    bound_user_id = Column(String, nullable=True, index=True)
    current_user_id = Column(String, nullable=True, index=True)
    bound_ip = Column(String, nullable=True)

    # ===== حالة الحساب والاستعادة =====
    account_status = Column(String(16), nullable=False, server_default="active")
    suspended_at = Column(BigInteger, nullable=True)
    restore_requested_at = Column(BigInteger, nullable=True)
    last_restored_at = Column(BigInteger, nullable=True)
    restore_count = Column(Integer, nullable=False, server_default=text("0"))

    # ===== ملخّص الزمن =====
    subscription_started_at = Column(BigInteger, nullable=True)
    subscription_expires_at = Column(BigInteger, nullable=True)
    remaining_minutes = Column(BigInteger, nullable=True)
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

    # ═══════════════════════════════════════════════════════
    #  جديد — ربط الإيميل / الرقم (قابل للتحديث من اللوحة)
    # ═══════════════════════════════════════════════════════
    bound_email = Column(String(190), nullable=True)
    bound_email_verified_at = Column(BigInteger, nullable=True)
    bound_phone = Column(String(40), nullable=True)
    bound_phone_verified_at = Column(BigInteger, nullable=True)
    binding_method = Column(String(16), nullable=True)       # admin | otp | legacy
    binding_updated_at = Column(BigInteger, nullable=True)
    binding_updated_by = Column(String(120), nullable=True)  # اسم الأدمن

    # ═══════════════════════════════════════════════════════
    #  جديد — قفل تفاؤلي + حماية التراجع الزمني
    # ═══════════════════════════════════════════════════════
    identity_version = Column(Integer, nullable=False, server_default=text("1"))
    last_seen_epoch_ms = Column(BigInteger, nullable=True)   # monotonic last_seen

    first_seen = Column(DateTime(timezone=True), nullable=True, server_default=text("NOW()"))
    last_seen = Column(DateTime(timezone=True), nullable=True, server_default=text("NOW()"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at = Column(
        DateTime(timezone=True), nullable=False,
        server_default=text("NOW()"), onupdate=datetime.utcnow,
    )

    __table_args__ = (
        Index("ix_subscription_account_status", "account_id", "account_status"),
        Index("ix_subscription_current_user", "current_user_id"),

        # فريد جزئي — يمنع ربط نفس الإيميل/الرقم بحسابين
        Index(
            "ux_subscription_bound_email",
            "bound_email",
            unique=True,
            postgresql_where=text("bound_email IS NOT NULL"),
            sqlite_where=text("bound_email IS NOT NULL"),
        ),
        Index(
            "ux_subscription_bound_phone",
            "bound_phone",
            unique=True,
            postgresql_where=text("bound_phone IS NOT NULL"),
            sqlite_where=text("bound_phone IS NOT NULL"),
        ),
    )


# ═══════════════════════════════════════════════════════════
#  سجل الأحداث (بدون جدول جديد)
# ═══════════════════════════════════════════════════════════
class CodeUsageLog(Base):
    __tablename__ = "code_usage_logs"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    code = Column(
        String, ForeignKey("subscription_codes.code", ondelete="CASCADE"),
        index=True, nullable=True,
    )
    account_id = Column(String(190), nullable=True, index=True)

    event_type = Column(String(48), nullable=True, index=True)
    result = Column(String(16), nullable=True, index=True)

    used_by_user_id = Column(String, index=True, nullable=True)
    used_ip = Column(String, nullable=True)
    device_model = Column(String, nullable=True)
    network_type = Column(String, nullable=True)

    duration_minutes = Column(BigInteger, nullable=True)
    remaining_minutes = Column(BigInteger, nullable=True)
    expires_at = Column(BigInteger, nullable=True)

    message = Column(Text, nullable=True)
    metadata_json = Column(Text, nullable=True)

    used_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)

    __table_args__ = (
        Index("ix_usage_code_id", "code", "id"),
        Index("ix_usage_account_time", "account_id", "used_at"),
        Index("ix_usage_type_time", "event_type", "used_at"),
    )


# ═══════════════════════════════════════════════════════════
#  جهات الاتصال — لإعادة دعم التصدير
# ═══════════════════════════════════════════════════════════
class Contact(Base):
    __tablename__ = "contacts"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    device_id = Column(String, index=True, nullable=False)  # يقابل current_user_id/bound_user_id
    account_id = Column(String(190), nullable=True, index=True)

    name = Column(String(120), nullable=True)
    phone = Column(String(40), nullable=True, index=True)
    email = Column(String(120), nullable=True)
    notes = Column(Text, nullable=True)
    extra_json = Column(Text, nullable=True)

    saved_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))

    __table_args__ = (
        Index("ix_contacts_device_saved", "device_id", "saved_at"),
        Index("ix_contacts_account_saved", "account_id", "saved_at"),
    )


# ═══════════════════════════════════════════════════════════
#  جديد — رموز الاستعادة (قابلة للعرض للمستخدم مرة واحدة)
# ═══════════════════════════════════════════════════════════
class RecoveryCode(Base):
    """
    رمز استعادة يُعرض للمستخدم مرة واحدة فقط.
    نخزّن hash فقط + prefix للعرض في اللوحة (RCV-A1B2...).
    """
    __tablename__ = "recovery_codes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(
        String, ForeignKey("subscription_codes.code", ondelete="CASCADE"),
        index=True, nullable=False,
    )
    account_id = Column(String(190), nullable=True, index=True)

    code_hash = Column(String(128), nullable=False)     # SHA-256 للرمز الكامل
    code_prefix = Column(String(16), nullable=False)    # RCV-A1B2 (للعرض)
    method = Column(String(16), nullable=False)         # recovery_code | email_otp | sms_otp

    issued_at = Column(BigInteger, nullable=False)
    issued_by = Column(String(120), nullable=False)     # admin username أو 'system'
    expires_at = Column(BigInteger, nullable=True)
    used_at = Column(BigInteger, nullable=True)
    revoked_at = Column(BigInteger, nullable=True)
    revoked_by = Column(String(120), nullable=True)

    attempt_count = Column(Integer, nullable=False, server_default=text("0"))
    max_attempts = Column(Integer, nullable=False, server_default=text("5"))

    __table_args__ = (
        Index("ux_recovery_code_hash", "code_hash", unique=True),
        Index("ix_recovery_code_active", "code", "revoked_at", "used_at"),
    )


# ═══════════════════════════════════════════════════════════
#  جديد — OTP للتحقق من الإيميل/الرقم قبل الاعتماد
# ═══════════════════════════════════════════════════════════
class BindingOtp(Base):
    __tablename__ = "binding_otps"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(
        String, ForeignKey("subscription_codes.code", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    channel = Column(String(8), nullable=False)     # email | sms
    target = Column(String(190), nullable=False)    # الإيميل/الرقم المراد ربطه
    otp_hash = Column(String(128), nullable=False)

    issued_at = Column(BigInteger, nullable=False)
    expires_at = Column(BigInteger, nullable=False)
    verified_at = Column(BigInteger, nullable=True)
    attempt_count = Column(Integer, nullable=False, server_default=text("0"))
    max_attempts = Column(Integer, nullable=False, server_default=text("5"))

    __table_args__ = (
        Index("ix_binding_otp_code_target", "code", "target"),
    )


# ═══════════════════════════════════════════════════════════
#  جديد — سجل تدقيق كل تعديل إداري من اللوحة
# ═══════════════════════════════════════════════════════════
class AdminAuditLog(Base):
    __tablename__ = "admin_audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    admin_id = Column(String(120), nullable=False, index=True)
    action = Column(String(48), nullable=False, index=True)
    # قيم action المقترحة:
    #   bind_email | unbind_email | bind_phone | unbind_phone | verify_otp
    #   extend_subscription | shorten_subscription | set_status
    #   issue_recovery | revoke_recovery | reset_identity | edit_notes

    target_code = Column(
        String, ForeignKey("subscription_codes.code", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    target_account_id = Column(String(190), nullable=True, index=True)

    field_name = Column(String(64), nullable=True)
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)

    reason = Column(Text, nullable=True)
    ip_address = Column(String, nullable=True)
    metadata_json = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)

    __table_args__ = (
        Index("ix_admin_audit_target_time", "target_code", "created_at"),
        Index("ix_admin_audit_action_time", "action", "created_at"),
    )
