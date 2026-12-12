from sqlalchemy.orm import Session
from sqlalchemy import text, func
from datetime import datetime
import hashlib
import json
from . import models, schemas


# ============================================================
# الاشتراكات — CRUD
# ============================================================

def get_subscriptions(db: Session, skip: int = 0, limit: int = 1000):
    """النسخة القديمة (ORM) — للتوافق."""
    return (
        db.query(models.Subscription)
        .order_by(models.Subscription.created_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


def get_subscriptions_full(db: Session, skip: int = 0, limit: int = 1000):
    """
    النسخة الكاملة: ترجع كل الأعمدة + آخر جهاز استخدم الكود.
    """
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
        return [_serialize_full_row(r) for r in rows]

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
    return result


def get_subscription(db: Session, code: str):
    """جلب كود اشتراك بالكود (PK)."""
    return (
        db.query(models.Subscription)
        .filter(models.Subscription.code == code.strip().upper())
        .first()
    )


def get_subscription_by_account(db: Session, account_id: str):
    """جلب اشتراك بواسطة account_id (المرجع الثابت)."""
    return (
        db.query(models.Subscription)
        .filter(models.Subscription.account_id == account_id.strip().lower())
        .order_by(models.Subscription.updated_at.desc())
        .first()
    )


def get_subscription_by_recovery_hash(db: Session, recovery_secret_hash: str):
    """جلب اشتراك بواسطة hash رمز الاستعادة."""
    return (
        db.query(models.Subscription)
        .filter(models.Subscription.recovery_secret_hash == recovery_secret_hash)
        .first()
    )


def get_subscription_by_current_user(db: Session, current_user_id: str):
    """جلب اشتراك نشط بالمعرف الحالي."""
    return (
        db.query(models.Subscription)
        .filter(models.Subscription.current_user_id == current_user_id)
        .order_by(models.Subscription.updated_at.desc())
        .first()
    )


def is_subscription_active(db: Session, current_user_id: str) -> bool:
    """
    التحقق الموحّد:
    - account_status == 'active'
    - subscription_expires_at > now (أو expires_at)
    - is_subscribed و is_active
    """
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
    data = sub.model_dump()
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
    """تحديث جزئي — exclude_unset لتفادي تصفير الحقول غير المرسلة."""
    db_sub = get_subscription(db, code)
    if not db_sub:
        return None
    data = sub.model_dump(exclude_unset=True)
    data.pop("code", None)
    if "account_id" in data and data["account_id"]:
        data["account_id"] = data["account_id"].strip().lower()
    for key, value in data.items():
        setattr(db_sub, key, value)
    db_sub.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(db_sub)
    return db_sub


def delete_subscription(db: Session, code: str):
    """حذف اشتراك + سجلات استخدامه."""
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


def get_subscription_by_user(db: Session, user_id: str):
    """توافق: جلب اشتراك نشط بالجهاز (bound أو current)."""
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


# ============================================================
# إعادة توليد كود اشتراك
# ============================================================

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


# ============================================================
# سجل الأحداث — موحّد (بدون جدول جديد)
# ============================================================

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
    """يسجّل أي حدث في code_usage_logs."""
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
    """
    توافق مع القديم: يسجّل CODE_ACTIVATED ويُعيد is_duplicate.
    """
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
    """سجلات الأحداث — بالكود أو بالحساب."""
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


# ============================================================
# الاستعادة
# ============================================================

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
    """
    استعادة الحساب:
    1) hash → البحث بالـ recovery_secret_hash
    2) غير موجود → RESTORE_FAILED
    3) current_user_id مطابق → RESTORE_ALREADY_ACTIVE
    4) مختلف → RESTORE_SUCCESS + ACCOUNT_SUSPENDED + تحديث المعرف
    """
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
    """إعادة تفعيل الحساب يدوياً بعد موافقة الدعم."""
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


# ============================================================
# التصدير
# ============================================================

def export_subscriptions_rows(db: Session, codes: list = None):
    """
    تصدير صفوف الاشتراكات:
    - codes محددة → تلك الأكواد فقط
    - codes=None → الكل
    """
    if codes:
        code_list = [c.strip().upper() for c in codes if c.strip()]
        subs = [get_subscription(db, c) for c in code_list]
        subs = [s for s in subs if s]
        return [{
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
            "remaining_minutes": s.remaining_minutes,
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
        } for s in subs]
    return get_subscriptions_full(db, skip=0, limit=100000)


# ============================================================
# الأجهزة / المستخدمون
# ============================================================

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
    return [_serialize_full_row(r) for r in rows]


def get_device(db: Session, device_id: str):
    sql = text(f"""
        SELECT {_DEVICE_COLUMNS_SQL}
        FROM subscription_codes
        WHERE current_user_id = :device_id
           OR bound_user_id = :device_id
           OR install_uuid = :device_id
           OR account_id = :device_id
           OR code = :device_id
        ORDER BY updated_at DESC
        LIMIT 1
    """)
    row = db.execute(sql, {"device_id": device_id}).fetchone()
    return _serialize_full_row(row) if row else None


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
        ORDER BY COALESCE(last_seen, updated_at) DESC
        LIMIT :limit
    """)
    rows = db.execute(sql, {"q": q, "limit": limit}).fetchall()
    return [_serialize_full_row(r) for r in rows]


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


# ============================================================
# دوال مساعدة
# ============================================================

def _hash_secret(secret: str) -> str:
    """SHA-256 للرمز. أضف salt ثابتاً في الإعدادات إن أردت."""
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
