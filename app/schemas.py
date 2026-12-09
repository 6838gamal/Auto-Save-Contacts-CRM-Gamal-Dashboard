from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime
from typing import Optional, List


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
    bound_user_id: Optional[str] = None
    bound_ip: Optional[str] = None

    # ✨ جديد
    user_fullname: Optional[str] = Field(default=None, max_length=120)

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
    bound_user_id: Optional[str] = None
    bound_ip: Optional[str] = None
    user_fullname: Optional[str] = None   # ✨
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
# ✨ جهات الاتصال
# ═══════════════════════════════════════════════════════════

class ContactItem(BaseModel):
    id: Optional[int] = None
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
    """رفع دفعة جهات اتصال من التطبيق."""
    contacts: List[ContactCreate]


class ContactsResponse(BaseModel):
    device_id: str
    count: int
    contacts: List[ContactItem] = []


class ExportRequest(BaseModel):
    format: str = Field(default="csv", pattern="^(csv|xlsx)$")
    codes: Optional[List[str]] = None
    include_contacts: bool = False
