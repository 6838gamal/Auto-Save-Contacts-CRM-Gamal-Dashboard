# ═══════════════════════════════════════════════════════════════════
#  routers/mobile_api.py — النسخة الكاملة النهائية
#  متوافقة مع: models.py + crud.py + schemas.py + database.py
#  تُرجع كل الحقول التي يتوقعها التطبيق في SubscriptionApiResponse
# ═══════════════════════════════════════════════════════════════════

import os
import uuid as _uuid
import hashlib
from typing import Optional, Any
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session
from sqlalchemy import text

from ..database import get_db
from .. import crud, crud_contacts, schemas


router = APIRouter(prefix="/api", tags=["Mobile App"])


# ═══════════════════════════════════════════════════════════════════
#  التحقق من مفتاح API
# ═══════════════════════════════════════════════════════════════════

MOBILE_API_KEY = os.getenv("MOBILE_API_KEY", "").strip()


def verify_mobile_key(x_api_key: Optional[str] = Header(None)):
    if not MOBILE_API_KEY:
        return
    if not x_api_key or x_api_key != MOBILE_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


# ═══════════════════════════════════════════════════════════════════
#  Pydantic Models
# ═══════════════════════════════════════════════════════════════════

class ConnectRequest(BaseModel):
    user_id: str
    device_id: str = ""
    android_id: str
    install_uuid: str
    public_ip: str
    local_ip: str
    location_info: str
    device_model: str
    os_version: str
    network_type: str
    saved_contacts_count: int = 0
    free_contacts_used: int = 0
    free_contacts_limit: int = 100
    free_tier_exhausted: bool = False
    plan_type: str = "FREE"
    active_code: Optional[str] = None
    app_version: str = "1.0"

    # ═══ الحقول الزمنية (يرسلها التطبيق) ═══
    elapsed_minutes: Optional[int] = None
    elapsed_seconds: Optional[int] = None
    remaining_minutes: Optional[int] = None
    remaining_seconds: Optional[int] = None
    subscription_started_at: Optional[int] = None
    subscription_expires_at: Optional[int] = None

    # ═══ الحساب والربط ═══
    account_id: Optional[str] = None
    account_type: Optional[str] = None
    account_status: Optional[str] = None
    recovery_secret_hash: Optional[str] = None
    restore_count: Optional[int] = None
    bound_email: Optional[EmailStr] = None
    bound_phone: Optional[str] = Field(default=None, max_length=40)


class ActivateRequest(BaseModel):
    code: str
    user_id: str
    device_id: str = ""
    android_id: str
    install_uuid: str
    public_ip: str
    local_ip: str
    location_info: str
    device_model: str
    os_version: str
    network_type: str
    saved_contacts_count: int = 0
    app_version: str = "1.0"
    account_id: Optional[str] = None
    account_type: Optional[str] = None
    recovery_secret: Optional[str] = None

    # ═══ الحقول الزمنية ═══
    elapsed_minutes: Optional[int] = None
    elapsed_seconds: Optional[int] = None
    remaining_minutes: Optional[int] = None
    remaining_seconds: Optional[int] = None
    subscription_started_at: Optional[int] = None
    subscription_expires_at: Optional[int] = None

    # ═══ الحساب والربط ═══
    account_status: Optional[str] = None
    recovery_secret_hash: Optional[str] = None
    bound_email: Optional[EmailStr] = None
    bound_phone: Optional[str] = Field(default=None, max_length=40)


class VerifyRequest(BaseModel):
    code: str
    user_id: str
    device_id: str = ""
    android_id: str
    public_ip: str
    local_ip: str
    device_model: str
    saved_contacts_count: int = 0
    used_quota_count: int = 0

    # ═══ الحقول الزمنية (مهمة جدًا) ═══
    elapsed_minutes: Optional[int] = None
    elapsed_seconds: Optional[int] = None
    remaining_minutes: Optional[int] = None
    remaining_seconds: Optional[int] = None
    subscription_started_at: Optional[int] = None
    subscription_expires_at: Optional[int] = None

    # ═══ الحساب ═══
    account_id: Optional[str] = None
    account_type: Optional[str] = None
    account_status: Optional[str] = None


class UsageRequest(BaseModel):
    code: str
    user_id: str
    device_id: str = ""
    public_ip: str
    used_contacts: int
    total_contacts: int
    plan_type: str = "SUBSCRIBED"

    # ═══ الحقول الزمنية ═══
    elapsed_minutes: Optional[int] = None
    elapsed_seconds: Optional[int] = None
    remaining_minutes: Optional[int] = None
    remaining_seconds: Optional[int] = None
    subscription_started_at: Optional[int] = None
    subscription_expires_at: Optional[int] = None

    account_id: Optional[str] = None
    account_type: Optional[str] = None


class ReviewRequest(BaseModel):
    user_id: str
    device_id: str = ""
    requested_code: str = ""
    public_ip: str
    local_ip: str
    device_model: str
    location_info: str
    saved_contacts_count: int = 0
    notes: str = ""
    account_id: Optional[str] = None
    account_type: Optional[str] = None


class UsageLogRequest(BaseModel):
    user_id: str
    device_id: str = ""
    ip: Optional[str] = None


class RestoreRequestMobile(BaseModel):
    recovery_secret: Optional[str] = Field(default=None, min_length=6, max_length=64)
    recovery_code: Optional[str] = Field(default=None, min_length=8, max_length=64)
    current_user_id: str
    android_id: Optional[str] = None
    install_uuid: Optional[str] = None
    device_model: Optional[str] = None
    os_version: Optional[str] = None
    network_type: Optional[str] = None
    local_ip: Optional[str] = None
    public_ip: Optional[str] = None


class RecoveryCodeRequestBody(BaseModel):
    user_id: str
    code: str
    reason: Optional[str] = Field(default=None, max_length=500)


# ═══════════════════════════════════════════════════════════════════
#  دوال مساعدة
# ═══════════════════════════════════════════════════════════════════

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_ms() -> int:
    return int(_now_utc().timestamp() * 1000)


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.strip().encode("utf-8")).hexdigest()


def _find_row_by_identity(db: Session, req: ConnectRequest) -> Optional[str]:
    row = db.execute(text("""
        SELECT code FROM subscription_codes
        WHERE install_uuid = :uuid
           OR (current_user_id = :uid AND current_user_id IS NOT NULL AND current_user_id != '')
           OR (bound_user_id = :uid AND bound_user_id IS NOT NULL AND bound_user_id != '')
           OR (bound_email = :email AND :email IS NOT NULL AND :email != '')
           OR (bound_phone = :phone AND :phone IS NOT NULL AND :phone != '')
           OR (code = :active_code AND :active_code IS NOT NULL AND :active_code != '')
        ORDER BY
            CASE WHEN install_uuid = :uuid THEN 0
                 WHEN current_user_id = :uid THEN 1
                 WHEN bound_user_id = :uid THEN 2
                 WHEN bound_email = :email THEN 3
                 WHEN bound_phone = :phone THEN 4
                 ELSE 5 END
        LIMIT 1
    """), {
        "uuid": req.install_uuid,
        "uid": req.user_id,
        "email": (str(req.bound_email).strip().lower() if req.bound_email else ""),
        "phone": (req.bound_phone.strip() if req.bound_phone else ""),
        "active_code": (req.active_code or "").strip().upper(),
    }).fetchone()
    return row[0] if row else None


# ═══════════════════════════════════════════════════════════════════
#  ⭐ الدالة الموحدة لبناء استجابة كاملة
# ═══════════════════════════════════════════════════════════════════

def _build_subscription_response(
    db: Session,
    code: str,
    status_override: Optional[str] = None,
    message_override: Optional[str] = None,
) -> dict:
    """
    يبني استجابة SubscriptionApiResponse كاملة من صف subscription_codes.
    يستخدمه connect و verify و activate و usage لضمان اتساق كل الحقول.
    """
    row = db.execute(text("""
        SELECT
            code, plan_label, is_subscribed, is_active, is_trial, is_lifetime,
            duration_minutes, max_contacts, used_contacts,
            account_id, account_type, user_fullname,
            bound_user_id, current_user_id, bound_ip,
            account_status, suspended_at, restore_requested_at,
            last_restored_at, restore_count,
            subscription_started_at, subscription_expires_at,
            remaining_minutes, activated_at, expires_at,
            device_id, android_id, install_uuid,
            public_ip, local_ip, location_info, device_model,
            os_version, network_type,
            saved_contacts_count, free_contacts_used, free_contacts_limit,
            free_tier_exhausted, app_version,
            bound_email, bound_email_verified_at,
            bound_phone, bound_phone_verified_at,
            binding_method, binding_updated_at, binding_updated_by,
            recovery_secret_hash,
            first_seen, last_seen, created_at
        FROM subscription_codes
        WHERE code = :code
    """), {"code": code.strip().upper()}).fetchone()

    if not row:
        return {
            "valid": False,
            "is_subscribed": False,
            "is_active": False,
            "is_trial": False,
            "is_lifetime": False,
            "status": "not_found",
            "message": "الكود غير موجود",
            "code": code.strip().upper(),
        }

    m = dict(row._mapping)
    now_ms = _now_ms()
    effective_expires = m.get("subscription_expires_at") or m.get("expires_at")
    started = (
        m.get("subscription_started_at")
        or m.get("activated_at")
        or m.get("created_at")  # ← fallback مهم
    )
    if isinstance(started, datetime):
        started = int(started.timestamp() * 1000)
    is_lifetime = bool(m.get("is_lifetime"))

    # حساب المتبقي
    remaining_secs = None
    remaining_mins = m.get("remaining_minutes")
    if is_lifetime:
        remaining_secs = None
        remaining_mins = None
    elif effective_expires:
        remaining_secs = max(0, (int(effective_expires) - now_ms) // 1000)
        remaining_mins = remaining_secs // 60

    # حساب elapsed
    elapsed_secs = None
    elapsed_mins = None
    if started:
        elapsed_secs = max(0, (now_ms - int(started)) // 1000)
        elapsed_mins = elapsed_secs // 60

    # تحديد الحالة الفعلية
    account_status = m.get("account_status") or "active"
    is_expired = bool(
        not is_lifetime
        and effective_expires
        and int(effective_expires) < now_ms
    )
    is_suspended = account_status == "suspended"

    final_active = bool(
        m.get("is_active")
        and m.get("is_subscribed")
        and not is_suspended
        and not is_expired
    )

    if status_override:
        status_value = status_override
    elif is_suspended:
        status_value = "suspended"
    elif is_expired:
        status_value = "expired"
    elif final_active:
        status_value = "active"
    else:
        status_value = "inactive"

    if message_override:
        message_value = message_override
    elif is_suspended:
        message_value = "الحساب موقوف — يرجى التواصل مع الدعم"
    elif is_expired:
        message_value = "الاشتراك منتهي"
    elif final_active:
        message_value = "الاشتراك فعّال"
    else:
        message_value = "الاشتراك غير فعّال"

    return {
        # ═══ الحقول الأساسية ═══
        "valid": final_active,
        "is_subscribed": bool(m.get("is_subscribed")),
        "is_active": bool(m.get("is_active")),
        "is_trial": bool(m.get("is_trial")),
        "is_lifetime": is_lifetime,
        "status": status_value,
        "message": message_value,
        "code": m.get("code", ""),
        "plan_label": m.get("plan_label", ""),
        "plan_type": m.get("account_type") or "FREE",

        # ═══ المدة والحدود ═══
        "duration_minutes": m.get("duration_minutes") or 0,
        "max_contacts": m.get("max_contacts"),
        "used_contacts": m.get("used_contacts") or 0,
        "deleted_contacts_count": 0,
        "free_contacts_used": m.get("free_contacts_used") or 0,
        "free_contacts_limit": m.get("free_contacts_limit") or 100,
        "free_tier_exhausted": bool(m.get("free_tier_exhausted")),

        # ═══ الزمن ═══
        "activated_at": m.get("activated_at"),
        "subscription_started_at": started,
        "expires_at": effective_expires,
        "subscription_expires_at": effective_expires,
        "remaining_minutes": remaining_mins,
        "remaining_seconds": remaining_secs,
        "elapsed_minutes": elapsed_mins,
        "elapsed_seconds": elapsed_secs,

        # ═══ الحساب ═══
        "account_id": m.get("account_id"),
        "account_type": m.get("account_type"),
        "account_status": account_status,

        # ═══ الربط ═══
        "email": m.get("bound_email"),
        "phone": m.get("bound_phone"),
        "bound_email": m.get("bound_email"),
        "bound_phone": m.get("bound_phone"),
        "bound_email_verified_at": m.get("bound_email_verified_at"),
        "bound_phone_verified_at": m.get("bound_phone_verified_at"),
        "binding_method": m.get("binding_method"),
        "binding_updated_at": m.get("binding_updated_at"),
        "binding_updated_by": m.get("binding_updated_by"),

        # ═══ الهوية والجهاز ═══
        "recovery_secret_hash": m.get("recovery_secret_hash"),
        "bound_user_id": m.get("bound_user_id"),
        "current_user_id": m.get("current_user_id"),
        "bound_ip": m.get("bound_ip"),
        "device_id": m.get("device_id"),
        "android_id": m.get("android_id"),
        "install_uuid": m.get("install_uuid"),
        "public_ip": m.get("public_ip"),
        "local_ip": m.get("local_ip"),
        "location_info": m.get("location_info"),
        "device_model": m.get("device_model"),
        "os_version": m.get("os_version"),
        "network_type": m.get("network_type"),

        # ═══ الاستعادة ═══
        "restore_count": m.get("restore_count") or 0,
        "suspended_at": m.get("suspended_at"),
        "restore_requested_at": m.get("restore_requested_at"),
        "last_restored_at": m.get("last_restored_at"),

        # ═══ إعدادات ═══
        "enforce_ip_lock": False,
        "prevent_duplicate_per_device": True,

        # ═══ إضافي ═══
        "app_version": m.get("app_version"),
        "first_seen": m.get("first_seen").isoformat() if m.get("first_seen") else None,
        "last_seen": m.get("last_seen").isoformat() if m.get("last_seen") else None,
    }


# ═══════════════════════════════════════════════════════════════════
#  Endpoints — الاشتراك
# ═══════════════════════════════════════════════════════════════════

@router.post("/subscription/connect", dependencies=[Depends(verify_mobile_key)])
def connect(req: ConnectRequest, db: Session = Depends(get_db)):
    code = _find_row_by_identity(db, req)
    now_ms = _now_ms()

    bound_email = (str(req.bound_email).strip().lower() if req.bound_email else None)
    bound_phone = (req.bound_phone.strip() if req.bound_phone else None)

    if code:
        # تحديث + تخزين الحقول الزمنية من التطبيق
        db.execute(text("""
            UPDATE subscription_codes SET
                current_user_id = COALESCE(NULLIF(current_user_id, ''), :user_id),
                bound_user_id = COALESCE(NULLIF(bound_user_id, ''), :user_id),
                device_id = :device_id,
                android_id = :android_id,
                install_uuid = :install_uuid,
                public_ip = :public_ip,
                local_ip = :local_ip,
                location_info = :location_info,
                device_model = :device_model,
                os_version = :os_version,
                network_type = :network_type,
                saved_contacts_count = :saved_contacts_count,
                free_contacts_used = :free_contacts_used,
                free_contacts_limit = :free_contacts_limit,
                free_tier_exhausted = :free_tier_exhausted,
                app_version = :app_version,
                bound_email = COALESCE(NULLIF(bound_email, ''), :bound_email),
                bound_phone = COALESCE(NULLIF(bound_phone, ''), :bound_phone),
                bound_email_verified_at = CASE
                    WHEN bound_email IS NULL AND :bound_email IS NOT NULL
                    THEN :now_ms ELSE bound_email_verified_at END,
                bound_phone_verified_at = CASE
                    WHEN bound_phone IS NULL AND :bound_phone IS NOT NULL
                    THEN :now_ms ELSE bound_phone_verified_at END,
                binding_method = CASE
                    WHEN binding_method IS NULL AND (:bound_email IS NOT NULL OR :bound_phone IS NOT NULL)
                    THEN 'app_connect' ELSE binding_method END,
                activated_at = COALESCE(activated_at, :req_started, :now_ms),
                subscription_started_at = COALESCE(subscription_started_at, :req_started, :now_ms),
                subscription_expires_at = COALESCE(subscription_expires_at, :req_expires),
                remaining_minutes = COALESCE(:req_remaining, remaining_minutes),
                identity_version = COALESCE(identity_version, 1) + 1,
                last_seen_epoch_ms = GREATEST(
                    COALESCE(last_seen_epoch_ms, 0), :now_ms
                ),
                last_seen = NOW(),
                updated_at = NOW()
            WHERE code = :code
        """), {
            **req.model_dump(exclude={"bound_email", "bound_phone"}),
            "code": code,
            "bound_email": bound_email,
            "bound_phone": bound_phone,
            "req_started": req.subscription_started_at,
            "req_expires": req.subscription_expires_at,
            "req_remaining": req.remaining_minutes,
            "now_ms": now_ms,
        })
    else:
        code = f"DEV-{_uuid.uuid4().hex[:12].upper()}"
        db.execute(text("""
            INSERT INTO subscription_codes (
                code, plan_label, is_subscribed, is_active, is_trial, is_lifetime,
                duration_minutes, max_contacts, used_contacts,
                bound_user_id, current_user_id, bound_ip,
                activated_at, expires_at, notes,
                created_at, updated_at,
                device_id, android_id, install_uuid,
                public_ip, local_ip, location_info, device_model,
                os_version, network_type, saved_contacts_count,
                free_contacts_used, free_contacts_limit, free_tier_exhausted,
                app_version, first_seen, last_seen,
                account_status, restore_count,
                bound_email, bound_phone,
                bound_email_verified_at, bound_phone_verified_at,
                binding_method, identity_version, last_seen_epoch_ms,
                subscription_started_at, subscription_expires_at, remaining_minutes
            ) VALUES (
                :code, 'FREE', TRUE, FALSE, FALSE, FALSE,
                43200, NULL, 0,
                :user_id, :user_id, :public_ip,
                NULL, NULL, '',
                NOW(), NOW(),
                :device_id, :android_id, :install_uuid,
                :public_ip, :local_ip, :location_info, :device_model,
                :os_version, :network_type, :saved_contacts_count,
                :free_contacts_used, :free_contacts_limit, :free_tier_exhausted,
                :app_version, NOW(), NOW(),
                'active', 0,
                :bound_email, :bound_phone,
                CASE WHEN :bound_email IS NOT NULL THEN :now_ms ELSE NULL END,
                CASE WHEN :bound_phone IS NOT NULL THEN :now_ms ELSE NULL END,
                CASE WHEN (:bound_email IS NOT NULL OR :bound_phone IS NOT NULL)
                     THEN 'app_connect' ELSE NULL END,
                1, :now_ms,
                :req_started, :req_expires, :req_remaining
            )
        """), {
            **req.model_dump(exclude={"bound_email", "bound_phone"}),
            "code": code,
            "bound_email": bound_email,
            "bound_phone": bound_phone,
            "req_started": req.subscription_started_at or now_ms,
            "req_expires": req.subscription_expires_at,
            "req_remaining": req.remaining_minutes,
            "now_ms": now_ms,
        })

    db.commit()

    crud.log_event(
        db=db, event_type="DEVICE_CONNECTED", result="success",
        message="اتصال جهاز جديد",
        code=code,
        used_by_user_id=req.user_id,
        used_ip=req.public_ip,
        device_model=req.device_model,
        network_type=req.network_type,
    )

    return _build_subscription_response(
        db, code,
        status_override="connected",
        message_override="تم الاتصال بنجاح",
    )


@router.post("/subscription/activate", dependencies=[Depends(verify_mobile_key)])
def activate(req: ActivateRequest, db: Session = Depends(get_db)):
    code_clean = req.code.strip().upper()

    row = db.execute(text("""
        SELECT code, account_id, bound_user_id, plan_label,
               activated_at, expires_at, duration_minutes, is_lifetime,
               bound_email, bound_phone, account_status
        FROM subscription_codes
        WHERE code = :code
    """), {"code": code_clean}).fetchone()

    if not row:
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود غير موجود",
            "code": code_clean,
        }

    (
        _code_found, account_id_db, bound_user,
        plan_label, _activated_at, expires_at,
        duration_minutes, is_lifetime,
        bound_email_db, bound_phone_db, current_status,
    ) = row

    req_email = (str(req.bound_email).strip().lower() if req.bound_email else None)
    req_phone = (req.bound_phone.strip() if req.bound_phone else None)

    if bound_email_db and req_email and bound_email_db != req_email:
        crud.log_event(
            db=db, event_type="CODE_ACTIVATION_FAILED", result="failed",
            message="محاولة تفعيل كود مرتبط بإيميل آخر",
            account_id=req_email, code=code_clean,
            used_by_user_id=req.user_id, used_ip=req.public_ip,
        )
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود مستخدم من حساب آخر (إيميل)",
            "code": code_clean,
        }

    if bound_phone_db and req_phone and bound_phone_db != req_phone:
        crud.log_event(
            db=db, event_type="CODE_ACTIVATION_FAILED", result="failed",
            message="محاولة تفعيل كود مرتبط برقم آخر",
            account_id=req_phone, code=code_clean,
            used_by_user_id=req.user_id, used_ip=req.public_ip,
        )
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود مستخدم من حساب آخر (رقم)",
            "code": code_clean,
        }

    if account_id_db and req.account_id and account_id_db != req.account_id.strip().lower():
        crud.log_event(
            db=db, event_type="CODE_ACTIVATION_FAILED", result="failed",
            message="محاولة تفعيل كود مرتبط بحساب آخر",
            account_id=req.account_id, code=code_clean,
            used_by_user_id=req.user_id, used_ip=req.public_ip,
        )
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود مستخدم من حساب آخر",
            "code": code_clean,
        }

    if (bound_user and bound_user != req.user_id
            and not account_id_db
            and not bound_email_db
            and not bound_phone_db):
        crud.log_event(
            db=db, event_type="CODE_ACTIVATION_FAILED", result="failed",
            message="محاولة تفعيل كود مرتبط بجهاز آخر",
            account_id=req.account_id, code=code_clean,
            used_by_user_id=req.user_id, used_ip=req.public_ip,
        )
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود مستخدم من جهاز آخر",
            "code": code_clean,
        }

    now_ms = _now_ms()
    started_ms = _activated_at or req.subscription_started_at or now_ms
    expires_ms = expires_at or req.subscription_expires_at
    if not expires_ms and duration_minutes:
        expires_ms = started_ms + (duration_minutes * 60 * 1000)

    recovery_hash = None
    if req.recovery_secret:
        recovery_hash = _hash_secret(req.recovery_secret)

    effective_status = current_status if current_status == "suspended" else "active"

    db.execute(text("""
        UPDATE subscription_codes SET
            account_id = COALESCE(NULLIF(account_id, ''), :account_id),
            account_type = COALESCE(NULLIF(account_type, ''), :account_type),
            recovery_secret_hash = COALESCE(NULLIF(recovery_secret_hash, ''), :recovery_hash),
            bound_user_id = :user_id,
            current_user_id = :user_id,
            bound_ip = :public_ip,
            bound_email = COALESCE(NULLIF(bound_email, ''), :bound_email),
            bound_phone = COALESCE(NULLIF(bound_phone, ''), :bound_phone),
            bound_email_verified_at = CASE
                WHEN bound_email IS NULL AND :bound_email IS NOT NULL
                THEN :now_ms ELSE bound_email_verified_at END,
            bound_phone_verified_at = CASE
                WHEN bound_phone IS NULL AND :bound_phone IS NOT NULL
                THEN :now_ms ELSE bound_phone_verified_at END,
            binding_method = COALESCE(
                NULLIF(binding_method, ''),
                CASE WHEN (:bound_email IS NOT NULL OR :bound_phone IS NOT NULL)
                     THEN 'app_activate' ELSE NULL END
            ),
            activated_at = COALESCE(activated_at, :now_ms),
            subscription_started_at = COALESCE(subscription_started_at, :now_ms),
            subscription_expires_at = COALESCE(subscription_expires_at, :expires_ms),
            expires_at = COALESCE(expires_at, :expires_ms),
            device_id = :device_id,
            android_id = :android_id,
            install_uuid = :install_uuid,
            public_ip = :public_ip,
            local_ip = :local_ip,
            location_info = :location_info,
            device_model = :device_model,
            os_version = :os_version,
            network_type = :network_type,
            saved_contacts_count = :saved_contacts_count,
            app_version = :app_version,
            is_active = TRUE,
            is_subscribed = TRUE,
            account_status = :effective_status,
            remaining_minutes = CASE
                WHEN :expires_ms IS NOT NULL
                THEN GREATEST(0, (:expires_ms - :now_ms) / 60000)
                ELSE NULL
            END,
            identity_version = COALESCE(identity_version, 1) + 1,
            last_seen_epoch_ms = GREATEST(COALESCE(last_seen_epoch_ms, 0), :now_ms),
            last_seen = NOW(),
            updated_at = NOW()
        WHERE code = :code
    """), {
        **req.model_dump(exclude={"bound_email", "bound_phone"}),
        "code": code_clean,
        "now_ms": now_ms,
        "expires_ms": expires_ms,
        "account_id": (req.account_id.strip().lower() if req.account_id else None),
        "account_type": req.account_type,
        "recovery_hash": recovery_hash,
        "bound_email": req_email,
        "bound_phone": req_phone,
        "effective_status": effective_status,
    })
    db.commit()

    crud.log_event(
        db=db, event_type="CODE_ACTIVATED", result="success",
        message="تفعيل كود اشتراك بنجاح",
        account_id=req.account_id or req_email or req_phone,
        code=code_clean,
        used_by_user_id=req.user_id, used_ip=req.public_ip,
        device_model=req.device_model, network_type=req.network_type,
        duration_minutes=duration_minutes,
        expires_at=expires_ms,
        metadata={
            "plan_label": plan_label,
            "is_lifetime": is_lifetime,
            "bound_email": req_email,
            "bound_phone": req_phone,
        },
    )

    return _build_subscription_response(
        db, code_clean,
        status_override="activated",
        message_override="تم تفعيل الاشتراك بنجاح",
    )


@router.post("/subscription/verify", dependencies=[Depends(verify_mobile_key)])
def verify(req: VerifyRequest, db: Session = Depends(get_db)):
    code_clean = req.code.strip().upper()
    now_ms = _now_ms()

    exists = db.execute(
        text("SELECT 1 FROM subscription_codes WHERE code = :code"),
        {"code": code_clean},
    ).fetchone()

    if not exists:
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود غير موجود",
            "code": code_clean,
        }

    # تحديث + تخزين الحقول الزمنية من التطبيق
    db.execute(text("""
        UPDATE subscription_codes SET
            last_seen = NOW(),
            saved_contacts_count = :cnt,
            public_ip = :ip,
            local_ip = :lip,
            device_model = :dm,
            subscription_started_at = COALESCE(:req_started, subscription_started_at),
            subscription_expires_at = COALESCE(:req_expires, subscription_expires_at),
            remaining_minutes = COALESCE(:req_remaining, remaining_minutes),
            last_seen_epoch_ms = GREATEST(COALESCE(last_seen_epoch_ms, 0), :now_ms),
            updated_at = NOW()
        WHERE code = :code
    """), {
        "cnt": req.saved_contacts_count,
        "ip": req.public_ip,
        "lip": req.local_ip,
        "dm": req.device_model,
        "code": code_clean,
        "now_ms": now_ms,
        "req_started": req.subscription_started_at,
        "req_expires": req.subscription_expires_at,
        "req_remaining": req.remaining_minutes,
    })
    db.commit()

    response = _build_subscription_response(db, code_clean)

    sub = crud.get_subscription(db, code_clean)
    if sub:
        if sub.current_user_id and sub.current_user_id != req.user_id:
            response["valid"] = False
            response["is_active"] = False
            response["status"] = "suspended"
            response["message"] = "الحساب مربوط بجهاز آخر — يرجى الاستعادة"
        elif not sub.current_user_id and sub.bound_user_id and sub.bound_user_id != req.user_id:
            response["valid"] = False
            response["is_active"] = False
            response["status"] = "suspended"
            response["message"] = "الحساب مربوط بجهاز آخر — يرجى الاستعادة"

    crud.log_event(
        db=db, event_type="SUBSCRIPTION_CHECK",
        result=("success" if response["valid"] else "failed"),
        message=response.get("message", ""),
        code=code_clean,
        used_by_user_id=req.user_id,
        used_ip=req.public_ip,
        remaining_minutes=response.get("remaining_minutes"),
        expires_at=response.get("expires_at"),
    )

    return response


@router.post("/subscription/usage", dependencies=[Depends(verify_mobile_key)])
def usage(req: UsageRequest, db: Session = Depends(get_db)):
    code_clean = req.code.strip().upper()
    now_ms = _now_ms()

    db.execute(text("""
        UPDATE subscription_codes SET
            saved_contacts_count = :used,
            used_contacts = :used,
            subscription_started_at = COALESCE(:req_started, subscription_started_at),
            subscription_expires_at = COALESCE(:req_expires, subscription_expires_at),
            remaining_minutes = COALESCE(:req_remaining, remaining_minutes),
            last_seen_epoch_ms = GREATEST(COALESCE(last_seen_epoch_ms, 0), :now_ms),
            last_seen = NOW(),
            updated_at = NOW()
        WHERE code = :code
    """), {
        "used": req.used_contacts,
        "code": code_clean,
        "now_ms": now_ms,
        "req_started": req.subscription_started_at,
        "req_expires": req.subscription_expires_at,
        "req_remaining": req.remaining_minutes,
    })
    db.commit()

    response = _build_subscription_response(db, code_clean)
    response["message"] = "تم تحديث الاستخدام"
    response["used_contacts"] = req.used_contacts
    return response


@router.post("/subscription/review-request", dependencies=[Depends(verify_mobile_key)])
def review_request(req: ReviewRequest, db: Session = Depends(get_db)):
    code = f"REV-{_uuid.uuid4().hex[:12].upper()}"
    now_ms = _now_ms()

    db.execute(text("""
        INSERT INTO subscription_codes (
            code, plan_label, is_subscribed, is_active, is_trial, is_lifetime,
            duration_minutes, max_contacts, used_contacts,
            bound_user_id, current_user_id, bound_ip,
            activated_at, expires_at, notes,
            created_at, updated_at,
            device_id, android_id, install_uuid,
            public_ip, local_ip, location_info, device_model,
            os_version, network_type, saved_contacts_count,
            app_version, first_seen, last_seen,
            account_id, account_type, account_status, restore_count,
            identity_version, last_seen_epoch_ms
        ) VALUES (
            :code, 'طلب مراجعة', FALSE, FALSE, FALSE, FALSE,
            0, NULL, 0,
            :user_id, :user_id, :public_ip,
            NULL, NULL, :notes,
            NOW(), NOW(),
            :device_id, NULL, NULL,
            :public_ip, :local_ip, :location_info, :device_model,
            NULL, NULL, :saved_contacts_count,
            NULL, NOW(), NOW(),
            :account_id, :account_type, 'active', 0,
            1, :now_ms
        )
    """), {
        **req.model_dump(),
        "code": code,
        "notes": req.notes or "طلب مراجعة",
        "account_id": (req.account_id.strip().lower() if req.account_id else None),
        "now_ms": now_ms,
    })
    db.commit()

    return {
        "valid": True,
        "is_subscribed": False,
        "is_active": False,
        "status": "review_requested",
        "message": "تم استلام طلبك، سيتم مراجعته قريباً",
        "code": code,
    }


# ═══════════════════════════════════════════════════════════════════
#  الاستعادة
# ═══════════════════════════════════════════════════════════════════

@router.post("/subscription/restore", dependencies=[Depends(verify_mobile_key)])
def restore(req: RestoreRequestMobile, db: Session = Depends(get_db)):
    if req.recovery_code:
        result = crud.restore_by_code(
            db=db,
            raw_code=req.recovery_code,
            current_user_id=req.current_user_id,
            android_id=req.android_id,
            install_uuid=req.install_uuid,
            device_model=req.device_model,
            os_version=req.os_version,
            network_type=req.network_type,
            local_ip=req.local_ip,
            public_ip=req.public_ip,
        )
    elif req.recovery_secret:
        result = crud.restore_by_secret(
            db=db,
            recovery_secret=req.recovery_secret,
            current_user_id=req.current_user_id,
            android_id=req.android_id,
            install_uuid=req.install_uuid,
            device_model=req.device_model,
            os_version=req.os_version,
            network_type=req.network_type,
            local_ip=req.local_ip,
            public_ip=req.public_ip,
        )
    else:
        raise HTTPException(
            status_code=400,
            detail="يجب إرسال recovery_code أو recovery_secret",
        )

    if result["status"] == "not_found":
        raise HTTPException(status_code=404, detail=result["message"])
    return result


# ═══════════════════════════════════════════════════════════════════
#  طلب إصدار رمز استعادة من التطبيق
# ═══════════════════════════════════════════════════════════════════

@router.post(
    "/subscription/recovery-code/request",
    dependencies=[Depends(verify_mobile_key)],
)
def request_recovery_code(req: RecoveryCodeRequestBody, db: Session = Depends(get_db)):
    sub = crud.get_subscription(db, req.code)
    if not sub:
        raise HTTPException(status_code=404, detail="الكود غير موجود")

    if sub.current_user_id and sub.current_user_id != req.user_id:
        raise HTTPException(status_code=403, detail="هذا الكود لا يخص هذا المستخدم")

    result = crud.issue_recovery_code(
        db=db,
        code=req.code,
        req=schemas.IssueRecoveryCodeRequest(
            method="recovery_code",
            ttl_days=0,
            reason=req.reason or "طلب من التطبيق",
        ),
        admin_id=f"app:{req.user_id}",
        ip_address=None,
    )
    if not result:
        raise HTTPException(status_code=500, detail="فشل إصدار الرمز")

    return {
        "status": "issued",
        "recovery_id": result["recovery_id"],
        "raw_code": result["raw_code"],
        "code_prefix": result["code_prefix"],
        "issued_at": result["issued_at"],
        "method": result["method"],
        "message": "احفظ هذا الرمز في مكان آمن — لن يُعرض مرة أخرى",
    }


# ═══════════════════════════════════════════════════════════════════
#  تسجيل استخدام كود
# ═══════════════════════════════════════════════════════════════════

@router.post(
    "/mobile/subscriptions/{code}/use",
    dependencies=[Depends(verify_mobile_key)],
)
def log_usage(code: str, req: UsageLogRequest, db: Session = Depends(get_db)):
    user_id = req.user_id or req.device_id
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id أو device_id مطلوب")

    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail="الكود غير موجود")

    bound = sub.current_user_id or sub.bound_user_id
    is_duplicate = bool(bound) and str(bound) != str(user_id)

    crud.log_event(
        db=db,
        event_type="CODE_USED",
        result=("duplicate" if is_duplicate else "success"),
        message=("استخدام من جهاز مختلف" if is_duplicate else "استخدام عادي"),
        account_id=sub.account_id,
        code=code,
        used_by_user_id=user_id,
        used_ip=req.ip,
    )
    return {
        "ok": True,
        "code": code.strip().upper(),
        "used_by_user_id": user_id,
        "bound_user_id": bound,
        "is_duplicate": is_duplicate,
    }


# ═══════════════════════════════════════════════════════════════════
#  جهات الاتصال — من التطبيق
# ═══════════════════════════════════════════════════════════════════

@router.post("/users/{device_id}/contacts", dependencies=[Depends(verify_mobile_key)])
def add_contact_from_app(
    device_id: str,
    c: schemas.ContactCreate,
    db: Session = Depends(get_db),
):
    obj = crud_contacts.add_contact(db, device_id, c)
    return crud_contacts._serialize(obj)


@router.post("/users/{device_id}/contacts/sync", dependencies=[Depends(verify_mobile_key)])
def bulk_sync_contacts(
    device_id: str,
    payload: schemas.ContactBulkCreate,
    db: Session = Depends(get_db),
):
    items = [c.model_dump() for c in payload.contacts]
    added = crud_contacts.bulk_add_contacts(db, device_id, items)
    return {"device_id": device_id, "added": added}
