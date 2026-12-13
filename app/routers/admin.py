# ═══════════════════════════════════════════════════════════════════
#  routers/admin.py — مسارات لوحة التحكم الإدارية
#  يشمل: PATCH انتقائي، ربط إيميل/رقم، OTP، رموز استعادة، تدقيق
# ═══════════════════════════════════════════════════════════════════

from fastapi import APIRouter, Depends, HTTPException, Request, status, Query
from sqlalchemy.orm import Session
from typing import Optional

from .. import schemas, crud
from ..database import get_db


router = APIRouter(prefix="/api/admin", tags=["admin"])


# ═══════════════════════════════════════════════════════════════════
#  أدوات مساعدة: استخراج هوية الأدمن و IP
# ═══════════════════════════════════════════════════════════════════

def get_admin_id(request: Request) -> str:
    """
    يستخرج هوية الأدمن من الطلب.
    - الافتراضي: ترويسة X-Admin-Id.
    - عدّلها لاحقًا لـ JWT / session / API key.
    """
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
    """يترجم أخطاء crud إلى HTTPException ذات رمز مناسب."""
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
    """
    تعديل انتقائي: خطة، حالة، انتهاء، اسم، ملاحظات.
    - يمنع الحقول المحظورة (account_id, recovery_secret_hash, bound_user_id).
    - يسجّل كل تغيير في admin_audit_log.
    - يدعم قفل تفاؤلي عبر identity_version (اختياري).
    """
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
    """
    method='admin' → يربط مباشرة (verified الآن).
    method='otp'   → يُنشئ OTP ويُعيد otp_id (أرسله للمستخدم عبر بريدك).
    """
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
        # لا نُعيد raw_otp في الاستجابة — يُرسل عبر مزود البريد خارجيًا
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
    """
    ⚠️ الرمز الخام (raw_code) يُعاد مرة واحدة فقط هنا.
    بعدها لا يمكن استرجاعه — فقط code_prefix يظهر في القائمة.
    """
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
