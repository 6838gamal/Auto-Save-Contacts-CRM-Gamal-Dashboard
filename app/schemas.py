from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime
from typing import Optional, List


# ═══════════════════════════════════════════════════════════
#  الاشتراك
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


class SubscriptionResponse(SubscriptionBase):
    model_config = ConfigDict(from_attributes=True)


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
    status: str
    message: str
    account_id: Optional[str] = None
    account_status: Optional[str] = None
    restore_count: Optional[int] = None
    whatsapp_message: Optional[str] = None


# ═══════════════════════════════════════════════════════════
#  التحقق الموحّد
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
#  طلبات التصدير (واحدة / عدة / الكل)
# ═══════════════════════════════════════════════════════════
class ExportRequest(BaseModel):
    """تصدير مرن: جهة واحدة، عدة جهات، أو الكل."""
    format: str = Field(default="csv", pattern="^(csv|xlsx)$")
    device_id: Optional[str] = None       # مطلوب إذا scope="device"
    contact_ids: Optional[List[int]] = None  # عدة جهات محددة
    scope: str = Field(default="all", pattern="^(one|many|all)$")
    account_id: Optional[str] = None      # تصدير بحسب الحساب
    codes: Optional[List[str]] = None     # لتصدير الاشتراكات
