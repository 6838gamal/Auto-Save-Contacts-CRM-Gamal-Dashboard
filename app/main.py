# ═══════════════════════════════════════════════════════════════════
#  main.py — النسخة الكاملة الموحّدة
#  يشمل: المسارات العامة + مسارات اللوحة الإدارية (مدمجة)
# ═══════════════════════════════════════════════════════════════════

from contextlib import asynccontextmanager
from fastapi import (
    FastAPI, Depends, HTTPException, Request, status, Query, APIRouter,
)
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from typing import List, Optional
import secrets
import string
import io
import csv

from . import schemas, crud, crud_contacts
from .database import get_db, init_db, check_db_connection
from .routers import mobile_api


# ═══════════════════════════════════════════════════════════════════
#  Lifespan
# ═══════════════════════════════════════════════════════════════════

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


# ═══════════════════════════════════════════════════════════════════
#  معالجات أخطاء قاعدة البيانات
# ═══════════════════════════════════════════════════════════════════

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


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    """
    يترجم أخطاء crud (STALE_VERSION / IMMUTABLE_FIELD / already bound ...)
    إلى HTTPException ذات رمز مناسب.
    """
    code = str(exc)
    if code == "STALE_VERSION":
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"error": "stale_version",
                     "message": "النسخة قديمة — أعد تحميل البروفايل ثم حاول مجددًا"},
        )
    if code == "EXPIRY_BEFORE_START":
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": "expiry_before_start",
                     "message": "تاريخ الانتهاء يجب أن يكون بعد تاريخ البدء"},
        )
    if code.startswith("IMMUTABLE_FIELD:"):
        field = code.split(":", 1)[1]
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": "immutable_field",
                     "message": f"الحقل '{field}' غير قابل للتعديل من اللوحة"},
        )
    if code == "INVALID_FIELD":
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": "invalid_field",
                     "message": "الحقل يجب أن يكون 'email' أو 'phone'"},
        )
    if "already bound" in code:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"error": "already_bound",
                     "message": "هذه القيمة مربوطة بحساب آخر مسبقًا"},
        )
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"error": "bad_request", "message": code},
    )


# ═══════════════════════════════════════════════════════════════════
#  فحص الحالة
# ═══════════════════════════════════════════════════════════════════

@app.get("/health")
def health():
    ok, err = check_db_connection()
    if ok:
        return {"status": "ok", "database": "connected"}
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "degraded", "database": "disconnected", "message": err},
    )


# ═══════════════════════════════════════════════════════════════════
#  الصفحة الرئيسية
# ═══════════════════════════════════════════════════════════════════

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


# ═══════════════════════════════════════════════════════════════════
#  API — الاشتراكات
# ═══════════════════════════════════════════════════════════════════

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


# ═══════════════════════════════════════════════════════════════════
#  إعادة توليد كود اشتراك
# ═══════════════════════════════════════════════════════════════════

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


# ═══════════════════════════════════════════════════════════════════
#  تفعيل / إيقاف سريع
# ═══════════════════════════════════════════════════════════════════

@app.patch("/api/subscriptions/{code}/toggle", response_model=schemas.SubscriptionResponse)
def toggle_subscription(code: str, db: Session = Depends(get_db)):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    sub.is_active = not sub.is_active
    db.commit()
    db.refresh(sub)
    return sub


# ═══════════════════════════════════════════════════════════════════
#  تحديث الاسم الرباعي
# ═══════════════════════════════════════════════════════════════════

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


# ═══════════════════════════════════════════════════════════════════
#  سجلات استخدام الكود / الحساب
# ═══════════════════════════════════════════════════════════════════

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


# ═══════════════════════════════════════════════════════════════════
#  الاستعادة / الإيقاف / إعادة التفعيل
# ═══════════════════════════════════════════════════════════════════

@app.post("/api/subscriptions/restore", response_model=schemas.RestoreResponse)
def restore_subscription(payload: schemas.RestoreRequest, db: Session = Depends(get_db)):
    """يدعم الطريقتين: recovery_code (جديد) أو recovery_secret (قديم)."""
    if payload.recovery_code:
        result = crud.restore_by_code(
            db=db,
            raw_code=payload.recovery_code,
            current_user_id=payload.current_user_id,
            android_id=payload.android_id,
            install_uuid=payload.install_uuid,
            device_model=payload.device_model,
            os_version=payload.os_version,
            network_type=payload.network_type,
            local_ip=payload.local_ip,
            public_ip=payload.public_ip,
        )
    else:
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
    sub = crud.reactivate_account(db, account_id)
    if not sub:
        raise HTTPException(status_code=404, detail=f"لا يوجد اشتراك مرتبط بالحساب '{account_id}'")
    return sub


@app.post("/api/subscriptions/{account_id}/suspend", response_model=schemas.SubscriptionResponse)
def suspend_subscription(account_id: str, db: Session = Depends(get_db)):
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


# ═══════════════════════════════════════════════════════════════════
#  التحقق الموحّد من الصلاحية
# ═══════════════════════════════════════════════════════════════════

@app.post("/api/subscriptions/check", response_model=schemas.SubscriptionCheckResponse)
def check_subscription(payload: schemas.SubscriptionCheckRequest, db: Session = Depends(get_db)):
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


# ═══════════════════════════════════════════════════════════════════
#  الأجهزة
# ═══════════════════════════════════════════════════════════════════

def _dedupe_devices(rows: list) -> list:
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
    q: str = Query(None, description="بحث بالمعرف/الحساب/الاسم/IP/الموديل/UUID/الإيميل/الرقم"),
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


# ═══════════════════════════════════════════════════════════════════
#  جهات الاتصال — إدارة
# ═══════════════════════════════════════════════════════════════════

@app.get("/api/admin/users/{device_id}/contacts")
def admin_list_device_contacts(device_id: str, db: Session = Depends(get_db)):
    contacts = crud_contacts.get_contacts_for_device(db, device_id)
    return {"device_id": device_id, "count": len(contacts), "contacts": contacts}


@app.get("/api/admin/users/{device_id}/contacts/{contact_id}")
def admin_get_single_contact(device_id: str, contact_id: int, db: Session = Depends(get_db)):
    c = crud_contacts.get_contact(db, device_id, contact_id)
    if not c:
        raise HTTPException(status_code=404, detail="جهة الاتصال غير موجودة")
    return crud_contacts._serialize(c)


@app.post("/api/admin/users/{device_id}/contacts")
def admin_add_device_contact(
    device_id: str,
    c: schemas.ContactCreate,
    db: Session = Depends(get_db),
):
    obj = crud_contacts.add_contact(db, device_id, c)
    return crud_contacts._serialize(obj)


@app.post("/api/admin/users/{device_id}/contacts/sync")
def admin_bulk_sync_contacts(
    device_id: str,
    payload: schemas.ContactBulkCreate,
    db: Session = Depends(get_db),
):
    items = [c.model_dump() for c in payload.contacts]
    added = crud_contacts.bulk_add_contacts(db, device_id, items)
    return {"device_id": device_id, "added": added}


@app.delete("/api/admin/users/{device_id}/contacts/{contact_id}")
def admin_delete_device_contact(
    device_id: str,
    contact_id: int,
    db: Session = Depends(get_db),
):
    ok = crud_contacts.delete_contact(db, device_id, contact_id)
    if not ok:
        raise HTTPException(status_code=404, detail="جهة الاتصال غير موجودة")
    return {"message": "تم الحذف"}


@app.delete("/api/admin/contacts")
def admin_bulk_delete_contacts(
    contact_ids: str = Query(..., description="IDs مفصولة بفواصل"),
    db: Session = Depends(get_db),
):
    try:
        ids = [int(x.strip()) for x in contact_ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="contact_ids يجب أن تكون أرقاماً")
    if not ids:
        raise HTTPException(status_code=400, detail="لم تُحدد أي IDs")
    n = crud_contacts.delete_contacts(db, ids)
    return {"deleted": n, "requested": len(ids)}


# ═══════════════════════════════════════════════════════════════════
#  التصدير — الاشتراكات
# ═══════════════════════════════════════════════════════════════════

_EXPORT_COLUMNS_SUBS = [
    ("code", "الكود"),
    ("plan_label", "الخطة"),
    ("account_id", "الحساب"),
    ("account_type", "نوع الحساب"),
    ("bound_email", "البريد الإلكتروني"),
    ("bound_phone", "رقم الهاتف"),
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
    ("expires_at", "الانتهاء"),
    ("is_active", "الحالة"),
]


def _build_csv_response(rows: list, columns: list, filename: str):
    buf = io.StringIO()
    buf.write("\uFEFF")
    writer = csv.writer(buf)
    writer.writerow([label for _, label in columns])
    for r in rows:
        writer.writerow([r.get(k, "") for k, _ in columns])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
    )


def _build_xlsx_response(rows: list, columns: list, filename: str, sheet: str):
    try:
        from openpyxl import Workbook
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail="openpyxl غير مثبّت. نفّذ: pip install openpyxl",
        )
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append([label for _, label in columns])
    for r in rows:
        ws.append([r.get(k, "") for k, _ in columns])
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'},
    )


@app.get("/api/export/subscriptions")
def export_subscriptions(
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    codes: str = Query(None, description="أكواد مفصولة بفواصل (فارغ = الكل)"),
    db: Session = Depends(get_db),
):
    code_list = [c.strip().upper() for c in codes.split(",")] if codes else None
    rows = crud.export_subscriptions_rows(db, codes=code_list)
    if format == "csv":
        return _build_csv_response(rows, _EXPORT_COLUMNS_SUBS, "subscriptions")
    return _build_xlsx_response(rows, _EXPORT_COLUMNS_SUBS, "subscriptions", "Subscriptions")


# ═══════════════════════════════════════════════════════════════════
#  التصدير — جهات الاتصال
# ═══════════════════════════════════════════════════════════════════

_EXPORT_COLUMNS_CONTACTS = [
    ("id", "المعرف"),
    ("device_id", "معرف الجهاز"),
    ("account_id", "الحساب"),
    ("name", "الاسم"),
    ("phone", "الهاتف"),
    ("email", "البريد"),
    ("notes", "ملاحظات"),
    ("saved_at", "تاريخ الحفظ"),
]


def _run_contacts_export(
    db: Session,
    scope: str,
    device_id: Optional[str],
    contact_ids: Optional[list],
    account_id: Optional[str],
    format: str,
    filename_prefix: str,
):
    try:
        rows = crud_contacts.resolve_export_contacts(
            db,
            scope=scope,
            device_id=device_id,
            contact_ids=contact_ids,
            account_id=account_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not rows:
        raise HTTPException(status_code=404, detail="لا توجد جهات اتصال للتصدير")

    filename = f"{filename_prefix}_{scope}"
    if format == "csv":
        return _build_csv_response(rows, _EXPORT_COLUMNS_CONTACTS, filename)
    return _build_xlsx_response(rows, _EXPORT_COLUMNS_CONTACTS, filename, "Contacts")


@app.get("/api/export/contacts")
def export_contacts_query(
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    scope: str = Query("all", pattern="^(one|many|all)$", description="one | many | all"),
    contact_id: int = Query(None, description="scope=one: المعرف الوحيد"),
    contact_ids: str = Query(None, description="scope=many: IDs مفصولة بفواصل"),
    device_id: str = Query(None, description="scope=all: كل جهات جهاز"),
    account_id: str = Query(None, description="scope=all: كل جهات حساب"),
    db: Session = Depends(get_db),
):
    ids = None
    if scope == "one":
        if not contact_id:
            raise HTTPException(status_code=400, detail="scope=one يتطلب contact_id")
        ids = [contact_id]
    elif scope == "many":
        if not contact_ids:
            raise HTTPException(status_code=400, detail="scope=many يتطلب contact_ids")
        try:
            ids = [int(x.strip()) for x in contact_ids.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="contact_ids يجب أن تكون أرقاماً مفصولة بفواصل")

    prefix = f"contacts_{device_id}" if device_id else "contacts"
    return _run_contacts_export(db, scope, device_id, ids, account_id, format, prefix)


@app.post("/api/export/contacts")
def export_contacts_body(payload: schemas.ExportRequest, db: Session = Depends(get_db)):
    prefix = f"contacts_{payload.device_id}" if payload.device_id else "contacts"
    return _run_contacts_export(
        db,
        scope=payload.scope,
        device_id=payload.device_id,
        contact_ids=payload.contact_ids,
        account_id=payload.account_id,
        format=payload.format,
        filename_prefix=prefix,
    )


# ═══════════════════════════════════════════════════════════════════
#  إحصاءات
# ═══════════════════════════════════════════════════════════════════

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
    contacts_total = db.query(crud.models.Contact).count()

    # ===== جديد =====
    bound_email_count = (
        db.query(crud.models.Subscription)
        .filter(crud.models.Subscription.bound_email.isnot(None))
        .count()
    )
    bound_phone_count = (
        db.query(crud.models.Subscription)
        .filter(crud.models.Subscription.bound_phone.isnot(None))
        .count()
    )
    active_recovery_codes = (
        db.query(crud.models.RecoveryCode)
        .filter(
            crud.models.RecoveryCode.revoked_at.is_(None),
            crud.models.RecoveryCode.used_at.is_(None),
        )
        .count()
    )
    admin_audit_entries = db.query(crud.models.AdminAuditLog).count()

    return {
        "total_subscriptions": total,
        "active_subscriptions": active,
        "bound_subscriptions": bound,
        "suspended_accounts": suspended,
        "expired_accounts": expired,
        "restored_accounts": restored,
        "registered_devices": devices,
        "total_contacts": contacts_total,
        # جديد
        "bound_email_accounts": bound_email_count,
        "bound_phone_accounts": bound_phone_count,
        "active_recovery_codes": active_recovery_codes,
        "admin_audit_entries": admin_audit_entries,
    }


# ═══════════════════════════════════════════════════════════════════
#  ═══ ADMIN ROUTER (مدمج) — مسارات اللوحة الإدارية ═══
# ═══════════════════════════════════════════════════════════════════
#  إن أردت فصلها في routers/admin.py:
#   1) احذف من هنا حتى نهاية الملف.
#   2) أضف في الأعلى: from .routers import mobile_api, admin
#   3) أضف بعد include_router(mobile_api.router): app.include_router(admin.router)
# ═══════════════════════════════════════════════════════════════════

admin_router = APIRouter(prefix="/api/admin", tags=["admin"])


def _get_admin_id(request: Request) -> str:
    """
    استخرج هوية الأدمن من الطلب.
    عدّلها حسب نظامك (JWT / session / API key).
    """
    admin_id = request.headers.get("X-Admin-Id") or request.headers.get("X-Admin-User")
    if not admin_id:
        return "unknown_admin"
    return admin_id.strip()


def _get_client_ip(request: Request) -> Optional[str]:
    fwd = request.headers.get("X-Forwarded-For")
    if fwd:
        return fwd.split(",")[0].strip()
    real = request.headers.get("X-Real-IP")
    if real:
        return real.strip()
    if request.client:
        return request.client.host
    return None


# ─── PATCH انتقائي ─────────────────────────────────────────────────

@admin_router.patch("/profiles/{code}", response_model=schemas.SubscriptionResponse)
def admin_patch_profile(
    code: str,
    payload: schemas.AdminProfilePatch,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = _get_admin_id(request)
    ip = _get_client_ip(request)
    sub = crud.admin_patch_profile(
        db=db, code=code, payload=payload,
        admin_id=admin_id, ip_address=ip,
    )
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return sub


# ─── ربط الإيميل / الرقم ──────────────────────────────────────────

@admin_router.post("/profiles/{code}/bind-email")
def admin_bind_email(
    code: str,
    payload: schemas.BindEmailRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = _get_admin_id(request)
    ip = _get_client_ip(request)
    result = crud.bind_email(
        db=db, code=code, req=payload,
        admin_id=admin_id, ip_address=ip,
    )
    if not result:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    if isinstance(result, dict) and "otp_id" in result:
        return {
            "status": "otp_issued",
            "otp_id": result["otp_id"],
            "target": result["target"],
            "message": "أُرسل رمز التحقق. استخدم /verify-otp لإكمال الربط.",
        }
    return {"status": "bound", "code": result.code, "bound_email": result.bound_email}


@admin_router.post("/profiles/{code}/bind-phone")
def admin_bind_phone(
    code: str,
    payload: schemas.BindPhoneRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = _get_admin_id(request)
    ip = _get_client_ip(request)
    result = crud.bind_phone(
        db=db, code=code, req=payload,
        admin_id=admin_id, ip_address=ip,
    )
    if not result:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    if isinstance(result, dict) and "otp_id" in result:
        return {
            "status": "otp_issued",
            "otp_id": result["otp_id"],
            "target": result["target"],
            "message": "أُرسل رمز التحقق. استخدم /verify-otp لإكمال الربط.",
        }
    return {"status": "bound", "code": result.code, "bound_phone": result.bound_phone}


@admin_router.post("/profiles/{code}/unbind")
def admin_unbind(
    code: str,
    field: str = Query(..., pattern="^(email|phone)$"),
    request: Request = None,
    db: Session = Depends(get_db),
):
    admin_id = _get_admin_id(request)
    ip = _get_client_ip(request)
    sub = crud.unbind_contact(
        db=db, code=code, field=field,
        admin_id=admin_id, reason=None, ip_address=ip,
    )
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return {"status": "unbound", "code": sub.code, "field": field}


# ─── OTP ──────────────────────────────────────────────────────────

@admin_router.post("/profiles/{code}/otp/issue", response_model=schemas.OtpIssueResponse)
def admin_issue_otp(
    code: str,
    payload: schemas.OtpIssueRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = _get_admin_id(request)
    result = crud.issue_otp(db=db, code=code, req=payload, admin_id=admin_id)
    if not result:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return schemas.OtpIssueResponse(
        otp_id=result["otp_id"],
        channel=result["channel"],
        target_masked=result["target_masked"],
        expires_at=result["expires_at"],
        message="تم إصدار رمز التحقق.",
    )


@admin_router.post("/profiles/{code}/otp/verify", response_model=schemas.OtpVerifyResponse)
def admin_verify_otp(
    code: str,
    payload: schemas.OtpVerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = _get_admin_id(request)
    ip = _get_client_ip(request)
    result = crud.verify_otp(
        db=db, code=code, req=payload,
        admin_id=admin_id, ip_address=ip,
    )
    return schemas.OtpVerifyResponse(**result)


# ─── رموز الاستعادة ───────────────────────────────────────────────

@admin_router.post(
    "/profiles/{code}/recovery-code/issue",
    response_model=schemas.IssueRecoveryCodeResponse,
)
def admin_issue_recovery_code(
    code: str,
    payload: schemas.IssueRecoveryCodeRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = _get_admin_id(request)
    ip = _get_client_ip(request)
    result = crud.issue_recovery_code(
        db=db, code=code, req=payload,
        admin_id=admin_id, ip_address=ip,
    )
    if not result:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return schemas.IssueRecoveryCodeResponse(**result)


@admin_router.post("/profiles/{code}/recovery-code/{recovery_id}/revoke")
def admin_revoke_recovery_code(
    code: str,
    recovery_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = _get_admin_id(request)
    ip = _get_client_ip(request)
    row = crud.revoke_recovery_code(
        db=db, code=code, recovery_id=recovery_id,
        admin_id=admin_id, reason=None, ip_address=ip,
    )
    if not row:
        raise HTTPException(status_code=404, detail="رمز الاستعادة غير موجود")
    return {"status": "revoked", "recovery_id": row.id, "revoked_at": row.revoked_at}


@admin_router.get(
    "/profiles/{code}/recovery-codes",
    response_model=schemas.RecoveryCodeListResponse,
)
def admin_list_recovery_codes(code: str, db: Session = Depends(get_db)):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    rows = crud.list_recovery_codes(db, code)
    now_ms = crud._now_ms()
    items = [
        schemas.RecoveryCodeItem(
            id=r.id, code_prefix=r.code_prefix, method=r.method,
            issued_at=r.issued_at, issued_by=r.issued_by,
            expires_at=r.expires_at, used_at=r.used_at,
            revoked_at=r.revoked_at, revoked_by=r.revoked_by,
            attempt_count=r.attempt_count, max_attempts=r.max_attempts,
            is_active=(
                r.revoked_at is None
                and r.used_at is None
                and (r.expires_at is None or now_ms <= r.expires_at)
                and r.attempt_count < r.max_attempts
            ),
        )
        for r in rows
    ]
    return schemas.RecoveryCodeListResponse(code=sub.code, count=len(items), items=items)


# ─── سجل التدقيق ──────────────────────────────────────────────────

@admin_router.get(
    "/profiles/{code}/audit",
    response_model=schemas.AdminAuditListResponse,
)
def admin_get_audit(
    code: str,
    action: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    rows = crud.list_audit_log(db, code=code, action=action, limit=limit)
    items = [
        schemas.AdminAuditItem(
            id=r.id, admin_id=r.admin_id, action=r.action,
            target_code=r.target_code, target_account_id=r.target_account_id,
            field_name=r.field_name, old_value=r.old_value, new_value=r.new_value,
            reason=r.reason, ip_address=r.ip_address,
            metadata_json=r.metadata_json, created_at=r.created_at,
        )
        for r in rows
    ]
    return schemas.AdminAuditListResponse(
        target_code=sub.code, count=len(items), items=items,
    )


# ─── ربط الـ router المدمج بالتطبيق ───────────────────────────────

app.include_router(admin_router)
