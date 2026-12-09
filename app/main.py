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

from . import schemas, crud, crud_contacts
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
# API Endpoints — الاشتراكات
# ============================================================

@app.get("/api/subscriptions", response_model=List[schemas.SubscriptionResponse])
def list_subscriptions(skip: int = 0, limit: int = 1000, db: Session = Depends(get_db)):
    """قائمة كل الاشتراكات مع كل الأعمدة + آخر جهاز مستخدم."""
    return crud.get_subscriptions_full(db, skip=skip, limit=limit)


@app.get("/api/subscriptions/check-code/{code}")
def check_code_exists(code: str, db: Session = Depends(get_db)):
    """يتحقق من وجود كود دون إرجاع 404."""
    exists = crud.get_subscription(db, code) is not None
    return {"code": code.strip().upper(), "exists": exists}


@app.get("/api/subscriptions/by-user/{user_id}", response_model=schemas.SubscriptionResponse)
def get_subscription_by_user(user_id: str, db: Session = Depends(get_db)):
    sub = crud.get_subscription_by_user(db, user_id)
    if not sub:
        raise HTTPException(status_code=404, detail="لا يوجد اشتراك نشط لهذا المستخدم")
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
    """تحديث جزئي — يستخدم exclude_unset في crud."""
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
    """يولّد كوداً فريداً بصيغة XXXX-XXXX-XXXX."""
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
    """يولّد كوداً جديداً ويستبدل القديم في نفس السجل."""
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
    """تبدّل is_active بين True/False."""
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    sub.is_active = not sub.is_active
    db.commit()
    db.refresh(sub)
    return sub


# ============================================================
# ✨ تحديث الاسم الرباعي
# ============================================================

@app.patch("/api/subscriptions/{code}/fullname")
def update_user_fullname(code: str, payload: dict, db: Session = Depends(get_db)):
    """
    تحديث الاسم الرباعي للمستخدم المرتبط بالكود.
    Body: {"full_name": "محمد أحمد علي محمود"}
    """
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
# سجلات استخدام الكود
# ============================================================

@app.get("/api/subscriptions/{code}/usage-logs")
def get_usage_logs(code: str, limit: int = 50, db: Session = Depends(get_db)):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return {
        "code": code.strip().upper(),
        "bound_user_id": sub.bound_user_id,
        "logs": crud.get_usage_logs(db, code, limit=limit),
    }


# ============================================================
# ✨ الأجهزة — مع إزالة التكرار
# ============================================================

def _dedupe_devices(rows: list) -> list:
    """
    إزالة التكرار: سجل واحد لكل bound_user_id (الأحدث last_seen).
    إذا لم يوجد bound_user_id، يستخدم install_uuid كمفتاح.
    """
    seen = {}
    for u in rows:
        key = str(u.get("bound_user_id") or u.get("install_uuid") or "").strip()
        if not key:
            continue
        prev = seen.get(key)
        if not prev:
            seen[key] = u
        else:
            # دمج: احتفظ بالأحدث last_seen واملأ الحقول الفارغة
            merged = {**prev}
            for k, v in u.items():
                if v not in (None, "", 0) or merged.get(k) in (None, "", 0):
                    merged[k] = v
            # الأحدث last_seen
            prev_ls = prev.get("last_seen") or ""
            new_ls = u.get("last_seen") or ""
            if new_ls > prev_ls:
                merged["last_seen"] = new_ls
            # الاسم الرباعي: خذ أحدث قيمة غير فارغة
            if u.get("user_fullname"):
                merged["user_fullname"] = u["user_fullname"]
            seen[key] = merged
    return list(seen.values())


@app.get("/api/users")
def list_devices(
    skip: int = 0,
    limit: int = 500,
    q: str = Query(None, description="بحث بالمعرف/IP/اسم الجهاز/الموديل/UUID"),
    db: Session = Depends(get_db),
):
    """
    قائمة الأجهزة/المستخدمين مع إزالة التكرار.
    سجل واحد لكل bound_user_id (الأحدث last_seen).
    """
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
    """كل عناوين IP المرتبطة بجهاز معيّن."""
    return {"device_id": device_id, "ips": crud.get_ips_for_device(db, device_id)}


# ============================================================
# ✨ جهات الاتصال
# ============================================================

@app.get("/api/users/{device_id}/contacts")
def list_device_contacts(device_id: str, db: Session = Depends(get_db)):
    """كل جهات الاتصال المحفوظة لجهاز معيّن."""
    contacts = crud_contacts.get_contacts_for_device(db, device_id)
    return {"device_id": device_id, "count": len(contacts), "contacts": contacts}


@app.get("/api/users/{device_id}/contacts/{contact_id}")
def get_single_contact(device_id: str, contact_id: int, db: Session = Depends(get_db)):
    """جهة اتصال واحدة."""
    c = crud_contacts.get_contact(db, device_id, contact_id)
    if not c:
        raise HTTPException(status_code=404, detail="جهة الاتصال غير موجودة")
    return crud_contacts._serialize(c)


@app.post("/api/users/{device_id}/contacts")
def add_device_contact(
    device_id: str,
    c: schemas.ContactCreate,
    db: Session = Depends(get_db),
):
    """إضافة جهة اتصال واحدة."""
    obj = crud_contacts.add_contact(db, device_id, c)
    return crud_contacts._serialize(obj)


@app.post("/api/users/{device_id}/contacts/sync")
def bulk_sync_contacts(
    device_id: str,
    payload: schemas.ContactBulkCreate,
    db: Session = Depends(get_db),
):
    """رفع دفعة جهات اتصال من التطبيق المحمول."""
    items = [c.model_dump() for c in payload.contacts]
    added = crud_contacts.bulk_add_contacts(db, device_id, items)
    return {"device_id": device_id, "added": added}


@app.delete("/api/users/{device_id}/contacts/{contact_id}")
def delete_device_contact(
    device_id: str,
    contact_id: int,
    db: Session = Depends(get_db),
):
    """حذف جهة اتصال."""
    ok = crud_contacts.delete_contact(db, device_id, contact_id)
    if not ok:
        raise HTTPException(status_code=404, detail="جهة الاتصال غير موجودة")
    return {"message": "تم الحذف"}


# ============================================================
# ✨ التصدير — CSV / XLSX
# ============================================================

_EXPORT_COLUMNS = [
    ("code", "الكود"),
    ("plan_label", "الخطة"),
    ("bound_user_id", "الجهاز المرتبط"),
    ("user_fullname", "الاسم الرباعي"),
    ("last_used_user_id", "آخر جهاز"),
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
    ("expires_at", "الانتهاء"),
    ("is_active", "الحالة"),
]


def _build_export_rows(db: Session, codes: Optional[str] = None):
    """يبني قائمة صفوف للتصدير (الكل أو محددة)."""
    if codes:
        code_list = [c.strip().upper() for c in codes.split(",") if c.strip()]
        subs = [crud.get_subscription(db, c) for c in code_list]
        subs = [s for s in subs if s]
        return [{
            "code": s.code,
            "plan_label": s.plan_label,
            "bound_user_id": s.bound_user_id,
            "user_fullname": s.user_fullname,
            "last_used_user_id": crud.get_last_used_user_id(db, s.code),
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
    format: str = Query("csv", regex="^(csv|xlsx)$"),
    codes: str = Query(None, description="أكواد مفصولة بفواصل (فارغ = الكل)"),
    db: Session = Depends(get_db),
):
    """
    تصدير الاشتراكات (الكل أو محددة) بصيغة CSV أو XLSX.
    """
    rows = _build_export_rows(db, codes)

    if format == "csv":
        buf = io.StringIO()
        buf.write("\uFEFF")  # BOM للعربية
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


_CONTACT_COLUMNS = [
    ("name", "الاسم"),
    ("phone", "الهاتف"),
    ("email", "البريد"),
    ("notes", "ملاحظات"),
    ("saved_at", "تاريخ الحفظ"),
]


@app.get("/api/export/contacts/{device_id}")
def export_contacts(
    device_id: str,
    format: str = Query("csv", regex="^(csv|xlsx)$"),
    contact_id: int = Query(None, description="فارغ = كل جهات الجهاز"),
    db: Session = Depends(get_db),
):
    """
    تصدير جهات اتصال جهاز:
    - جهة واحدة (contact_id محدد)
    - كل جهات الجهاز (contact_id فارغ)
    """
    if contact_id:
        c = crud_contacts.get_contact(db, device_id, contact_id)
        contacts = [crud_contacts._serialize(c)] if c else []
    else:
        contacts = crud_contacts.get_contacts_for_device(db, device_id)

    if not contacts:
        raise HTTPException(status_code=404, detail="لا توجد جهات اتصال للتصدير")

    if format == "csv":
        buf = io.StringIO()
        buf.write("\uFEFF")
        writer = csv.writer(buf)
        writer.writerow([label for _, label in _CONTACT_COLUMNS])
        for c in contacts:
            writer.writerow([c.get(k, "") for k, _ in _CONTACT_COLUMNS])
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="contacts_{device_id}.csv"'
            },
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
        ws.title = "Contacts"
        ws.append([label for _, label in _CONTACT_COLUMNS])
        for c in contacts:
            ws.append([c.get(k, "") for k, _ in _CONTACT_COLUMNS])
        out = io.BytesIO()
        wb.save(out)
        out.seek(0)
        return StreamingResponse(
            out,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="contacts_{device_id}.xlsx"'
            },
        )


# ============================================================
# إحصاءات
# ============================================================

@app.get("/api/stats")
def stats(db: Session = Depends(get_db)):
    """إحصاءات سريعة للوحة."""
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
    devices = (
        db.query(crud.models.Subscription)
        .filter(crud.models.Subscription.install_uuid.isnot(None))
        .count()
    )
    return {
        "total_subscriptions": total,
        "active_subscriptions": active,
        "bound_subscriptions": bound,
        "registered_devices": devices,
    }
