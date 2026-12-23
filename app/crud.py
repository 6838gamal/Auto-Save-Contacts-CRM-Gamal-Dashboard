# ═══════════════════════════════════════════════════════════════════
#  crud.py — النسخة الكاملة النهائية
#  يشمل: حساب الحقول الزمنية (elapsed/remaining/usage_percent)
#         + log_admin_audit
#         + إصلاح create_subscription (استبعاد الحقول المشتقة)
# ═══════════════════════════════════════════════════════════════════

from sqlalchemy.orm import Session
from sqlalchemy import text, func
from datetime import datetime
from typing import Optional, List, Tuple
import hashlib
import hmac
import json
import re
import secrets

from . import models, schemas


# ═══════════════════════════════════════════════════════════════════
#  الاشتراكات — CRUD
# ═══════════════════════════════════════════════════════════════════

def get_subscriptions(db: Session, skip: int = 0, limit: int = 1000):
    return (
        db.query(models.Subscription)
        .order_by(models.Subscription.created_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


def _compute_time_fields(item: dict) -> dict:
    """يحسب الحقول الزمنية المشتقة (elapsed, remaining, usage_percent)."""
    now_ms = int(datetime.utcnow().timestamp() * 1000)
    started = item.get("subscription_started_at") or item.get("activated_at")
    expires = item.get("subscription_expires_at") or item.get("expires_at")
    duration = item.get("duration_minutes")

    # elapsed
    if started:
        elapsed_ms = now_ms - int(started)
        item["elapsed_minutes"] = max(0, elapsed_ms // 60000)
        item["elapsed_seconds"] = max(0, elapsed_ms // 1000)
    else:
        item["elapsed_minutes"] = None
        item["elapsed_seconds"] = None

    # remaining
    if expires:
        remaining_ms = int(expires) - now_ms
        item["remaining_seconds"] = max(0, remaining_ms // 1000)
        if item.get("remaining_minutes") is None:
            item["remaining_minutes"] = max(0, remaining_ms // 60000)
    else:
        item["remaining_seconds"] = None

    # usage percent
    if started and expires and duration:
        total_ms = int(expires) - int(started)
        if total_ms > 0:
            elapsed_ms = max(0, now_ms - int(started))
            item["usage_percent"] = min(100, int((elapsed_ms / total_ms) * 100))
        else:
            item["usage_percent"] = None
    else:
        item["usage_percent"] = None

    return item


def get_subscriptions_full(db: Session, skip: int = 0, limit: int = 1000):
    has_log = _table_exists(db, "code_usage_logs")

    if has_log:
        sql = text(f"""
            SELECT
                {_COLUMNS_PREFIXED},
                lul.last_used_user_id
            FROM subscription_codes sc
            LEFT JOIN (
                SELECT cul.code, cul.used_by_user_id AS last_used_user_id
                FROM code_usage_logs cul
                INNER JOIN (
                    SELECT code, MAX(id) AS max_id
                    FROM code_usage_logs
                    WHERE code IS NOT NULL
                    GROUP BY code
                ) m ON cul.code = m.code AND cul.id = m.max_id
            ) lul ON sc.code = lul.code
            ORDER BY sc.created_at DESC
            OFFSET :skip LIMIT :limit
        """)
        rows = db.execute(sql, {"skip": skip, "limit": limit}).fetchall()
        result = [_serialize_full_row(r) for r in rows]
    else:
        sql = text(f"""
            SELECT {_DEVICE_COLUMNS_SQL}
            FROM subscription_codes
            ORDER BY created_at DESC
            OFFSET :skip LIMIT :limit
        """)
        rows = db.execute(sql, {"skip": skip, "limit": limit}).fetchall()
        result = [_serialize_full_row(r) for r in rows]
        for item in result:
            item.setdefault("last_used_user_id", None)

    # ═══ حساب الحقول الزمنية ═══
    for item in result:
        _compute_time_fields(item)

    return result


def get_subscription(db: Session, code: str):
    return (
        db.query(models.Subscription)
        .filter(models.Subscription.code == code.strip().upper())
        .first()
    )


def get_subscription_by_account(db: Session, account_id: str):
    return (
        db.query(models.Subscription)
        .filter(models.Subscription.account_id == account_id.strip().lower())
        .order_by(models.Subscription.updated_at.desc())
        .first()
    )


def get_subscription_by_recovery_hash(db: Session, recovery_secret_hash: str):
    return (
        db.query(models.Subscription)
        .filter(models.Subscription.recovery_secret_hash == recovery_secret_hash)
        .first()
    )


def get_subscription_by_current_user(db: Session, current_user_id: str):
    return (
        db.query(models.Subscription)
        .filter(models.Subscription.current_user_id == current_user_id)
        .order_by(models.Subscription.updated_at.desc())
        .first()
    )


def get_subscription_by_user(db: Session, user_id: str):
    return (
        db.query(models.Subscription)
        .filter(
            (models.Subscription.bound_user_id == user_id)
            | (models.Subscription.current_user_id == user_id),
            models.Subscription.is_subscribed == True,
            models.Subscription.is_active == True,
        )
        .order_by(models.Subscription.updated_at.desc())
        .first()
    )


def is_subscription_active(db: Session, current_user_id: str) -> bool:
    sub = get_subscription_by_current_user(db, current_user_id)
    if not sub:
        sub = get_subscription_by_user(db, current_user_id)
    if not sub:
        return False
    if sub.account_status and sub.account_status != "active":
        return False
    if not sub.is_subscribed or not sub.is_active:
        return False
    now_ms = int(datetime.utcnow().timestamp() * 1000)
    expires = sub.subscription_expires_at or sub.expires_at
    if sub.is_lifetime:
        return True
    if expires is None:
        return False
    return int(expires) > now_ms


def create_subscription(db: Session, sub: schemas.SubscriptionCreate):
    """
    إنشاء اشتراك جديد.
    يستبعد تلقائياً أي حقل مشتق/غير موجود في جدول subscription_codes
    (مثل last_used_user_id, elapsed_minutes, remaining_seconds, usage_percent).
    """
    # ═══ قائمة أعمدة الجدول الفعلية ═══
    valid_columns = {c.name for c in models.Subscription.__table__.columns}

    data = sub.model_dump()
    data = {k: v for k, v in data.items() if k in valid_columns}

    if data.get("code"):
        data["code"] = data["code"].strip().upper()
    if data.get("account_id"):
        data["account_id"] = data["account_id"].strip().lower()
    if not data.get("plan_label"):
        data["plan_label"] = "اشتراك سنوي"
    if not data.get("duration_minutes"):
        data["duration_minutes"] = 525600

    db_sub = models.Subscription(**data)
    db.add(db_sub)
    db.commit()
    db.refresh(db_sub)
    return db_sub


def update_subscription(db: Session, code: str, sub: schemas.SubscriptionUpdate):
    db_sub = get_subscription(db, code)
    if not db_sub:
        return None

    valid_columns = {c.name for c in models.Subscription.__table__.columns}

    data = sub.model_dump(exclude_unset=True)
    data.pop("code", None)
    # استبعاد أي حقل مشتق/غير موجود في الجدول
    data = {k: v for k, v in data.items() if k in valid_columns}

    if "account_id" in data and data["account_id"]:
        data["account_id"] = data["account_id"].strip().lower()

    for key, value in data.items():
        setattr(db_sub, key, value)
    db_sub.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(db_sub)
    return db_sub


def delete_subscription(db: Session, code: str):
    db_sub = get_subscription(db, code)
    if db_sub:
        try:
            db.execute(
                text("DELETE FROM code_usage_logs WHERE code = :code"),
                {"code": code.strip().upper()},
            )
        except Exception:
            db.rollback()
            db_sub = get_subscription(db, code)
            if not db_sub:
                return None
        db.delete(db_sub)
        db.commit()
    return db_sub


def rename_subscription_code(db: Session, old_code: str, new_code: str):
    old_code = old_code.strip().upper()
    new_code = new_code.strip().upper()

    exists = (
        db.query(models.Subscription)
        .filter(models.Subscription.code == new_code)
        .first()
    )
    if exists:
        return None

    db_sub = get_subscription(db, old_code)
    if not db_sub:
        return None

    if _table_exists(db, "code_usage_logs"):
        try:
            db.execute(
                text("UPDATE code_usage_logs SET code = :new WHERE code = :old"),
                {"new": new_code, "old": old_code},
            )
        except Exception:
            db.rollback()
            db_sub = get_subscription(db, old_code)
            if not db_sub:
                return None

    db_sub.code = new_code
    db_sub.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(db_sub)
    return db_sub


# ═══════════════════════════════════════════════════════════════════
#  سجل الأحداث
# ═══════════════════════════════════════════════════════════════════

def log_event(
    db: Session,
    event_type: str,
    result: str,
    message: str,
    account_id: str = None,
    code: str = None,
    used_by_user_id: str = None,
    used_ip: str = None,
    device_model: str = None,
    network_type: str = None,
    duration_minutes: int = None,
    remaining_minutes: int = None,
    expires_at: int = None,
    metadata: dict = None,
):
    if not _table_exists(db, "code_usage_logs"):
        return None
    try:
        log = models.CodeUsageLog(
            code=(code.strip().upper() if code else None),
            account_id=(account_id.strip().lower() if account_id else None),
            event_type=event_type,
            result=result,
            message=message,
            used_by_user_id=used_by_user_id,
            used_ip=used_ip,
            device_model=device_model,
            network_type=network_type,
            duration_minutes=duration_minutes,
            remaining_minutes=remaining_minutes,
            expires_at=expires_at,
            metadata_json=json.dumps(metadata, ensure_ascii=False) if metadata else None,
            used_at=datetime.utcnow(),
        )
        db.add(log)
        db.commit()
        db.refresh(log)
        return log
    except Exception:
        db.rollback()
        return None


def log_code_usage(
    db: Session,
    code: str,
    used_by_user_id: str,
    used_ip: str = None,
):
    code = code.strip().upper()
    sub = get_subscription(db, code)
    if not sub:
        return None

    is_duplicate = (
        bool(sub.bound_user_id)
        and str(sub.bound_user_id) != str(used_by_user_id)
    )
    log_event(
        db=db,
        event_type="CODE_ACTIVATED",
        result="success",
        message="تفعيل كود (توافق قديم)",
        account_id=sub.account_id,
        code=code,
        used_by_user_id=used_by_user_id,
        used_ip=used_ip,
    )
    return {
        "code": code,
        "used_by_user_id": used_by_user_id,
        "bound_user_id": sub.bound_user_id,
        "is_duplicate": is_duplicate,
    }


def get_last_used_user_id(db: Session, code: str):
    if not _table_exists(db, "code_usage_logs"):
        return None
    try:
        row = db.execute(
            text("""
                SELECT used_by_user_id
                FROM code_usage_logs
                WHERE code = :code
                ORDER BY id DESC
                LIMIT 1
            """),
            {"code": code.strip().upper()},
        ).fetchone()
        return row[0] if row else None
    except Exception:
        return None


def get_usage_logs(db: Session, code: str = None, account_id: str = None, limit: int = 50):
    if not _table_exists(db, "code_usage_logs"):
        return []
    try:
        if account_id:
            rows = db.execute(
                text("""
                    SELECT id, code, account_id, event_type, result, used_by_user_id,
                           used_ip, device_model, network_type, duration_minutes,
                           remaining_minutes, expires_at, message, metadata_json, used_at
                    FROM code_usage_logs
                    WHERE account_id = :account_id
                    ORDER BY id DESC
                    LIMIT :limit
                """),
                {"account_id": account_id.strip().lower(), "limit": limit},
            ).fetchall()
        else:
            rows = db.execute(
                text("""
                    SELECT id, code, account_id, event_type, result, used_by_user_id,
                           used_ip, device_model, network_type, duration_minutes,
                           remaining_minutes, expires_at, message, metadata_json, used_at
                    FROM code_usage_logs
                    WHERE code = :code
                    ORDER BY id DESC
                    LIMIT :limit
                """),
                {"code": (code or "").strip().upper(), "limit": limit},
            ).fetchall()
        return [_serialize_full_row(r) for r in rows]
    except Exception:
        return []


# ═══════════════════════════════════════════════════════════════════
#  الاستعادة
# ═══════════════════════════════════════════════════════════════════

def restore_by_secret(
    db: Session,
    recovery_secret: str,
    current_user_id: str,
    android_id: str = None,
    install_uuid: str = None,
    device_model: str = None,
    os_version: str = None,
    network_type: str = None,
    local_ip: str = None,
    public_ip: str = None,
):
    secret_hash = _hash_secret(recovery_secret)
    sub = get_subscription_by_recovery_hash(db, secret_hash)

    if not sub:
        log_event(
            db=db, event_type="RESTORE_FAILED", result="failed",
            message="رمز استعادة غير صحيح", used_by_user_id=current_user_id,
        )
        return {"status": "not_found", "message": "رمز الاستعادة غير صحيح"}

    if sub.current_user_id and sub.current_user_id == current_user_id:
        log_event(
            db=db, event_type="RESTORE_ALREADY_ACTIVE", result="info",
            message="المعرف مطابق — لا حاجة للاستعادة",
            account_id=sub.account_id, code=sub.code,
            used_by_user_id=current_user_id,
        )
        return {
            "status": "already_active",
            "message": "حسابك سليم ونشط على هذا الجهاز — لا حاجة للاستعادة",
            "account_id": sub.account_id,
            "account_status": sub.account_status,
        }

    return _commit_restore(
        db, sub, current_user_id, android_id, install_uuid,
        device_model, os_version, network_type, local_ip, public_ip,
    )


def restore_by_code(
    db: Session,
    raw_code: str,
    current_user_id: str,
    android_id: str = None,
    install_uuid: str = None,
    device_model: str = None,
    os_version: str = None,
    network_type: str = None,
    local_ip: str = None,
    public_ip: str = None,
):
    rc = validate_recovery_code(db, raw_code)
    if not rc:
        log_event(
            db=db, event_type="RESTORE_FAILED", result="failed",
            message="رمز استعادة (جديد) غير صحيح أو منتهٍ",
            used_by_user_id=current_user_id,
        )
        return {"status": "not_found", "message": "رمز الاستعادة غير صحيح أو منتهي"}

    sub = get_subscription(db, rc.code)
    if not sub:
        return {"status": "not_found", "message": "الحساب غير موجود"}

    if sub.current_user_id and sub.current_user_id == current_user_id:
        log_event(
            db=db, event_type="RESTORE_ALREADY_ACTIVE", result="info",
            message="المعرف مطابق — لا حاجة للاستعادة",
            account_id=sub.account_id, code=sub.code,
            used_by_user_id=current_user_id,
        )
        return {
            "status": "already_active",
            "message": "حسابك سليم ونشط على هذا الجهاز — لا حاجة للاستعادة",
            "account_id": sub.account_id,
            "account_status": sub.account_status,
        }

    mark_recovery_code_used(db, rc.id)
    return _commit_restore(
        db, sub, current_user_id, android_id, install_uuid,
        device_model, os_version, network_type, local_ip, public_ip,
    )


def _commit_restore(
    db: Session,
    sub: models.Subscription,
    current_user_id: str,
    android_id: str = None,
    install_uuid: str = None,
    device_model: str = None,
    os_version: str = None,
    network_type: str = None,
    local_ip: str = None,
    public_ip: str = None,
):
    now_ms = int(datetime.utcnow().timestamp() * 1000)
    old_user_id = sub.current_user_id or sub.bound_user_id

    sub.current_user_id = current_user_id
    if not sub.bound_user_id:
        sub.bound_user_id = current_user_id
    sub.account_status = "suspended"
    sub.suspended_at = now_ms
    sub.restore_requested_at = now_ms
    sub.last_restored_at = now_ms
    sub.restore_count = (sub.restore_count or 0) + 1
    sub.android_id = android_id or sub.android_id
    sub.install_uuid = install_uuid or sub.install_uuid
    sub.device_model = device_model or sub.device_model
    sub.os_version = os_version or sub.os_version
    sub.network_type = network_type or sub.network_type
    sub.local_ip = local_ip or sub.local_ip
    sub.public_ip = public_ip or sub.public_ip
    sub.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(sub)

    log_event(
        db=db, event_type="RESTORE_SUCCESS", result="success",
        message="استعادة من جهاز جديد — الحساب موقوف بانتظار التأكيد",
        account_id=sub.account_id, code=sub.code,
        used_by_user_id=current_user_id, used_ip=public_ip,
        device_model=device_model, network_type=network_type,
        remaining_minutes=sub.remaining_minutes,
        expires_at=sub.subscription_expires_at or sub.expires_at,
        metadata={"oldUserId": old_user_id, "newUserId": current_user_id,
                  "restoreCount": sub.restore_count},
    )
    log_event(
        db=db, event_type="ACCOUNT_SUSPENDED", result="blocked",
        message="الحساب موقوف بانتظار موافقة الدعم",
        account_id=sub.account_id, code=sub.code,
        used_by_user_id=current_user_id,
    )

    return {
        "status": "restored",
        "message": "تم إيقاف الحساب وتحديث المعرف. جارٍ تحويلك إلى واتساب.",
        "account_id": sub.account_id,
        "account_status": sub.account_status,
        "restore_count": sub.restore_count,
        "whatsapp_message": _build_whatsapp_message(
            sub, old_user_id, current_user_id, device_model
        ),
    }


def reactivate_account(db: Session, account_id: str):
    sub = get_subscription_by_account(db, account_id)
    if not sub:
        return None
    sub.account_status = "active"
    sub.suspended_at = None
    sub.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(sub)
    log_event(
        db=db, event_type="ACCOUNT_REACTIVATED", result="success",
        message="أُعيد تفعيل الحساب بعد المراجعة",
        account_id=sub.account_id, code=sub.code,
        used_by_user_id=sub.current_user_id,
    )
    return sub


# ═══════════════════════════════════════════════════════════════════
#  التصدير
# ═══════════════════════════════════════════════════════════════════

def export_subscriptions_rows(db: Session, codes: list = None):
    if codes:
        code_list = [c.strip().upper() for c in codes if c.strip()]
        subs = [get_subscription(db, c) for c in code_list]
        subs = [s for s in subs if s]
        now_ms = int(datetime.utcnow().timestamp() * 1000)
        result = []
        for s in subs:
            started = s.subscription_started_at or s.activated_at
            expires = s.subscription_expires_at or s.expires_at
            elapsed_mins = None
            remaining_mins = s.remaining_minutes
            remaining_secs = None
            usage_pct = None
            if started:
                elapsed_mins = max(0, (now_ms - int(started)) // 60000)
            if expires:
                remaining_secs = max(0, (int(expires) - now_ms) // 1000)
                if remaining_mins is None:
                    remaining_mins = max(0, (int(expires) - now_ms) // 60000)
            if started and expires:
                total = int(expires) - int(started)
                if total > 0:
                    usage_pct = min(100, int(((now_ms - int(started)) / total) * 100))

            result.append({
                "code": s.code,
                "plan_label": s.plan_label,
                "account_id": s.account_id,
                "account_type": s.account_type,
                "user_fullname": s.user_fullname,
                "current_user_id": s.current_user_id,
                "bound_user_id": s.bound_user_id,
                "account_status": s.account_status,
                "restore_count": s.restore_count,
                "last_restored_at": s.last_restored_at,
                "subscription_started_at": s.subscription_started_at,
                "subscription_expires_at": s.subscription_expires_at,
                "remaining_minutes": remaining_mins,
                "elapsed_minutes": elapsed_mins,
                "remaining_seconds": remaining_secs,
                "usage_percent": usage_pct,
                "device_model": s.device_model,
                "os_version": s.os_version,
                "public_ip": s.public_ip,
                "local_ip": s.local_ip,
                "network_type": s.network_type,
                "location_info": s.location_info,
                "used_contacts": s.used_contacts,
                "max_contacts": s.max_contacts,
                "first_seen": s.first_seen.isoformat() if s.first_seen else None,
                "last_seen": s.last_seen.isoformat() if s.last_seen else None,
                "install_uuid": s.install_uuid,
                "app_version": s.app_version,
                "expires_at": s.expires_at,
                "is_active": s.is_active,
                "bound_email": s.bound_email,
                "bound_phone": s.bound_phone,
            })
        return result
    return get_subscriptions_full(db, skip=0, limit=100000)


# ═══════════════════════════════════════════════════════════════════
#  الأجهزة / المستخدمون
# ═══════════════════════════════════════════════════════════════════

_DEVICE_COLUMNS_SQL = """
    code,
    plan_label,
    is_subscribed,
    is_active,
    is_trial,
    is_lifetime,
    duration_minutes,
    max_contacts,
    used_contacts,
    account_id,
    account_type,
    user_fullname,
    bound_user_id,
    current_user_id,
    bound_ip,
    account_status,
    suspended_at,
    restore_requested_at,
    last_restored_at,
    restore_count,
    subscription_started_at,
    subscription_expires_at,
    remaining_minutes,
    activated_at,
    expires_at,
    notes,
    created_at,
    updated_at,
    device_id,
    android_id,
    install_uuid,
    public_ip,
    local_ip,
    location_info,
    device_model,
    os_version,
    network_type,
    saved_contacts_count,
    free_contacts_used,
    free_contacts_limit,
    free_tier_exhausted,
    app_version,
    bound_email,
    bound_email_verified_at,
    bound_phone,
    bound_phone_verified_at,
    binding_method,
    binding_updated_at,
    binding_updated_by,
    identity_version,
    last_seen_epoch_ms,
    recovery_secret_hash,
    first_seen,
    last_seen
"""

_COLUMNS_PREFIXED = ", ".join(
    f"sc.{col.strip()}"
    for col in _DEVICE_COLUMNS_SQL.split(",")
    if col.strip()
)


def get_devices(db: Session, skip: int = 0, limit: int = 500):
    sql = text(f"""
        SELECT {_DEVICE_COLUMNS_SQL}
        FROM subscription_codes
        ORDER BY COALESCE(last_seen, created_at) DESC
        OFFSET :skip LIMIT :limit
    """)
    rows = db.execute(sql, {"skip": skip, "limit": limit}).fetchall()
    result = [_serialize_full_row(r) for r in rows]
    for item in result:
        _compute_time_fields(item)
    return result


def get_device(db: Session, device_id: str):
    sql = text(f"""
        SELECT {_DEVICE_COLUMNS_SQL}
        FROM subscription_codes
        WHERE current_user_id = :device_id
           OR bound_user_id = :device_id
           OR install_uuid = :device_id
           OR account_id = :device_id
           OR code = :device_id
           OR bound_email = :device_id
           OR bound_phone = :device_id
        ORDER BY updated_at DESC
        LIMIT 1
    """)
    row = db.execute(sql, {"device_id": device_id}).fetchone()
    if not row:
        return None
    result = _serialize_full_row(row)
    _compute_time_fields(result)
    return result


def search_devices(db: Session, query: str, limit: int = 50):
    q = f"%{query.strip()}%"
    sql = text(f"""
        SELECT {_DEVICE_COLUMNS_SQL}
        FROM subscription_codes
        WHERE
            code ILIKE :q
            OR account_id ILIKE :q
            OR user_fullname ILIKE :q
            OR bound_user_id ILIKE :q
            OR current_user_id ILIKE :q
            OR bound_ip ILIKE :q
            OR device_model ILIKE :q
            OR public_ip ILIKE :q
            OR local_ip ILIKE :q
            OR install_uuid ILIKE :q
            OR android_id ILIKE :q
            OR os_version ILIKE :q
            OR bound_email ILIKE :q
            OR bound_phone ILIKE :q
        ORDER BY COALESCE(last_seen, updated_at) DESC
        LIMIT :limit
    """)
    rows = db.execute(sql, {"q": q, "limit": limit}).fetchall()
    result = [_serialize_full_row(r) for r in rows]
    for item in result:
        _compute_time_fields(item)
    return result


def get_ips_for_device(db: Session, device_id: str, limit: int = 20):
    rows = (
        db.query(
            models.Subscription.bound_ip,
            models.Subscription.public_ip,
            func.max(models.Subscription.updated_at).label("last_seen"),
        )
        .filter(
            (models.Subscription.current_user_id == device_id)
            | (models.Subscription.bound_user_id == device_id),
        )
        .group_by(
            models.Subscription.bound_ip,
            models.Subscription.public_ip,
        )
        .order_by(func.max(models.Subscription.updated_at).desc())
        .limit(limit)
        .all()
    )
    ips = []
    for r in rows:
        if r.bound_ip:
            ips.append(r.bound_ip)
        if r.public_ip and r.public_ip not in ips:
            ips.append(r.public_ip)
    return ips


# ═══════════════════════════════════════════════════════════════════
#  الإدارة — التدقيق
# ═══════════════════════════════════════════════════════════════════

def write_admin_audit(
    db: Session,
    admin_id: str,
    action: str,
    target_code: str = None,
    target_account_id: str = None,
    field_name: str = None,
    old_value: str = None,
    new_value: str = None,
    reason: str = None,
    ip_address: str = None,
    metadata: dict = None,
):
    if not _table_exists(db, "admin_audit_log"):
        return None
    try:
        row = models.AdminAuditLog(
            admin_id=admin_id,
            action=action,
            target_code=(target_code.strip().upper() if target_code else None),
            target_account_id=(target_account_id.strip().lower() if target_account_id else None),
            field_name=field_name,
            old_value=str(old_value) if old_value is not None else None,
            new_value=str(new_value) if new_value is not None else None,
            reason=reason,
            ip_address=ip_address,
            metadata_json=json.dumps(metadata, ensure_ascii=False) if metadata else None,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    except Exception:
        db.rollback()
        return None


def log_admin_audit(
    db: Session,
    admin_id: str,
    action: str,
    target_code: str = None,
    target_account_id: str = None,
    field_name: str = None,
    old_value: str = None,
    new_value: str = None,
    reason: str = None,
    ip_address: str = None,
    metadata_json: str = None,
):
    """
    واجهة مبسّطة لكتابة سجل تدقيق (تُستدعى من مسارات الاستيراد/التصدير).
    تقبل metadata_json كنص JSON جاهز (بخلاف write_admin_audit الذي يقبل dict).
    """
    if not _table_exists(db, "admin_audit_log"):
        return None
    try:
        row = models.AdminAuditLog(
            admin_id=admin_id,
            action=action,
            target_code=(target_code.strip().upper() if target_code else None),
            target_account_id=(target_account_id.strip().lower() if target_account_id else None),
            field_name=field_name,
            old_value=str(old_value) if old_value is not None else None,
            new_value=str(new_value) if new_value is not None else None,
            reason=reason,
            ip_address=ip_address,
            metadata_json=metadata_json,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    except Exception:
        db.rollback()
        return None


def list_audit_log(
    db: Session,
    code: Optional[str] = None,
    account_id: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 200,
):
    if not _table_exists(db, "admin_audit_log"):
        return []
    q = db.query(models.AdminAuditLog)
    if code:
        q = q.filter(models.AdminAuditLog.target_code == code.strip().upper())
    if account_id:
        q = q.filter(models.AdminAuditLog.target_account_id == account_id.strip().lower())
    if action:
        q = q.filter(models.AdminAuditLog.action == action)
    return q.order_by(models.AdminAuditLog.created_at.desc()).limit(limit).all()


# ═══════════════════════════════════════════════════════════════════
#  الإدارة — PATCH انتقائي
# ═══════════════════════════════════════════════════════════════════

_IMMUTABLE_FIELDS = {
    "code",
    "account_id",
    "recovery_secret_hash",
    "bound_user_id",
    "first_seen",
    "created_at",
}


def admin_patch_profile(
    db: Session,
    code: str,
    payload: schemas.AdminProfilePatch,
    admin_id: str,
    ip_address: Optional[str] = None,
):
    sub = get_subscription(db, code)
    if not sub:
        return None

    if payload.identity_version is not None:
        if sub.identity_version and payload.identity_version != sub.identity_version:
            raise ValueError("STALE_VERSION")

    updates = payload.model_dump(exclude_unset=True, exclude={"reason", "identity_version"})

    if "subscription_expires_at" in updates and updates["subscription_expires_at"]:
        started = updates.get("subscription_started_at") or sub.subscription_started_at
        if started and updates["subscription_expires_at"] < started:
            raise ValueError("EXPIRY_BEFORE_START")

    for field, new_value in updates.items():
        if field in _IMMUTABLE_FIELDS:
            raise ValueError(f"IMMUTABLE_FIELD:{field}")
        old_value = getattr(sub, field, None)
        if old_value != new_value:
            write_admin_audit(
                db=db,
                admin_id=admin_id,
                action="patch_profile",
                target_code=sub.code,
                target_account_id=sub.account_id,
                field_name=field,
                old_value=old_value,
                new_value=new_value,
                reason=payload.reason,
                ip_address=ip_address,
            )
            setattr(sub, field, new_value)

    if "subscription_expires_at" in updates and sub.subscription_expires_at:
        sub.remaining_minutes = max(
            0, (sub.subscription_expires_at - _now_ms()) // 60_000
        )

    sub.identity_version = (sub.identity_version or 1) + 1
    sub.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(sub)
    return sub


# ═══════════════════════════════════════════════════════════════════
#  الإدارة — ربط الإيميل/الرقم
# ═══════════════════════════════════════════════════════════════════

def bind_email(
    db: Session,
    code: str,
    req: schemas.BindEmailRequest,
    admin_id: str,
    ip_address: Optional[str] = None,
):
    sub = get_subscription(db, code)
    if not sub:
        return None

    email = str(req.email).strip().lower()
    _assert_unique_binding(db, sub.code, "bound_email", email)

    if req.method == "admin":
        old = sub.bound_email
        sub.bound_email = email
        sub.bound_email_verified_at = _now_ms()
        sub.binding_method = "admin"
        sub.binding_updated_at = _now_ms()
        sub.binding_updated_by = admin_id
        if sub.account_type in (None, "", "pending"):
            sub.account_type = "email"
        write_admin_audit(
            db=db, admin_id=admin_id, action="bind_email",
            target_code=sub.code, target_account_id=sub.account_id,
            field_name="bound_email", old_value=old, new_value=email,
            reason=req.reason, ip_address=ip_address,
        )
        sub.identity_version = (sub.identity_version or 1) + 1
        sub.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(sub)
        return sub

    otp_raw, otp_hash = _generate_otp()
    now = _now_ms()
    row = models.BindingOtp(
        code=sub.code,
        channel="email",
        target=email,
        otp_hash=otp_hash,
        issued_at=now,
        expires_at=now + 5 * 60_000,
        max_attempts=5,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"otp_id": row.id, "raw_otp": otp_raw, "target": email}


def bind_phone(
    db: Session,
    code: str,
    req: schemas.BindPhoneRequest,
    admin_id: str,
    ip_address: Optional[str] = None,
):
    sub = get_subscription(db, code)
    if not sub:
        return None

    phone = req.phone.strip()
    _assert_unique_binding(db, sub.code, "bound_phone", phone)

    if req.method == "admin":
        old = sub.bound_phone
        sub.bound_phone = phone
        sub.bound_phone_verified_at = _now_ms()
        sub.binding_method = "admin"
        sub.binding_updated_at = _now_ms()
        sub.binding_updated_by = admin_id
        if sub.account_type in (None, "", "pending"):
            sub.account_type = "phone"
        write_admin_audit(
            db=db, admin_id=admin_id, action="bind_phone",
            target_code=sub.code, target_account_id=sub.account_id,
            field_name="bound_phone", old_value=old, new_value=phone,
            reason=req.reason, ip_address=ip_address,
        )
        sub.identity_version = (sub.identity_version or 1) + 1
        sub.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(sub)
        return sub

    otp_raw, otp_hash = _generate_otp()
    now = _now_ms()
    row = models.BindingOtp(
        code=sub.code, channel="sms", target=phone, otp_hash=otp_hash,
        issued_at=now, expires_at=now + 5 * 60_000, max_attempts=5,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"otp_id": row.id, "raw_otp": otp_raw, "target": phone}


def unbind_contact(
    db: Session,
    code: str,
    field: str,
    admin_id: str,
    reason: Optional[str] = None,
    ip_address: Optional[str] = None,
):
    sub = get_subscription(db, code)
    if not sub:
        return None
    if field == "email":
        old = sub.bound_email
        sub.bound_email = None
        sub.bound_email_verified_at = None
        target_field = "bound_email"
    elif field == "phone":
        old = sub.bound_phone
        sub.bound_phone = None
        sub.bound_phone_verified_at = None
        target_field = "bound_phone"
    else:
        raise ValueError("INVALID_FIELD")

    sub.binding_updated_at = _now_ms()
    sub.binding_updated_by = admin_id
    write_admin_audit(
        db=db, admin_id=admin_id, action=f"unbind_{field}",
        target_code=sub.code, target_account_id=sub.account_id,
        field_name=target_field, old_value=old, new_value=None,
        reason=reason, ip_address=ip_address,
    )
    sub.identity_version = (sub.identity_version or 1) + 1
    sub.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(sub)
    return sub


# ═══════════════════════════════════════════════════════════════════
#  الإدارة — OTP
# ═══════════════════════════════════════════════════════════════════

def issue_otp(
    db: Session,
    code: str,
    req: schemas.OtpIssueRequest,
    admin_id: str,
):
    sub = get_subscription(db, code)
    if not sub:
        return None
    otp_raw, otp_hash = _generate_otp()
    now = _now_ms()
    row = models.BindingOtp(
        code=sub.code, channel=req.channel, target=req.target,
        otp_hash=otp_hash, issued_at=now,
        expires_at=now + req.ttl_seconds * 1000,
        max_attempts=5,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    target_masked = (
        _mask_email(req.target) if req.channel == "email" else _mask_phone(req.target)
    )
    return {
        "otp_id": row.id,
        "channel": req.channel,
        "target_masked": target_masked,
        "expires_at": row.expires_at,
        "raw_otp": otp_raw,
    }


def verify_otp(
    db: Session,
    code: str,
    req: schemas.OtpVerifyRequest,
    admin_id: str,
    ip_address: Optional[str] = None,
):
    sub = get_subscription(db, code)
    if not sub:
        return {"verified": False, "message": "subscription not found", "binding_committed": False}

    otp = db.query(models.BindingOtp).filter(models.BindingOtp.id == req.otp_id).first()
    if not otp or otp.code != sub.code:
        return {"verified": False, "message": "otp not found", "binding_committed": False}

    now = _now_ms()
    if otp.verified_at:
        return {"verified": True, "message": "already verified", "binding_committed": False}
    if now > otp.expires_at:
        return {"verified": False, "message": "otp expired", "binding_committed": False}
    if otp.attempt_count >= otp.max_attempts:
        return {"verified": False, "message": "max attempts reached", "binding_committed": False}

    otp.attempt_count += 1
    db.commit()

    expected = hashlib.sha256(req.otp_code.strip().encode("utf-8")).hexdigest()
    if not hmac.compare_digest(expected, otp.otp_hash):
        return {"verified": False, "message": "invalid otp", "binding_committed": False}

    otp.verified_at = now

    if otp.channel == "email":
        _assert_unique_binding(db, sub.code, "bound_email", otp.target)
        sub.bound_email = otp.target
        sub.bound_email_verified_at = now
        if sub.account_type in (None, "", "pending"):
            sub.account_type = "email"
    else:
        _assert_unique_binding(db, sub.code, "bound_phone", otp.target)
        sub.bound_phone = otp.target
        sub.bound_phone_verified_at = now
        if sub.account_type in (None, "", "pending"):
            sub.account_type = "phone"

    sub.binding_method = "otp"
    sub.binding_updated_at = now
    sub.binding_updated_by = admin_id
    sub.identity_version = (sub.identity_version or 1) + 1
    sub.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(sub)

    write_admin_audit(
        db=db, admin_id=admin_id, action=f"verify_otp_{otp.channel}",
        target_code=sub.code, target_account_id=sub.account_id,
        field_name=("bound_email" if otp.channel == "email" else "bound_phone"),
        old_value=None, new_value=otp.target,
        ip_address=ip_address,
        metadata={"otp_id": otp.id},
    )
    return {"verified": True, "message": "verified & bound", "binding_committed": True}


# ═══════════════════════════════════════════════════════════════════
#  الإدارة — رموز الاستعادة
# ═══════════════════════════════════════════════════════════════════

def issue_recovery_code(
    db: Session,
    code: str,
    req: schemas.IssueRecoveryCodeRequest,
    admin_id: str,
    ip_address: Optional[str] = None,
):
    sub = get_subscription(db, code)
    if not sub:
        return None

    raw, code_hash, prefix = _generate_recovery_code()
    now = _now_ms()
    expires_at = None
    if req.ttl_days > 0:
        expires_at = now + req.ttl_days * 24 * 3600 * 1000

    row = models.RecoveryCode(
        code=sub.code,
        account_id=sub.account_id,
        code_hash=code_hash,
        code_prefix=prefix,
        method=req.method,
        issued_at=now,
        issued_by=admin_id,
        expires_at=expires_at,
        max_attempts=5,
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    write_admin_audit(
        db=db, admin_id=admin_id, action="issue_recovery",
        target_code=sub.code, target_account_id=sub.account_id,
        field_name="recovery_code", old_value=None, new_value=prefix,
        reason=req.reason, ip_address=ip_address,
        metadata={"recovery_id": row.id, "method": req.method, "ttl_days": req.ttl_days},
    )
    return {
        "recovery_id": row.id,
        "raw_code": raw,
        "code_prefix": prefix,
        "issued_at": now,
        "expires_at": expires_at,
        "method": req.method,
    }


def revoke_recovery_code(
    db: Session,
    code: str,
    recovery_id: int,
    admin_id: str,
    reason: Optional[str] = None,
    ip_address: Optional[str] = None,
):
    sub = get_subscription(db, code)
    if not sub:
        return None
    row = db.query(models.RecoveryCode).filter(
        models.RecoveryCode.id == recovery_id,
        models.RecoveryCode.code == sub.code,
    ).first()
    if not row:
        return None
    if row.revoked_at:
        return row
    row.revoked_at = _now_ms()
    row.revoked_by = admin_id
    db.commit()
    db.refresh(row)
    write_admin_audit(
        db=db, admin_id=admin_id, action="revoke_recovery",
        target_code=sub.code, target_account_id=sub.account_id,
        field_name="recovery_code", old_value=row.code_prefix, new_value=None,
        reason=reason, ip_address=ip_address,
        metadata={"recovery_id": row.id},
    )
    return row


def list_recovery_codes(db: Session, code: str) -> List[models.RecoveryCode]:
    sub = get_subscription(db, code)
    if not sub:
        return []
    return (
        db.query(models.RecoveryCode)
        .filter(models.RecoveryCode.code == sub.code)
        .order_by(models.RecoveryCode.issued_at.desc())
        .all()
    )


def validate_recovery_code(db: Session, raw_code: str, code: str = None):
    raw_code = raw_code.strip().upper()
    code_hash = hashlib.sha256(raw_code.encode("utf-8")).hexdigest()
    q = db.query(models.RecoveryCode).filter(models.RecoveryCode.code_hash == code_hash)
    if code:
        q = q.filter(models.RecoveryCode.code == code.strip().upper())
    row = q.first()
    if not row:
        return None
    now = _now_ms()
    if row.revoked_at or row.used_at:
        return None
    if row.expires_at and now > row.expires_at:
        return None
    if row.attempt_count >= row.max_attempts:
        return None
    return row


def mark_recovery_code_used(db: Session, recovery_id: int):
    row = db.query(models.RecoveryCode).filter(models.RecoveryCode.id == recovery_id).first()
    if row and not row.used_at:
        row.used_at = _now_ms()
        db.commit()
        db.refresh(row)
    return row


# ═══════════════════════════════════════════════════════════════════
#  أدوات مساعدة
# ═══════════════════════════════════════════════════════════════════

def _now_ms() -> int:
    return int(datetime.utcnow().timestamp() * 1000)


def _mask_email(email: str) -> str:
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    return f"{local[:2]}***@{domain}"


def _mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 4:
        return "***"
    return f"{phone[:4]}****{digits[-3:]}"


def _generate_recovery_code() -> Tuple[str, str, str]:
    groups = [secrets.token_hex(2).upper() for _ in range(3)]
    raw = f"RCV-{groups[0]}-{groups[1]}-{groups[2]}"
    prefix = f"RCV-{groups[0]}"
    code_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return raw, code_hash, prefix


def _generate_otp() -> Tuple[str, str]:
    raw = f"{secrets.randbelow(1_000_000):06d}"
    otp_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return raw, otp_hash


def _assert_unique_binding(db: Session, code: str, field: str, value: str) -> None:
    if field not in ("bound_email", "bound_phone"):
        raise ValueError(f"Unsupported binding field: {field}")
    row = db.execute(
        text(f"""
            SELECT code FROM subscription_codes
            WHERE {field} = :v AND code <> :c
            LIMIT 1
        """),
        {"v": value, "c": code},
    ).fetchone()
    if row:
        raise ValueError(f"{field} already bound to another account")


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.strip().encode("utf-8")).hexdigest()


def _build_whatsapp_message(sub, old_user_id: str, new_user_id: str,
                             device_model: str) -> str:
    expires = sub.subscription_expires_at or sub.expires_at
    remaining = sub.remaining_minutes
    lines = [
        "🔐 طلب إعادة تفعيل اشتراك",
        "─────────────────",
        f"📧 الحساب: {sub.account_id} ({sub.account_type or '—'})",
        f"🆔 المعرف القديم: {old_user_id or '—'}",
        f"🆔 المعرف الجديد: {new_user_id}",
        f"📱 الجهاز الحالي: {device_model or sub.device_model or '—'}",
        f"⏳ المتبقي: {remaining if remaining is not None else '—'} دقيقة",
        f"📅 الانتهاء: {expires if expires else '—'}",
        "─────────────────",
        "تم إيقاف الحساب مؤقتاً بانتظار موافقتكم على إعادة التفعيل.",
        "الرجاء تأكيد إعادة التفعيل لهذا المعرف.",
    ]
    return "\n".join(lines)


def _serialize_full_row(row) -> dict:
    if row is None:
        return {}
    m = dict(row._mapping)
    for k, v in m.items():
        if isinstance(v, datetime):
            m[k] = v.isoformat()
    return m


def _table_exists(db: Session, table_name: str) -> bool:
    try:
        result = db.execute(
            text("SELECT to_regclass(:t)"),
            {"t": table_name},
        ).scalar()
        return result is not None
    except Exception:
        return False
