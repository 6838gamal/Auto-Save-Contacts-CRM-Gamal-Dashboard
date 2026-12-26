# ═══════════════════════════════════════════════════════════════════
#  routers/admin.py — مسارات لوحة التحكم الإدارية
#  يشمل: PATCH انتقائي، ربط إيميل/رقم، OTP، رموز استعادة، تدقيق
#         + تصدير/استيراد قاعدة البيانات (JSON) + معاينة الاستيراد
# ═══════════════════════════════════════════════════════════════════

from fastapi import APIRouter, Depends, HTTPException, Request, status, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from typing import Optional
from datetime import datetime, timezone
import json

from .. import schemas, crud
from ..database import get_db


router = APIRouter(prefix="/api/admin", tags=["admin"])


# ═══════════════════════════════════════════════════════════════════
#  أدوات مساعدة: استخراج هوية الأدمن و IP
# ═══════════════════════════════════════════════════════════════════

def get_admin_id(request: Request) -> str:
    admin_id = request.headers.get("X-Admin-Id") or request.headers.get("X-Admin-User")
    if not admin_id:
        return "unknown_admin"
    return admin_id.strip()


def get_client_ip(request: Request) -> Optional[str]:
    fwd = request.headers.get("X-Forwarded-For")
    if fwd:
        return fwd.split(",")[0].strip()
    real = request.headers.get("X-Real-IP")
    if real:
        return real.strip()
    if request.client:
        return request.client.host
    return None


def _translate_value_error(e: ValueError) -> HTTPException:
    code = str(e)
    if code == "STALE_VERSION":
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="النسخة قديمة — أعد تحميل البروفايل ثم حاول مجددًا",
        )
    if code == "EXPIRY_BEFORE_START":
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="تاريخ الانتهاء يجب أن يكون بعد تاريخ البدء",
        )
    if code.startswith("IMMUTABLE_FIELD:"):
        field = code.split(":", 1)[1]
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"الحقل '{field}' غير قابل للتعديل من اللوحة",
        )
    if code == "INVALID_FIELD":
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="الحقل يجب أن يكون 'email' أو 'phone'",
        )
    if "already bound" in code:
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="هذه القيمة مربوطة بحساب آخر مسبقًا",
        )
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=code)


def _norm_code(v) -> str:
    return str(v or "").strip().upper()


def _existing_map(db: Session) -> dict:
    """فهرس الكودات الموجودة حالياً في subscription_codes."""
    rows = db.query(crud.models.Subscription).all()
    return {_norm_code(r.code): r for r in rows}


# ═══════════════════════════════════════════════════════════════════
#  PATCH انتقائي للبروفايل
# ═══════════════════════════════════════════════════════════════════

@router.patch("/profiles/{code}", response_model=schemas.SubscriptionResponse)
def admin_patch_profile(
    code: str,
    payload: schemas.AdminProfilePatch,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    ip = get_client_ip(request)
    try:
        sub = crud.admin_patch_profile(
            db=db, code=code, payload=payload,
            admin_id=admin_id, ip_address=ip,
        )
    except ValueError as e:
        raise _translate_value_error(e)

    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return sub


# ═══════════════════════════════════════════════════════════════════
#  ربط الإيميل / الرقم
# ═══════════════════════════════════════════════════════════════════

@router.post("/profiles/{code}/bind-email")
def admin_bind_email(
    code: str,
    payload: schemas.BindEmailRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    ip = get_client_ip(request)
    try:
        result = crud.bind_email(
            db=db, code=code, req=payload,
            admin_id=admin_id, ip_address=ip,
        )
    except ValueError as e:
        raise _translate_value_error(e)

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


@router.post("/profiles/{code}/bind-phone")
def admin_bind_phone(
    code: str,
    payload: schemas.BindPhoneRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    ip = get_client_ip(request)
    try:
        result = crud.bind_phone(
            db=db, code=code, req=payload,
            admin_id=admin_id, ip_address=ip,
        )
    except ValueError as e:
        raise _translate_value_error(e)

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


@router.post("/profiles/{code}/unbind")
def admin_unbind(
    code: str,
    request: Request,
    field: str = Query(..., pattern="^(email|phone)$"),
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    ip = get_client_ip(request)
    try:
        sub = crud.unbind_contact(
            db=db, code=code, field=field,
            admin_id=admin_id, reason=None, ip_address=ip,
        )
    except ValueError as e:
        raise _translate_value_error(e)

    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return {"status": "unbound", "code": sub.code, "field": field}


# ═══════════════════════════════════════════════════════════════════
#  OTP — إصدار وتحقق
# ═══════════════════════════════════════════════════════════════════

@router.post("/profiles/{code}/otp/issue", response_model=schemas.OtpIssueResponse)
def admin_issue_otp(
    code: str,
    payload: schemas.OtpIssueRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    result = crud.issue_otp(db=db, code=code, req=payload, admin_id=admin_id)
    if not result:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return schemas.OtpIssueResponse(
        otp_id=result["otp_id"],
        channel=result["channel"],
        target_masked=result["target_masked"],
        expires_at=result["expires_at"],
        message="تم إصدار رمز التحقق. أرسله للمستخدم عبر القناة المختارة.",
    )


@router.post("/profiles/{code}/otp/verify", response_model=schemas.OtpVerifyResponse)
def admin_verify_otp(
    code: str,
    payload: schemas.OtpVerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    ip = get_client_ip(request)
    result = crud.verify_otp(
        db=db, code=code, req=payload,
        admin_id=admin_id, ip_address=ip,
    )
    return schemas.OtpVerifyResponse(**result)


# ═══════════════════════════════════════════════════════════════════
#  رموز الاستعادة
# ═══════════════════════════════════════════════════════════════════

@router.post(
    "/profiles/{code}/recovery-code/issue",
    response_model=schemas.IssueRecoveryCodeResponse,
)
def admin_issue_recovery_code(
    code: str,
    payload: schemas.IssueRecoveryCodeRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    ip = get_client_ip(request)
    result = crud.issue_recovery_code(
        db=db, code=code, req=payload,
        admin_id=admin_id, ip_address=ip,
    )
    if not result:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    return schemas.IssueRecoveryCodeResponse(**result)


@router.post("/profiles/{code}/recovery-code/{recovery_id}/revoke")
def admin_revoke_recovery_code(
    code: str,
    recovery_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    ip = get_client_ip(request)
    row = crud.revoke_recovery_code(
        db=db, code=code, recovery_id=recovery_id,
        admin_id=admin_id, reason=None, ip_address=ip,
    )
    if not row:
        raise HTTPException(status_code=404, detail="رمز الاستعادة غير موجود")
    return {"status": "revoked", "recovery_id": row.id, "revoked_at": row.revoked_at}


@router.get(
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
            id=r.id,
            code_prefix=r.code_prefix,
            method=r.method,
            issued_at=r.issued_at,
            issued_by=r.issued_by,
            expires_at=r.expires_at,
            used_at=r.used_at,
            revoked_at=r.revoked_at,
            revoked_by=r.revoked_by,
            attempt_count=r.attempt_count,
            max_attempts=r.max_attempts,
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


# ═══════════════════════════════════════════════════════════════════
#  سجل التدقيق
# ═══════════════════════════════════════════════════════════════════

@router.get(
    "/profiles/{code}/audit",
    response_model=schemas.AdminAuditListResponse,
)
def admin_get_audit(
    code: str,
    action: Optional[str] = Query(None, description="فلترة بنوع الإجراء"),
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    sub = crud.get_subscription(db, code)
    if not sub:
        raise HTTPException(status_code=404, detail=f"الكود '{code}' غير موجود")
    rows = crud.list_audit_log(db, code=code, action=action, limit=limit)
    items = [
        schemas.AdminAuditItem(
            id=r.id,
            admin_id=r.admin_id,
            action=r.action,
            target_code=r.target_code,
            target_account_id=r.target_account_id,
            field_name=r.field_name,
            old_value=r.old_value,
            new_value=r.new_value,
            reason=r.reason,
            ip_address=r.ip_address,
            metadata_json=r.metadata_json,
            created_at=r.created_at,
        )
        for r in rows
    ]
    return schemas.AdminAuditListResponse(
        target_code=sub.code, count=len(items), items=items,
    )


# ═══════════════════════════════════════════════════════════════════
#  تصدير / استيراد قاعدة البيانات (JSON)
# ═══════════════════════════════════════════════════════════════════

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _model_to_dict(obj) -> dict:
    result = {}
    for col in obj.__table__.columns:
        val = getattr(obj, col.name)
        if isinstance(val, datetime):
            val = val.isoformat()
        result[col.name] = val
    return result


@router.get("/database/export")
def admin_export_database(request: Request, db: Session = Depends(get_db)):
    admin_id = get_admin_id(request)
    try:
        models = crud.models

        subscriptions = [_model_to_dict(s) for s in db.query(models.Subscription).all()]
        contacts = [_model_to_dict(c) for c in db.query(models.Contact).all()]
        recovery_codes = [_model_to_dict(r) for r in db.query(models.RecoveryCode).all()]
        audit_logs = [_model_to_dict(a) for a in db.query(models.AdminAuditLog).all()]

        payload = {
            "exported_at": _now_iso(),
            "exported_by": admin_id,
            "version": 1,
            "counts": {
                "subscriptions": len(subscriptions),
                "contacts": len(contacts),
                "recovery_codes": len(recovery_codes),
                "admin_audit_logs": len(audit_logs),
            },
            "subscriptions": subscriptions,
            "contacts": contacts,
            "recovery_codes": recovery_codes,
            "admin_audit_logs": audit_logs,
        }
        return JSONResponse(content=payload)
    except SQLAlchemyError as e:
        raise HTTPException(status_code=500, detail=f"فشل التصدير: {str(e)}")


# الحقول المسموح استيرادها للاشتراكات — قائمة مُقيّدة لأمان الاستيراد
_SUB_IMPORT_FIELDS = {
    "plan_label", "account_id", "account_type", "account_status",
    "user_fullname", "notes",
    "bound_email", "bound_phone",
    "bound_email_verified_at", "bound_phone_verified_at",
    "binding_method", "binding_updated_at", "binding_updated_by",
    "is_subscribed", "is_active", "is_trial", "is_lifetime",
    "duration_minutes", "restore_count", "last_restored_at",
    "suspended_at", "restore_requested_at",
    "subscription_started_at", "subscription_expires_at",
    "expires_at", "remaining_minutes",
    "first_seen", "last_seen", "last_seen_epoch_ms",
    "device_id", "android_id", "install_uuid", "device_model", "os_version",
    "network_type", "public_ip", "local_ip", "location_info",
    "app_version", "last_used_user_id",
    "saved_contacts_count", "max_contacts", "used_contacts",
    "free_contacts_used", "free_contacts_limit", "free_tier_exhausted",
    "current_user_id", "bound_user_id", "bound_ip",
    "created_at", "updated_at",
}

_CONTACT_IMPORT_FIELDS = {
    "device_id", "account_id", "name", "phone", "email", "notes", "saved_at",
}

_RECOVERY_IMPORT_FIELDS = {
    "code", "account_id", "code_hash", "code_prefix", "method",
    "issued_at", "issued_by", "expires_at", "used_at",
    "revoked_at", "revoked_by", "attempt_count", "max_attempts",
}

_AUDIT_IMPORT_FIELDS = {
    "admin_id", "action", "target_code", "target_account_id",
    "field_name", "old_value", "new_value", "reason",
    "ip_address", "metadata_json", "created_at",
}


def _parse_iso_datetime(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val
    if isinstance(val, str):
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00"))
        except ValueError:
            return val
    return val


def _prepare_sub_payload(raw: dict) -> dict:
    clean = {}
    for k, v in raw.items():
        if k not in _SUB_IMPORT_FIELDS:
            continue
        if k == "code":
            continue
        if k in (
            "created_at", "updated_at",
            "bound_email_verified_at", "bound_phone_verified_at",
            "binding_updated_at", "last_restored_at",
            "suspended_at", "restore_requested_at",
            "first_seen", "last_seen",
        ):
            clean[k] = _parse_iso_datetime(v)
        else:
            clean[k] = v
    return clean


# ─── معاينة الاستيراد (لا تكتب شيئاً) ──────────────────────

def _same_record(existing, payload: dict) -> bool:
    return (
        (existing.account_status or "") == (payload.get("account_status") or "")
        and bool(existing.is_active) == bool(payload.get("is_active"))
        and (existing.bound_phone or "") == (payload.get("bound_phone") or "")
        and (existing.user_fullname or "") == (payload.get("user_fullname") or "")
        and int(existing.expires_at or 0) == int(payload.get("expires_at") or 0)
        and (existing.account_id or "") == (payload.get("account_id") or "")
    )


def _classify(items: list, existing_map: dict) -> list:
    out = []
    for it in items:
        if not isinstance(it, dict):
            out.append((it, "conflict", "سجل غير صالح"))
            continue
        code = _norm_code(it.get("code"))
        if not code:
            out.append((it, "conflict", "كود مفقود"))
            continue
        ex = existing_map.get(code)
        if ex is None:
            out.append((it, "new", "جديد"))
        elif _same_record(ex, it):
            out.append((it, "same", "مطابق تماماً"))
        else:
            out.append((it, "dup", "مكرر ببيانات مختلفة"))
    return out


@router.post("/database/preview", response_model=schemas.DatabasePreviewResponse)
def admin_preview_database(
    payload: schemas.DatabasePreviewPayload,
    db: Session = Depends(get_db),
):
    existing = _existing_map(db)
    classified = _classify(payload.items, existing)

    counts = {"new": 0, "dup": 0, "same": 0, "conflict": 0}
    preview = []
    for it, st, reason in classified:
        counts[st] += 1
        if len(preview) < 200:
            preview.append(schemas.DatabasePreviewItem(
                code=_norm_code(it.get("code")) if isinstance(it, dict) else None,
                account_id=it.get("account_id") if isinstance(it, dict) else None,
                user_fullname=it.get("user_fullname") if isinstance(it, dict) else None,
                account_status=it.get("account_status") if isinstance(it, dict) else None,
                expires_at=it.get("expires_at") if isinstance(it, dict) else None,
                is_lifetime=it.get("is_lifetime") if isinstance(it, dict) else None,
                status=st,
                reason=reason,
            ))

    return schemas.DatabasePreviewResponse(
        total=len(classified),
        counts=schemas.DatabasePreviewCounts(**counts),
        preview=preview,
        has_conflicts=counts["conflict"] > 0,
    )


# ─── تنفيذ الاستيراد (آمن — بدون فقدان حسابات) ──────────────

@router.post("/database/import", response_model=schemas.DatabaseImportResponse)
async def admin_import_database(
    request: Request,
    db: Session = Depends(get_db),
):
    admin_id = get_admin_id(request)
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON غير صالح")

    raw_mode = (body.get("mode") or "merge").lower()
    if raw_mode == "replace":
        raise HTTPException(
            status_code=400,
            detail="وضع الاستبدال (replace) معطّل لحماية الحسابات. استخدم merge أو skip_existing.",
        )
    if raw_mode not in ("merge", "skip_existing"):
        raise HTTPException(status_code=400, detail="mode يجب أن يكون merge أو skip_existing")

    mode = raw_mode
    skip_same = bool(body.get("skip_same", True))
    items = body.get("items") or []
    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=400, detail="لا توجد سجلات للاستيراد")

    models = crud.models
    existing = _existing_map(db)
    classified = _classify(items, existing)

    added = updated = skipped = failed = 0
    errors = []

    try:
        for it, st, _reason in classified:
            code = _norm_code(it.get("code")) if isinstance(it, dict) else ""
            if not code or st == "conflict":
                failed += 1
                if len(errors) < 20:
                    errors.append(f"سجل مرفوض: {_reason}")
                continue

            if st == "new":
                try:
                    clean = _prepare_sub_payload(it)
                    clean["code"] = code
                    db.add(models.Subscription(**clean))
                    db.commit()
                    added += 1
                    existing[code] = (
                        db.query(models.Subscription)
                        .filter(models.Subscription.code == code)
                        .first()
                    )
                except Exception as e:
                    db.rollback()
                    failed += 1
                    if len(errors) < 20:
                        errors.append(f"إضافة {code}: {str(e)}")
                continue

            cur = existing[code]
            if mode == "skip_existing":
                skipped += 1
                continue
            if st == "same" and skip_same:
                skipped += 1
                continue

            try:
                clean = _prepare_sub_payload(it)
                for k, v in clean.items():
                    if k != "code" and k in _SUB_IMPORT_FIELDS:
                        setattr(cur, k, v)
                db.commit()
                updated += 1
            except Exception as e:
                db.rollback()
                failed += 1
                if len(errors) < 20:
                    errors.append(f"تحديث {code}: {str(e)}")

        contacts_added = 0
        contacts_raw = body.get("contacts") or []
        if isinstance(contacts_raw, list):
            for c in contacts_raw:
                if not isinstance(c, dict):
                    continue
                try:
                    clean = {k: v for k, v in c.items() if k in _CONTACT_IMPORT_FIELDS}
                    if clean.get("saved_at"):
                        clean["saved_at"] = _parse_iso_datetime(clean["saved_at"])
                    if not clean.get("device_id") or not clean.get("name"):
                        continue
                    dup = (
                        db.query(models.Contact)
                        .filter_by(
                            device_id=clean["device_id"],
                            name=clean["name"],
                            phone=clean.get("phone"),
                        )
                        .first()
                    )
                    if dup:
                        continue
                    db.add(models.Contact(**clean))
                    contacts_added += 1
                except Exception as e:
                    if len(errors) < 20:
                        errors.append(f"جهة اتصال: {str(e)}")
            db.commit()

        recovery_imported = 0
        recovery_raw = body.get("recovery_codes") or []
        if isinstance(recovery_raw, list):
            for r in recovery_raw:
                if not isinstance(r, dict):
                    continue
                try:
                    clean = {k: v for k, v in r.items() if k in _RECOVERY_IMPORT_FIELDS}
                    for tk in ("issued_at", "expires_at", "used_at", "revoked_at"):
                        if tk in clean and clean[tk] is not None:
                            clean[tk] = _parse_iso_datetime(clean[tk])
                    if not clean.get("code") or not clean.get("code_hash"):
                        continue
                    dup = (
                        db.query(models.RecoveryCode)
                        .filter_by(code_hash=clean["code_hash"])
                        .first()
                    )
                    if dup:
                        continue
                    db.add(models.RecoveryCode(**clean))
                    recovery_imported += 1
                except Exception as e:
                    if len(errors) < 20:
                        errors.append(f"رمز استعادة: {str(e)}")
            db.commit()

        audit_imported = 0
        audit_raw = body.get("admin_audit_logs") or []
        if isinstance(audit_raw, list):
            for a in audit_raw:
                if not isinstance(a, dict):
                    continue
                try:
                    clean = {k: v for k, v in a.items() if k in _AUDIT_IMPORT_FIELDS}
                    if clean.get("created_at"):
                        clean["created_at"] = _parse_iso_datetime(clean["created_at"])
                    if not clean.get("admin_id") or not clean.get("action"):
                        continue
                    db.add(models.AdminAuditLog(**clean))
                    audit_imported += 1
                except Exception as e:
                    if len(errors) < 20:
                        errors.append(f"سجل تدقيق: {str(e)}")
            db.commit()

        try:
            crud.log_admin_audit(
                db=db,
                admin_id=admin_id,
                action="DATABASE_IMPORT",
                target_code=None,
                target_account_id=None,
                field_name=None,
                old_value=None,
                new_value=f"mode={mode}, added={added}, updated={updated}",
                reason="استيراد قاعدة البيانات من JSON",
                ip_address=get_client_ip(request),
                metadata_json=json.dumps({
                    "mode": mode,
                    "skip_same": skip_same,
                    "added": added,
                    "updated": updated,
                    "skipped": skipped,
                    "failed": failed,
                }),
            )
        except Exception:
            pass

        return schemas.DatabaseImportResponse(
            ok=True,
            message=(
                f"تم الاستيراد: {added} جديد، {updated} محدّث، "
                f"{skipped} متجاهل، {failed} فشل"
            ),
            added=added,
            updated=updated,
            skipped=skipped,
            failed=failed,
            contacts_added=contacts_added,
            admin_id=admin_id,
        )

    except SQLAlchemyError as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"فشل الاستيراد: {str(e)}")
