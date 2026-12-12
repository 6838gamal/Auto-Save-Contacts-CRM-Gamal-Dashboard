from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime
from typing import Optional, List


# ═══════════════════════════════════════════════════════════
#  الاشتراك — الحساب الموثوق + الاستعادة + ملخّص الزمن
# ═══════════════════════════════════════════════════════════
class SubscriptionBase(BaseModel):
    code: str = Field(..., description="كود الاشتراك (المفتاح الأساسي)")
    plan_label: str = Field(default="اشتراك مفعل")

    is_subscribed: bool = True
    is_active: bool = True
    is_trial: bool = False
    is_lifetime: bool = False

    duration_minutes: int = 43200
    max_contacts: Optional[int] = None
    used_contacts: int = 0

    # ===== ربط الكود بالحساب (المرجع الثابت) =====
    account_id: Optional[str] = Field(default=None, max_length=190)
    account_type: Optional[str] = Field(default=None, max_length=16)  # email | phone | pending
    recovery_secret_hash: Optional[str] = Field(default=None, max_length=128)
    user_fullname: Optional[str] = Field(default=None, max_length=120)

    # ===== المعرفات المرتبطة بالجهاز =====
    bound_user_id: Optional[str] = None
    current_user_id: Optional[str] = None
    bound_ip: Optional[str] = None  # للتدقيق فقط

    # ===== حالة الحساب والاستعادة =====
    account_status: str = Field(default="active", max_length=16)  # active | suspended | expired
    suspended_at: Optional[int] = None
    restore_requested_at: Optional[int] = None
    last_restored_at: Optional[int] = None
    restore_count: int = 0

    # ===== ملخّص الزمن =====
    subscription_started_at: Optional[int] = None
    subscription_expires_at: Optional[int] = None
    remaining_minutes: Optional[int] = None
    # الحقول القديمة للتوافق
    activated_at: Optional[int] = None
    expires_at: Optional[int] = None

    notes: str = ""

    # ===== بصمة الجهاز =====
    device_id: Optional[str] = ""
    android_id: Optional[str] = None
    install_uuid: Optional[str] = None
    public_ip: Optional[str] = None
    local_ip: Optional[str] = None
    location_info: Optional[str] = None
    device_model: Optional[str] = None
    os_version: Optional[str] = None
    network_type: Optional[str] = None

    # ===== عدّادات جهات الاتصال =====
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


class SubscriptionCreate(SubscriptionBase):
    pass


class SubscriptionUpdate(BaseModel):
    plan_label: Optional[str] = None
    is_subscribed: Optional[bool] = None
    is_active: Optional[bool] = None
    is_trial: Optional[bool] = None
    is_lifetime: Optional[bool] = None
    duration_minutes: Optional[int] = None
    max_contacts: Optional[int] = None
    used_contacts: Optional[int] = None

    # الحساب والاستعادة
    account_id: Optional[str] = Field(default=None, max_length=190)
    account_type: Optional[str] = Field(default=None, max_length=16)
    recovery_secret_hash: Optional[str] = Field(default=None, max_length=128)
    user_fullname: Optional[str] = None
    bound_user_id: Optional[str] = None
    current_user_id: Optional[str] = None
    bound_ip: Optional[str] = None
    account_status: Optional[str] = Field(default=None, max_length=16)
    suspended_at: Optional[int] = None
    restore_requested_at: Optional[int] = None
    last_restored_at: Optional[int] = None
    restore_count: Optional[int] = None

    # ملخّص الزمن
    subscription_started_at: Optional[int] = None
    subscription_expires_at: Optional[int] = None
    remaining_minutes: Optional[int] = None
    activated_at: Optional[int] = None
    expires_at: Optional[int] = None

    notes: Optional[str] = None

    # بصمة الجهاز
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


class SubscriptionResponse(SubscriptionBase):
    model_config = ConfigDict(from_attributes=True)


# ═══════════════════════════════════════════════════════════
#  سجل الأحداث — قراءة/كتابة سجل الاستخدام
# ═══════════════════════════════════════════════════════════
class UsageLogBase(BaseModel):
    code: Optional[str] = None
    account_id: Optional[str] = Field(default=None, max_length=190)
    event_type: Optional[str] = Field(default=None, max_length=48)
    result: Optional[str] = Field(default=None, max_length=16)  # success | failed | blocked | info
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
#  طلبات الاستعادة (للاستخدام في endpoint الاستعادة)
# ═══════════════════════════════════════════════════════════
class RestoreRequest(BaseModel):
    recovery_secret: str = Field(..., min_length=6, max_length=64)
    current_user_id: str = Field(..., min_length=1, max_length=128)
    android_id: Optional[str] = None
    install_uuid: Optional[str] = None
    device_model: Optional[str] = None
    os_version: Optional[str] = None
    network_type: Optional[str] = None
    local_ip: Optional[str] = None
    public_ip: Optional[str] = None


class RestoreResponse(BaseModel):
    status: str  # already_active | restored | not_found | failed
    message: str
    account_id: Optional[str] = None
    account_status: Optional[str] = None
    restore_count: Optional[int] = None
    whatsapp_message: Optional[str] = None  # الرسالة الجاهزة للإرسال


# ═══════════════════════════════════════════════════════════
#  طلب التحقق من صلاحية الاشتراك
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
