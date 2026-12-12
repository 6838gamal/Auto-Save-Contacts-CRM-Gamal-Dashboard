from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, Request, status, Query
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy import text
from typing import List, Optional
import secrets
import string
import io
import csv

from . import schemas, crud
from .database import get_db, init_db, check_db_connection
from .routers import mobile_api


@asynccontextmanager
async def lifespan(app: FastAPI):
    ok = init_db(max_retries=3, delay=2)
    if not ok:
        print("⚠️ التطبيق يعمل لكن قاعدة البيانات غير متاحة. راجع /health لمعرفة الحالة.")
    yield


app = FastAPI(title="لوحة إدارة أكواد الاشتراك", lifespan=lifespan)

app.include_router(mobile_api.router)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


# ============================================================
# معالجات أخطاء قاعدة البيانات
# ============================================================

@app.exception_handler(OperationalError)
async def db_operational_error_handler(request: Request, exc: OperationalError):
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "error": "database_unavailable",
            "message": "تعذّر الاتصال بقاعدة البيانات. تحقق من تشغيل PostgreSQL وإعدادات الاتصال.",
            "details": str(exc.orig) if hasattr(exc, "orig") else str(exc),
        },
    )


@app.exception_handler(SQLAlchemyError)
async def db_sqlalchemy_error_handler(request: Request, exc: SQLAlchemyError):
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": "database_error",
            "message": "حدث خطأ في قاعدة البيانات.",
            "details": str(exc),
        },
    )


# ============================================================
# فحص الحالة
# ============================================================

@app.get("/health")
def health():
    ok, err = check_db_connection()
    if ok:
        return {"status": "ok", "database": "connected"}
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "degraded", "database": "disconnected", "message": err},
    )


# ============================================================
# الصفحة الرئيسية
# ============================================================

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


# ============================================================
# API — الاشتراكات
# ============================================================

@app.get("/api/subscriptions", response_model=List[schemas.SubscriptionResponse])
def list_subscriptions(skip: int = 0, limit: int = 1000, db: Session = Depends(get_db)):
    return crud.get_subscriptions_full(db, skip=skip, limit=limit)


@app.get("/api/subscriptions/check-code/{code}")
def check_code_exists(code: str, db: Session = Depends(get_db)):
    exists = crud.get_subscription(db, code) is not None
    return {"code": code.strip().upper(), "exists": exists}


@app.get("/api/subscriptions/by-user/{user_id}", response_model=schemas.SubscriptionResponse)
def get_subscription_by_user(user_id: str, db: Session = Depends(get_db)):
    sub = crud.get_subscription_by_user(db, user_id)
    if not sub:
        raise HTTPException(status_code=404, detail="لا يوجد اشتراك نشط لهذا المستخدم")
    return sub


@app.get("/api/subscriptions/by-account/{account_id}", response_model=schemas.SubscriptionResponse)
def get_subscription_by_account(account_id: str, db: Session = Depends(get_db)):
    sub = crud.get_subscription_by_account(db, account_id)
    if not sub:
        raise HTTPException(status_code=404, detail=f"لا يوجد اشتراك مرتبط بالحساب '{account_id}'")
    return sub


@app.get("/api/subscriptions/{code}", response_model=schemas.SubscriptionResponse)
def get_subscription(code: str, db: Session = Depends(get_db)):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return sub


@app.post("/api/subscriptions", response_model=schemas.SubscriptionResponse, status_code=201)
def create_subscription(sub: schemas.SubscriptionCreate, db: Session = Depends(get_db)):
    existing = crud.get_subscription(db, sub.code)
    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"الكود '{sub.code.strip().upper()}' موجود مسبقاً",
        )
    return crud.create_subscription(db, sub)


@app.put("/api/subscriptions/{code}", response_model=schemas.SubscriptionResponse)
def update_subscription(code: str, sub: schemas.SubscriptionUpdate, db: Session = Depends(get_db)):
    updated = crud.update_subscription(db, code, sub)
    if not updated:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return updated


@app.delete("/api/subscriptions/{code}")
def delete_subscription(code: str, db: Session = Depends(get_db)):
    deleted = crud.delete_subscription(db, code)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return {"message": f"تم حذف الكود '{code}' بنجاح"}


# ============================================================
# إعادة توليد كود اشتراك
# ============================================================

def _generate_unique_code(db: Session, max_attempts: int = 20) -> str:
    alphabet = string.ascii_uppercase.replace("I", "").replace("O", "") + "23456789"
    for _ in range(max_attempts):
        code = "-".join(
            "".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3)
        )
        if not crud.get_subscription(db, code):
            return code
    raise HTTPException(status_code=500, detail="تعذّر توليد كود فريد، حاول مرة أخرى")


@app.post("/api/subscriptions/{code}/regenerate", response_model=schemas.SubscriptionResponse)
def regenerate_subscription_code(code: str, db: Session = Depends(get_db)):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")

    new_code = _generate_unique_code(db)
    updated = crud.rename_subscription_code(db, code, new_code)
    if not updated:
        raise HTTPException(status_code=500, detail="فشل تحديث الكود")
    return updated


# ============================================================
# تفعيل / إيقاف سريع
# ============================================================

@app.patch("/api/subscriptions/{code}/toggle", response_model=schemas.SubscriptionResponse)
def toggle_subscription(code: str, db: Session = Depends(get_db)):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    sub.is_active = not sub.is_active
    db.commit()
    db.refresh(sub)
    return sub


# ============================================================
# تحديث الاسم الرباعي
# ============================================================

@app.patch("/api/subscriptions/{code}/fullname")
def update_user_fullname(code: str, payload: dict, db: Session = Depends(get_db)):
    full_name = (payload.get("full_name") or "").strip()
    if not full_name:
        raise HTTPException(status_code=400, detail="الاسم الرباعي مطلوب")
    if len(full_name) > 120:
        raise HTTPException(status_code=400, detail="الاسم طويل جداً (الحد 120 حرفاً)")

    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")

    sub.user_fullname = full_name
    db.commit()
    db.refresh(sub)
    return {"code": code, "user_fullname": full_name}


# ============================================================
# سجلات استخدام الكود / الحساب
# ============================================================

@app.get("/api/subscriptions/{code}/usage-logs")
def get_usage_logs(code: str, limit: int = 50, db: Session = Depends(get_db)):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return {
        "code": code.strip().upper(),
        "account_id": sub.account_id,
        "current_user_id": sub.current_user_id,
        "bound_user_id": sub.bound_user_id,
        "logs": crud.get_usage_logs(db, code=code, limit=limit),
    }


@app.get("/api/subscriptions/by-account/{account_id}/usage-logs")
def get_account_usage_logs(account_id: str, limit: int = 100, db: Session = Depends(get_db)):
    return {
        "account_id": account_id.strip().lower(),
        "logs": crud.get_usage_logs(db, account_id=account_id, limit=limit),
    }


# ============================================================
# ✨ الاستعادة (Restore)
# ============================================================

@app.post("/api/subscriptions/restore", response_model=schemas.RestoreResponse)
def restore_subscription(payload: schemas.RestoreRequest, db: Session = Depends(get_db)):
    """
    استعادة الحساب برمز الاستعادة:
    - غير موجود → not_found
    - مطابق → already_active (لا حاجة للاستعادة)
    - مختلف → restored + ACCOUNT_SUSPENDED + رسالة واتساب جاهزة
    """
    result = crud.restore_by_secret(
        db=db,
        recovery_secret=payload.recovery_secret,
        current_user_id=payload.current_user_id,
        android_id=payload.android_id,
        install_uuid=payload.install_uuid,
        device_model=payload.device_model,
        os_version=payload.os_version,
        network_type=payload.network_type,
        local_ip=payload.local_ip,
        public_ip=payload.public_ip,
    )
    if result["status"] == "not_found":
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@app.post("/api/subscriptions/{account_id}/reactivate", response_model=schemas.SubscriptionResponse)
def reactivate_subscription(account_id: str, db: Session = Depends(get_db)):
    """إعادة تفعيل الحساب يدوياً بعد المراجعة."""
    sub = crud.reactivate_account(db, account_id)
    if not sub:
        raise HTTPException(status_code=404, detail=f"لا يوجد اشتراك مرتبط بالحساب '{account_id}'")
    return sub


@app.post("/api/subscriptions/{account_id}/suspend", response_model=schemas.SubscriptionResponse)
def suspend_subscription(account_id: str, db: Session = Depends(get_db)):
    """إيقاف الحساب يدوياً."""
    sub = crud.get_subscription_by_account(db, account_id)
    if not sub:
        raise HTTPException(status_code=404, detail=f"لا يوجد اشتراك مرتبط بالحساب '{account_id}'")
    sub.account_status = "suspended"
    db.commit()
    db.refresh(sub)
    crud.log_event(
        db=db, event_type="ACCOUNT_SUSPENDED", result="blocked",
        message="إيقاف يدوي من لوحة الإدارة",
        account_id=sub.account_id, code=sub.code,
        used_by_user_id=sub.current_user_id,
    )
    return sub


# ============================================================
# ✨ التحقق الموحّد من الصلاحية
# ============================================================

@app.post("/api/subscriptions/check", response_model=schemas.SubscriptionCheckResponse)
def check_subscription(payload: schemas.SubscriptionCheckRequest, db: Session = Depends(get_db)):
    """التحقق من صلاحية الاشتراك للمعرف الحالي."""
    active = crud.is_subscription_active(db, payload.current_user_id)
    sub = None
    if payload.account_id:
        sub = crud.get_subscription_by_account(db, payload.account_id)
    if not sub:
        sub = crud.get_subscription_by_current_user(db, payload.current_user_id)
    return schemas.SubscriptionCheckResponse(
        is_active=active,
        account_status=(sub.account_status if sub else "unknown"),
        remaining_minutes=(sub.remaining_minutes if sub else None),
        subscription_expires_at=(
            (sub.subscription_expires_at or sub.expires_at) if sub else None
        ),
        message=("الاشتراك فعّال" if active else "الاشتراك غير فعّال"),
    )


# ============================================================
# الأجهزة
# ============================================================

def _dedupe_devices(rows: list) -> list:
    """إزالة التكرار: سجل واحد لكل current_user_id (الأحدث)."""
    seen = {}
    for u in rows:
        key = str(
            u.get("current_user_id")
            or u.get("bound_user_id")
            or u.get("install_uuid")
            or ""
        ).strip()
        if not key:
            continue
        prev = seen.get(key)
        if not prev:
            seen[key] = u
        else:
            merged = {**prev}
            for k, v in u.items():
                if v not in (None, "", 0) or merged.get(k) in (None, "", 0):
                    merged[k] = v
            prev_ls = prev.get("last_seen") or ""
            new_ls = u.get("last_seen") or ""
            if new_ls > prev_ls:
                merged["last_seen"] = new_ls
            if u.get("user_fullname"):
                merged["user_fullname"] = u["user_fullname"]
            seen[key] = merged
    return list(seen.values())


@app.get("/api/users")
def list_devices(
    skip: int = 0,
    limit: int = 500,
    q: str = Query(None, description="بحث بالمعرف/الحساب/الاسم/IP/الموديل/UUID"),
    db: Session = Depends(get_db),
):
    fetch_limit = (skip + limit) * 3
    if q:
        raw = crud.search_devices(db, q, limit=fetch_limit)
    else:
        raw = crud.get_devices(db, skip=0, limit=fetch_limit)

    deduped = _dedupe_devices(raw)
    return deduped[skip: skip + limit]


@app.get("/api/users/{device_id}")
def device_details(device_id: str, db: Session = Depends(get_db)):
    details = crud.get_device(db, device_id)
    if not details:
        raise HTTPException(status_code=404, detail=f"الجهاز '{device_id}' غير موجود")
    return details


@app.get("/api/users/{device_id}/ips")
def device_ips(device_id: str, db: Session = Depends(get_db)):
    return {"device_id": device_id, "ips": crud.get_ips_for_device(db, device_id)}


# ============================================================
# التصدير — CSV / XLSX (الاشتراكات فقط)
# ============================================================

_EXPORT_COLUMNS = [
    ("code", "الكود"),
    ("plan_label", "الخطة"),
    ("account_id", "الحساب"),
    ("account_type", "نوع الحساب"),
    ("user_fullname", "الاسم الرباعي"),
    ("current_user_id", "المعرف الحالي"),
    ("bound_user_id", "المعرف الأصلي"),
    ("account_status", "حالة الحساب"),
    ("restore_count", "عدد الاستعادات"),
    ("last_restored_at", "آخر استعادة"),
    ("subscription_started_at", "بدء الاشتراك"),
    ("subscription_expires_at", "انتهاء الاشتراك"),
    ("remaining_minutes", "المتبقي (دقيقة)"),
    ("device_model", "الموديل"),
    ("os_version", "نظام التشغيل"),
    ("public_ip", "IP عام"),
    ("local_ip", "IP محلي"),
    ("network_type", "الشبكة"),
    ("location_info", "الموقع"),
    ("used_contacts", "جهات محفوظة"),
    ("max_contacts", "حد الجهات"),
    ("first_seen", "أول ظهور"),
    ("last_seen", "آخر ظهور"),
    ("install_uuid", "UUID"),
    ("app_version", "إصدار التطبيق"),
    ("expires_at", "الانتهاء (قديم)"),
    ("is_active", "الحالة"),
]


def _build_export_rows(db: Session, codes: Optional[str] = None):
    if codes:
        code_list = [c.strip().upper() for c in codes.split(",") if c.strip()]
        subs = [crud.get_subscription(db, c) for c in code_list]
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
    return crud.get_subscriptions_full(db, skip=0, limit=100000)


@app.get("/api/export/subscriptions")
def export_subscriptions(
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    codes: str = Query(None, description="أكواد مفصولة بفواصل (فارغ = الكل)"),
    db: Session = Depends(get_db),
):
    rows = _build_export_rows(db, codes)

    if format == "csv":
        buf = io.StringIO()
        buf.write("\uFEFF")
        writer = csv.writer(buf)
        writer.writerow([label for _, label in _EXPORT_COLUMNS])
        for r in rows:
            writer.writerow([r.get(k, "") for k, _ in _EXPORT_COLUMNS])
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="subscriptions.csv"'},
        )
    else:
        try:
            from openpyxl import Workbook
        except ImportError:
            raise HTTPException(
                status_code=500,
                detail="openpyxl غير مثبّت. نفّذ: pip install openpyxl",
            )
        wb = Workbook()
        ws = wb.active
        ws.title = "Subscriptions"
        ws.append([label for _, label in _EXPORT_COLUMNS])
        for r in rows:
            ws.append([r.get(k, "") for k, _ in _EXPORT_COLUMNS])
        out = io.BytesIO()
        wb.save(out)
        out.seek(0)
        return StreamingResponse(
            out,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="subscriptions.xlsx"'},
        )


# ============================================================
# إحصاءات
# ============================================================

@app.get("/api/stats")
def stats(db: Session = Depends(get_db)):
    total = db.query(crud.models.Subscription).count()
    active = (
        db.query(crud.models.Subscription)
        .filter(crud.models.Subscription.is_active == True)
        .count()
    )
    bound = (
        db.query(crud.models.Subscription)
        .filter(
            crud.models.Subscription.bound_user_id.isnot(None),
            crud.models.Subscription.bound_user_id != "",
        )
        .count()
    )
    suspended = (
        db.query(crud.models.Subscription)
        .filter(crud.models.Subscription.account_status == "suspended")
        .count()
    )
    expired = (
        db.query(crud.models.Subscription)
        .filter(crud.models.Subscription.account_status == "expired")
        .count()
    )
    restored = (
        db.query(crud.models.Subscription)
        .filter(crud.models.Subscription.restore_count > 0)
        .count()
    )
    devices = (
        db.query(crud.models.Subscription)
        .filter(crud.models.Subscription.install_uuid.isnot(None))
        .count()
    )
    return {
        "total_subscriptions": total,
        "active_subscriptions": active,
        "bound_subscriptions": bound,
        "suspended_accounts": suspended,
        "expired_accounts": expired,
        "restored_accounts": restored,
        "registered_devices": devices,
    }
