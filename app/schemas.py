# ═══════════════════════════════════════════════════════════════════
#  schemas.py — النسخة الكاملة
#  متوافقة مع models.py + crud.py (يشمل الحقول الزمنية المشتقة)
# ═══════════════════════════════════════════════════════════════════

from pydantic import BaseModel, Field, ConfigDict, EmailStr, field_validator
from datetime import datetime
from typing import Optional, List, Literal, Any, Dict


# ═══════════════════════════════════════════════════════════
#  الاشتراك — القراءة العامة
# ═══════════════════════════════════════════════════════════
class SubscriptionBase(BaseModel):
    code: str
    plan_label: str = "اشتراك مفعل"
    is_subscribed: bool = True
    is_active: bool = True
    is_trial: bool = False
    is_lifetime: bool = False
    duration_minutes: int = 43200
    max_contacts: Optional[int] = None
    used_contacts: int = 0

    account_id: Optional[str] = Field(default=None, max_length=190)
    account_type: Optional[str] = Field(default=None, max_length=16)
    recovery_secret_hash: Optional[str] = Field(default=None, max_length=128)
    user_fullname: Optional[str] = Field(default=None, max_length=120)

    bound_user_id: Optional[str] = None
    current_user_id: Optional[str] = None
    bound_ip: Optional[str] = None

    account_status: str = Field(default="active", max_length=16)
    suspended_at: Optional[int] = None
    restore_requested_at: Optional[int] = None
    last_restored_at: Optional[int] = None
    restore_count: int = 0

    subscription_started_at: Optional[int] = None
    subscription_expires_at: Optional[int] = None
    remaining_minutes: Optional[int] = None
    activated_at: Optional[int] = None
    expires_at: Optional[int] = None

    notes: str = ""

    device_id: Optional[str] = ""
    android_id: Optional[str] = None
    install_uuid: Optional[str] = None
    public_ip: Optional[str] = None
    local_ip: Optional[str] = None
    location_info: Optional[str] = None
    device_model: Optional[str] = None
    os_version: Optional[str] = None
    network_type: Optional[str] = None

    saved_contacts_count: int = 0
    free_contacts_used: int = 0
    free_contacts_limit: int = 100
    free_tier_exhausted: bool = False

    app_version: Optional[str] = "1.0"
    first_seen: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    last_used_user_id: Optional[str] = None

    # ===== ربط الإيميل/الرقم =====
    bound_email: Optional[str] = Field(default=None, max_length=190)
    bound_email_verified_at: Optional[int] = None
    bound_phone: Optional[str] = Field(default=None, max_length=40)
    bound_phone_verified_at: Optional[int] = None
    binding_method: Optional[str] = Field(default=None, max_length=16)
    binding_updated_at: Optional[int] = None
    binding_updated_by: Optional[str] = Field(default=None, max_length=120)

    # ===== قفل تفاؤلي + حماية زمنية =====
    identity_version: int = 1
    last_seen_epoch_ms: Optional[int] = None

    # ═══ الحقول الزمنية المشتقة ═══
    elapsed_minutes: Optional[int] = None
    remaining_seconds: Optional[int] = None
    elapsed_seconds: Optional[int] = None
    usage_percent: Optional[int] = None


class SubscriptionCreate(SubscriptionBase):
    pass


class SubscriptionResponse(SubscriptionBase):
    model_config = ConfigDict(from_attributes=True)


# ═══════════════════════════════════════════════════════════
#  تحديث الاشتراك — من التطبيق
# ═══════════════════════════════════════════════════════════
class SubscriptionUpdate(BaseModel):
    plan_label: Optional[str] = None
    is_subscribed: Optional[bool] = None
    is_active: Optional[bool] = None
    is_trial: Optional[bool] = None
    is_lifetime: Optional[bool] = None
    duration_minutes: Optional[int] = None
    max_contacts: Optional[int] = None

    user_fullname: Optional[str] = None
    current_user_id: Optional[str] = None
    bound_ip: Optional[str] = None
    account_status: Optional[str] = Field(default=None, max_length=16)

    subscription_started_at: Optional[int] = None
    subscription_expires_at: Optional[int] = None
    remaining_minutes: Optional[int] = None
    activated_at: Optional[int] = None
    expires_at: Optional[int] = None

    notes: Optional[str] = None
    device_id: Optional[str] = None
    android_id: Optional[str] = None
    install_uuid: Optional[str] = None
    public_ip: Optional[str] = None
    local_ip: Optional[str] = None
    location_info: Optional[str] = None
    device_model: Optional[str] = None
    os_version: Optional[str] = None
    network_type: Optional[str] = None
    app_version: Optional[str] = None
    last_seen_epoch_ms: Optional[int] = None


# ═══════════════════════════════════════════════════════════
#  تعديل انتقائي من اللوحة
# ═══════════════════════════════════════════════════════════
class AdminProfilePatch(BaseModel):
    plan_label: Optional[str] = None
    is_subscribed: Optional[bool] = None
    is_active: Optional[bool] = None
    is_trial: Optional[bool] = None
    is_lifetime: Optional[bool] = None
    duration_minutes: Optional[int] = Field(default=None, ge=0)
    max_contacts: Optional[int] = Field(default=None, ge=0)
    account_status: Optional[Literal["active", "suspended", "pending", "expired"]] = None
    user_fullname: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = None

    subscription_started_at: Optional[int] = Field(default=None, ge=0)
    subscription_expires_at: Optional[int] = Field(default=None, ge=0)

    reason: Optional[str] = Field(default=None, max_length=500)
    identity_version: Optional[int] = Field(default=None, ge=1)

    @field_validator("subscription_expires_at")
    @classmethod
    def _expiry_must_be_after_start(cls, v, info):
        started = info.data.get("subscription_started_at")
        if v is not None and started is not None and v < started:
            raise ValueError("subscription_expires_at must be >= subscription_started_at")
        return v


# ═══════════════════════════════════════════════════════════
#  ربط الإيميل / الرقم
# ═══════════════════════════════════════════════════════════
class BindEmailRequest(BaseModel):
    email: EmailStr
    method: Literal["admin", "otp"] = "admin"
    reason: Optional[str] = Field(default=None, max_length=500)


class BindPhoneRequest(BaseModel):
    phone: str = Field(..., min_length=6, max_length=40, pattern=r"^\+?[0-9 \-]+$")
    method: Literal["admin", "otp"] = "admin"
    reason: Optional[str] = Field(default=None, max_length=500)


class UnbindRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


# ═══════════════════════════════════════════════════════════
#  OTP
# ═══════════════════════════════════════════════════════════
class OtpIssueRequest(BaseModel):
    channel: Literal["email", "sms"]
    target: str = Field(..., min_length=3, max_length=190)
    ttl_seconds: int = Field(default=300, ge=60, le=1800)


class OtpIssueResponse(BaseModel):
    otp_id: int
    channel: str
    target_masked: str
    expires_at: int
    message: str


class OtpVerifyRequest(BaseModel):
    otp_id: int
    otp_code: str = Field(..., min_length=4, max_length=10, pattern=r"^[0-9]+$")


class OtpVerifyResponse(BaseModel):
    verified: bool
    message: str
    binding_committed: bool = False


# ═══════════════════════════════════════════════════════════
#  رموز الاستعادة
# ═══════════════════════════════════════════════════════════
class IssueRecoveryCodeRequest(BaseModel):
    method: Literal["recovery_code", "email_otp", "sms_otp"] = "recovery_code"
    ttl_days: int = Field(default=0, ge=0, le=365)
    reason: Optional[str] = Field(default=None, max_length=500)


class IssueRecoveryCodeResponse(BaseModel):
    recovery_id: int
    raw_code: str
    code_prefix: str
    issued_at: int
    expires_at: Optional[int] = None
    method: str


class RevokeRecoveryCodeRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


class RecoveryCodeItem(BaseModel):
    id: int
    code_prefix: str
    method: str
    issued_at: int
    issued_by: str
    expires_at: Optional[int] = None
    used_at: Optional[int] = None
    revoked_at: Optional[int] = None
    revoked_by: Optional[str] = None
    attempt_count: int
    max_attempts: int
    is_active: bool


class RecoveryCodeListResponse(BaseModel):
    code: str
    count: int
    items: List[RecoveryCodeItem] = []


# ═══════════════════════════════════════════════════════════
#  سجل التدقيق
# ═══════════════════════════════════════════════════════════
class AdminAuditItem(BaseModel):
    id: int
    admin_id: str
    action: str
    target_code: Optional[str] = None
    target_account_id: Optional[str] = None
    field_name: Optional[str] = None
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    reason: Optional[str] = None
    ip_address: Optional[str] = None
    metadata_json: Optional[str] = None
    created_at: datetime


class AdminAuditListResponse(BaseModel):
    target_code: Optional[str] = None
    count: int
    items: List[AdminAuditItem] = []


# ═══════════════════════════════════════════════════════════
#  سجل الأحداث
# ═══════════════════════════════════════════════════════════
class UsageLogBase(BaseModel):
    code: Optional[str] = None
    account_id: Optional[str] = None
    event_type: Optional[str] = None
    result: Optional[str] = None
    used_by_user_id: Optional[str] = None
    used_ip: Optional[str] = None
    device_model: Optional[str] = None
    network_type: Optional[str] = None
    duration_minutes: Optional[int] = None
    remaining_minutes: Optional[int] = None
    expires_at: Optional[int] = None
    message: Optional[str] = None
    metadata_json: Optional[str] = None
    used_at: Optional[datetime] = None


class UsageLogCreate(UsageLogBase):
    pass


class UsageLogResponse(UsageLogBase):
    id: int
    model_config = ConfigDict(from_attributes=True)


# ═══════════════════════════════════════════════════════════
#  الاستعادة
# ═══════════════════════════════════════════════════════════
class RestoreRequest(BaseModel):
    recovery_secret: Optional[str] = Field(default=None, min_length=6, max_length=64)
    recovery_code: Optional[str] = Field(default=None, min_length=8, max_length=64)
    current_user_id: str = Field(..., min_length=1, max_length=128)
    android_id: Optional[str] = None
    install_uuid: Optional[str] = None
    device_model: Optional[str] = None
    os_version: Optional[str] = None
    network_type: Optional[str] = None
    local_ip: Optional[str] = None
    public_ip: Optional[str] = None

    @field_validator("recovery_code")
    @classmethod
    def _at_least_one(cls, v, info):
        secret = info.data.get("recovery_secret")
        if not v and not secret:
            raise ValueError("Either recovery_secret or recovery_code must be provided")
        return v


class RestoreResponse(BaseModel):
    status: str
    message: str
    account_id: Optional[str] = None
    account_status: Optional[str] = None
    restore_count: Optional[int] = None
    whatsapp_message: Optional[str] = None


# ═══════════════════════════════════════════════════════════
#  التحقق الموحد
# ═══════════════════════════════════════════════════════════
class SubscriptionCheckRequest(BaseModel):
    current_user_id: str
    account_id: Optional[str] = None


class SubscriptionCheckResponse(BaseModel):
    is_active: bool
    account_status: str
    remaining_minutes: Optional[int] = None
    subscription_expires_at: Optional[int] = None
    message: Optional[str] = None


# ═══════════════════════════════════════════════════════════
#  جهات الاتصال
# ═══════════════════════════════════════════════════════════
class ContactItem(BaseModel):
    id: Optional[int] = None
    device_id: Optional[str] = None
    account_id: Optional[str] = None
    name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    notes: Optional[str] = None
    saved_at: Optional[datetime] = None


class ContactCreate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=40)
    email: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = None


class ContactBulkCreate(BaseModel):
    contacts: List[ContactCreate]


class ContactsResponse(BaseModel):
    device_id: str
    count: int
    contacts: List[ContactItem] = []


# ═══════════════════════════════════════════════════════════
#  التصدير
# ═══════════════════════════════════════════════════════════
class ExportRequest(BaseModel):
    format: str = Field(default="csv", pattern="^(csv|xlsx)$")
    device_id: Optional[str] = None
    contact_ids: Optional[List[int]] = None
    scope: str = Field(default="all", pattern="^(one|many|all)$")
    account_id: Optional[str] = None
    codes: Optional[List[str]] = None


# ═══════════════════════════════════════════════════════════
#  معاينة واستيراد قاعدة البيانات
# ═══════════════════════════════════════════════════════════
class DatabasePreviewPayload(BaseModel):
    items: List[Dict[str, Any]] = Field(default_factory=list)


class DatabasePreviewItem(BaseModel):
    code: Optional[str] = None
    account_id: Optional[str] = None
    user_fullname: Optional[str] = None
    account_status: Optional[str] = None
    expires_at: Optional[int] = None
    is_lifetime: Optional[bool] = None
    status: Literal["new", "dup", "same", "conflict"]
    reason: Optional[str] = None


class DatabasePreviewCounts(BaseModel):
    new: int = 0
    dup: int = 0
    same: int = 0
    conflict: int = 0


class DatabasePreviewResponse(BaseModel):
    total: int
    counts: DatabasePreviewCounts
    preview: List[DatabasePreviewItem] = Field(default_factory=list)
    has_conflicts: bool = False


class DatabaseImportPayload(BaseModel):
    mode: Literal["merge", "skip_existing"] = "merge"
    skip_same: bool = True
    items: List[Dict[str, Any]] = Field(default_factory=list)
    contacts: List[Dict[str, Any]] = Field(default_factory=list)
    recovery_codes: List[Dict[str, Any]] = Field(default_factory=list)
    admin_audit_logs: List[Dict[str, Any]] = Field(default_factory=list)


class DatabaseImportResponse(BaseModel):
    ok: bool
    message: str
    added: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0
    contacts_added: int = 0
    admin_id: Optional[str] = None
