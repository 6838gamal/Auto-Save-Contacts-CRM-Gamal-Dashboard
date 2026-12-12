"""
Mobile API — نقاط النهاية التي يتصل بها تطبيق Android.

- تعمل بجانب لوحة الإدارة في نفس السيرفر (Render).
- تستخدم جدول subscription_codes فقط (لا جدول منفصل).
- تتحقق من X-API-Key في كل طلب.
- أسماء الحقول مطابقة لنماذج Kotlin.

المسارات (لأن prefix="/api"):
    POST /api/subscription/connect
    POST /api/subscription/activate
    POST /api/subscription/verify
    POST /api/subscription/usage
    POST /api/subscription/review-request
    POST /api/subscription/restore
    POST /api/mobile/subscriptions/{code}/use
    POST /api/users/{device_id}/contacts
    POST /api/users/{device_id}/contacts/sync
"""
import os
import uuid as _uuid
import hashlib
from typing import Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import text

from ..database import get_db
from .. import crud, crud_contacts, schemas


router = APIRouter(prefix="/api", tags=["Mobile App"])


# ═══════════════════════════════════════════════════════════
#  التحقق من مفتاح API
# ═══════════════════════════════════════════════════════════

MOBILE_API_KEY = os.getenv("MOBILE_API_KEY", "").strip()


def verify_mobile_key(x_api_key: Optional[str] = Header(None)):
    """
    - إذا لم يُعرّف MOBILE_API_KEY → يسمح (للتطوير فقط).
    - إذا عُرّف → يجب أن يطابق X-API-Key.
    """
    if not MOBILE_API_KEY:
        return
    if not x_api_key or x_api_key != MOBILE_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


# ═══════════════════════════════════════════════════════════
#  Pydantic Models — مطابقة لحقول التطبيق (Kotlin)
# ═══════════════════════════════════════════════════════════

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
    # الحساب (إيميل/هاتف) — لربط الكود بالحساب
    account_id: Optional[str] = None
    account_type: Optional[str] = None  # email | phone
    recovery_secret: Optional[str] = None  # الرمز الصريح (يُخزَّن hash فقط)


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


class UsageRequest(BaseModel):
    code: str
    user_id: str
    device_id: str = ""
    public_ip: str
    used_contacts: int
    total_contacts: int
    plan_type: str = "SUBSCRIBED"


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
    recovery_secret: str
    current_user_id: str
    android_id: Optional[str] = None
    install_uuid: Optional[str] = None
    device_model: Optional[str] = None
    os_version: Optional[str] = None
    network_type: Optional[str] = None
    local_ip: Optional[str] = None
    public_ip: Optional[str] = None


# ═══════════════════════════════════════════════════════════
#  دوال مساعدة
# ═══════════════════════════════════════════════════════════

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_ms() -> int:
    return int(_now_utc().timestamp() * 1000)


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.strip().encode("utf-8")).hexdigest()


def _find_row_by_identity(db: Session, req: ConnectRequest) -> Optional[str]:
    """
    يبحث عن صف موجود بـ:
    1) install_uuid
    2) current_user_id / bound_user_id
    3) active_code
    """
    row = db.execute(text("""
        SELECT code FROM subscription_codes
        WHERE install_uuid = :uuid
           OR (current_user_id = :uid AND current_user_id IS NOT NULL AND current_user_id != '')
           OR (bound_user_id = :uid AND bound_user_id IS NOT NULL AND bound_user_id != '')
           OR (code = :active_code AND :active_code IS NOT NULL AND :active_code != '')
        ORDER BY
            CASE WHEN install_uuid = :uuid THEN 0
                 WHEN current_user_id = :uid THEN 1
                 WHEN bound_user_id = :uid THEN 2
                 ELSE 3 END
        LIMIT 1
    """), {
        "uuid": req.install_uuid,
        "uid": req.user_id,
        "active_code": (req.active_code or "").strip().upper(),
    }).fetchone()
    return row[0] if row else None


# ═══════════════════════════════════════════════════════════
#  Endpoints — الاشتراك
# ═══════════════════════════════════════════════════════════

@router.post("/subscription/connect", dependencies=[Depends(verify_mobile_key)])
def connect(req: ConnectRequest, db: Session = Depends(get_db)):
    """
    عند بدء التطبيق: يسجّل/يُحدّث الجهاز.
    - إذا وُجد صف → يحدّثه ويضع current_user_id إن لم يكن موجوداً.
    - إذا لا → يُنشئ صفاً جديداً بكود مؤقت DEV-XXXX.
    """
    code = _find_row_by_identity(db, req)

    if code:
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
                last_seen = NOW(),
                updated_at = NOW()
            WHERE code = :code
        """), {**req.model_dump(), "code": code})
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
                account_status, restore_count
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
                'active', 0
            )
        """), {**req.model_dump(), "code": code})

    db.commit()

    return {
        "valid": True,
        "is_subscribed": True,
        "is_active": True,
        "status": "connected",
        "message": "Device registered successfully",
        "code": code,
    }


@router.post("/subscription/activate", dependencies=[Depends(verify_mobile_key)])
def activate(req: ActivateRequest, db: Session = Depends(get_db)):
    """
    يفعّل كود اشتراك ويربطه بالحساب والجهاز.
    - أولوية الرفض للحساب (إن اختلف) على الجهاز.
    - عند النجاح: يسجّل CODE_ACTIVATED + يحسب expires/remaining.
    - إن أُرسل recovery_secret → يُخزَّن hash فقط.
    """
    code_clean = req.code.strip().upper()

    row = db.execute(text("""
        SELECT code, account_id, bound_user_id, plan_label,
               activated_at, expires_at, duration_minutes, is_lifetime
        FROM subscription_codes
        WHERE code = :code
    """), {"code": code_clean}).fetchone()

    if not row:
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود غير موجود",
        }

    (
        _code_found, account_id_db, bound_user,
        plan_label, _activated_at, expires_at,
        duration_minutes, is_lifetime,
    ) = row

    # التحقق من الحساب (الأساسي)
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
        }

    # التحقق من الجهاز (ثانوي — كشف مشاركة)
    if bound_user and bound_user != req.user_id and not account_id_db:
        crud.log_event(
            db=db, event_type="CODE_ACTIVATION_FAILED", result="failed",
            message="محاولة تفعيل كود مرتبط بجهاز آخر",
            account_id=req.account_id, code=code_clean,
            used_by_user_id=req.user_id, used_ip=req.public_ip,
        )
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود مستخدم من جهاز آخر",
        }

    now_ms = _now_ms()
    started_ms = _activated_at or now_ms
    expires_ms = expires_at
    if not expires_ms and duration_minutes:
        expires_ms = started_ms + (duration_minutes * 60 * 1000)

    recovery_hash = None
    if req.recovery_secret:
        recovery_hash = _hash_secret(req.recovery_secret)

    db.execute(text("""
        UPDATE subscription_codes SET
            account_id = COALESCE(NULLIF(account_id, ''), :account_id),
            account_type = COALESCE(NULLIF(account_type, ''), :account_type),
            recovery_secret_hash = COALESCE(NULLIF(recovery_secret_hash, ''), :recovery_hash),
            bound_user_id = :user_id,
            current_user_id = :user_id,
            bound_ip = :public_ip,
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
            account_status = 'active',
            remaining_minutes = CASE
                WHEN :expires_ms IS NOT NULL
                THEN GREATEST(0, (:expires_ms - :now_ms) / 60000)
                ELSE NULL
            END,
            last_seen = NOW(),
            updated_at = NOW()
        WHERE code = :code
    """), {
        **req.model_dump(),
        "code": code_clean,
        "now_ms": now_ms,
        "expires_ms": expires_ms,
        "account_id": (req.account_id.strip().lower() if req.account_id else None),
        "account_type": req.account_type,
        "recovery_hash": recovery_hash,
    })
    db.commit()

    crud.log_event(
        db=db, event_type="CODE_ACTIVATED", result="success",
        message="تفعيل كود اشتراك بنجاح",
        account_id=req.account_id, code=code_clean,
        used_by_user_id=req.user_id, used_ip=req.public_ip,
        device_model=req.device_model, network_type=req.network_type,
        duration_minutes=duration_minutes,
        expires_at=expires_ms,
        metadata={"plan_label": plan_label, "is_lifetime": is_lifetime},
    )

    return {
        "valid": True,
        "is_active": True,
        "is_subscribed": True,
        "status": "activated",
        "message": "تم تفعيل الاشتراك بنجاح",
        "code": code_clean,
        "plan_label": plan_label or "",
        "activated_at": now_ms,
        "expires_at": expires_ms,
    }


@router.post("/subscription/verify", dependencies=[Depends(verify_mobile_key)])
def verify(req: VerifyRequest, db: Session = Depends(get_db)):
    """
    يتحقق من صلاحية الكود:
    - account_status == 'active'
    - subscription_expires_at > now (أو expires_at)
    - current_user_id يطابق
    """
    code_clean = req.code.strip().upper()

    row = db.execute(text("""
        SELECT code, is_active, is_subscribed, activated_at, expires_at,
               subscription_expires_at, plan_label, current_user_id,
               bound_user_id, account_status, remaining_minutes
        FROM subscription_codes
        WHERE code = :code
    """), {"code": code_clean}).fetchone()

    if not row:
        return {
            "valid": False, "is_active": False, "is_subscribed": False,
            "message": "الكود غير موجود",
        }

    (
        _code, is_active, is_subscribed, activated_at, expires_at,
        sub_expires_at, _plan, current_user_id, bound_user,
        account_status, remaining_minutes,
    ) = row

    now_ms = _now_ms()
    effective_expires = sub_expires_at or expires_at
    is_expired = bool(effective_expires and int(effective_expires) < now_ms)
    is_suspended = (account_status or "active") != "active"
    is_user_mismatch = (
        current_user_id and current_user_id != req.user_id
    ) or (
        not current_user_id and bound_user and bound_user != req.user_id
    )

    final_active = (
        bool(is_active) and bool(is_subscribed)
        and not is_expired and not is_suspended and not is_user_mismatch
    )

    db.execute(text("""
        UPDATE subscription_codes SET
            last_seen = NOW(),
            saved_contacts_count = :cnt,
            public_ip = :ip,
            local_ip = :lip,
            device_model = :dm,
            updated_at = NOW()
        WHERE code = :code
    """), {
        "cnt": req.saved_contacts_count,
        "ip": req.public_ip,
        "lip": req.local_ip,
        "dm": req.device_model,
        "code": code_clean,
    })
    db.commit()

    crud.log_event(
        db=db, event_type="SUBSCRIPTION_CHECK",
        result=("success" if final_active else "failed"),
        message=("اشتراك فعّال" if final_active else
                 ("حساب موقوف" if is_suspended else
                  ("منتهي" if is_expired else "غير فعّال"))),
        account_id=None, code=code_clean,
        used_by_user_id=req.user_id, used_ip=req.public_ip,
        remaining_minutes=remaining_minutes,
        expires_at=effective_expires,
    )

    return {
        "valid": final_active,
        "is_active": final_active,
        "is_subscribed": bool(is_subscribed),
        "status": (
            "active" if final_active
            else "suspended" if is_suspended
            else "expired" if is_expired
            else "inactive"
        ),
        "message": (
            "صالح" if final_active
            else "الحساب موقوف — يرجى التواصل مع الدعم" if is_suspended
            else "منتهي أو غير مفعّل"
        ),
        "code": code_clean,
        "activated_at": activated_at,
        "expires_at": effective_expires,
        "remaining_minutes": remaining_minutes,
    }


@router.post("/subscription/usage", dependencies=[Depends(verify_mobile_key)])
def usage(req: UsageRequest, db: Session = Depends(get_db)):
    """يُسجّل استخدام الحصص على نفس صف الكود."""
    code_clean = req.code.strip().upper()

    db.execute(text("""
        UPDATE subscription_codes SET
            saved_contacts_count = :used,
            used_contacts = :used,
            last_seen = NOW(),
            updated_at = NOW()
        WHERE code = :code
    """), {"used": req.used_contacts, "code": code_clean})
    db.commit()

    return {
        "valid": True,
        "message": "تم تحديث الاستخدام",
        "used_contacts": req.used_contacts,
        "code": code_clean,
    }


@router.post("/subscription/review-request", dependencies=[Depends(verify_mobile_key)])
def review_request(req: ReviewRequest, db: Session = Depends(get_db)):
    """يستقبل طلب مراجعة/تفعيل يدوي."""
    code = f"REV-{_uuid.uuid4().hex[:12].upper()}"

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
            account_id, account_type, account_status, restore_count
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
            :account_id, :account_type, 'active', 0
        )
    """), {
        **req.model_dump(),
        "code": code,
        "notes": req.notes or "طلب مراجعة",
        "account_id": (req.account_id.strip().lower() if req.account_id else None),
    })
    db.commit()

    return {
        "valid": True,
        "message": "تم استلام طلبك، سيتم مراجعته قريباً",
        "code": code,
    }


# ═══════════════════════════════════════════════════════════
#  الاستعادة (Restore) — endpoint التطبيق
# ═══════════════════════════════════════════════════════════

@router.post("/subscription/restore", dependencies=[Depends(verify_mobile_key)])
def restore(req: RestoreRequestMobile, db: Session = Depends(get_db)):
    """
    استعادة الحساب برمز الاستعادة:
    - غير موجود → not_found
    - المعرف مطابق → already_active (لا حاجة للاستعادة)
    - مختلف → restored + الحساب موقوف + رسالة واتساب جاهزة
    """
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
    if result["status"] == "not_found":
        raise HTTPException(status_code=404, detail=result["message"])
    return result


# ═══════════════════════════════════════════════════════════
#  تسجيل استخدام كود (endpoint مستقل)
# ═══════════════════════════════════════════════════════════

@router.post(
    "/mobile/subscriptions/{code}/use",
    dependencies=[Depends(verify_mobile_key)],
)
def log_usage(code: str, req: UsageLogRequest, db: Session = Depends(get_db)):
    """
    endpoint مستقل لتسجيل استخدام كود من جهاز.
    يُرجع is_duplicate=True إذا كان الجهاز مختلفاً عن current_user_id/bound_user_id.
    """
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


# ═══════════════════════════════════════════════════════════
#  جهات الاتصال — من التطبيق
# ═══════════════════════════════════════════════════════════

@router.post("/users/{device_id}/contacts", dependencies=[Depends(verify_mobile_key)])
def add_contact_from_app(
    device_id: str,
    c: schemas.ContactCreate,
    db: Session = Depends(get_db),
):
    """إضافة جهة اتصال من التطبيق."""
    obj = crud_contacts.add_contact(db, device_id, c)
    return crud_contacts._serialize(obj)


@router.post("/users/{device_id}/contacts/sync", dependencies=[Depends(verify_mobile_key)])
def bulk_sync_contacts(
    device_id: str,
    payload: schemas.ContactBulkCreate,
    db: Session = Depends(get_db),
):
    """رفع دفعة جهات اتصال من التطبيق."""
    items = [c.model_dump() for c in payload.contacts]
    added = crud_contacts.bulk_add_contacts(db, device_id, items)
    return {"device_id": device_id, "added": added}
