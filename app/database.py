import os
import time
import logging
from sqlalchemy import create_engine, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("uvicorn.error")

DATABASE_URL = os.getenv("DATABASE_URL", "")

engine = None
SessionLocal = None

if not DATABASE_URL:
    logger.error("❌ لم يتم العثور على DATABASE_URL في متغيرات البيئة")
else:
    try:
        engine = create_engine(
            DATABASE_URL,
            pool_pre_ping=True,
            pool_recycle=300,
            pool_size=5,
            max_overflow=10,
        )
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        logger.info("✅ تم إنشاء engine بنجاح")
    except Exception as e:
        logger.error(f"❌ فشل إنشاء الـ engine: {e}")

Base = declarative_base()


# ═══════════════════════════════════════════════════════════
#  أعمدة الاشتراك والجهاز والحساب
# ═══════════════════════════════════════════════════════════

_SUBSCRIPTION_COLUMN_MIGRATIONS = [
    # ===== أعمدة الجهاز =====
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS device_id TEXT DEFAULT ''",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS android_id TEXT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS install_uuid TEXT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS public_ip TEXT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS local_ip TEXT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS location_info TEXT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS device_model TEXT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS os_version TEXT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS network_type TEXT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS saved_contacts_count INT DEFAULT 0",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS free_contacts_used INT DEFAULT 0",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS free_contacts_limit INT DEFAULT 100",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS free_tier_exhausted BOOLEAN DEFAULT FALSE",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS app_version TEXT DEFAULT '1.0'",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS first_seen TIMESTAMPTZ DEFAULT NOW()",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS last_seen TIMESTAMPTZ DEFAULT NOW()",

    # ===== الاسم الرباعي =====
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS user_fullname VARCHAR(120)",

    # ===== الحساب (المرجع الثابت) =====
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS account_id VARCHAR(190)",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS account_type VARCHAR(16)",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS recovery_secret_hash VARCHAR(128)",

    # ===== المعرف الحالي =====
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS current_user_id TEXT",

    # ===== حالة الحساب والاستعادة =====
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS account_status VARCHAR(16) DEFAULT 'active'",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS suspended_at BIGINT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS restore_requested_at BIGINT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS last_restored_at BIGINT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS restore_count INT DEFAULT 0",

    # ===== ملخّص الزمن =====
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS subscription_started_at BIGINT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS subscription_expires_at BIGINT",
    "ALTER TABLE subscription_codes ADD COLUMN IF NOT EXISTS remaining_minutes BIGINT",

    # ===== فهارس الاشتراك =====
    "CREATE INDEX IF NOT EXISTS idx_sub_codes_install_uuid ON subscription_codes(install_uuid)",
    "CREATE INDEX IF NOT EXISTS idx_sub_codes_user_id ON subscription_codes(bound_user_id)",
    "CREATE INDEX IF NOT EXISTS idx_sub_codes_current_user_id ON subscription_codes(current_user_id)",
    "CREATE INDEX IF NOT EXISTS idx_sub_codes_public_ip ON subscription_codes(public_ip)",
    "CREATE INDEX IF NOT EXISTS idx_sub_codes_last_seen ON subscription_codes(last_seen DESC)",
    "CREATE INDEX IF NOT EXISTS idx_sub_codes_account_id ON subscription_codes(account_id)",
    "CREATE INDEX IF NOT EXISTS idx_sub_codes_recovery_hash ON subscription_codes(recovery_secret_hash)",
    "CREATE INDEX IF NOT EXISTS ix_sub_fullname ON subscription_codes(user_fullname) WHERE user_fullname IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_sub_account_status ON subscription_codes(account_id, account_status)",
]


# ═══════════════════════════════════════════════════════════
#  توسيع code_usage_logs
# ═══════════════════════════════════════════════════════════

_USAGE_LOG_COLUMN_MIGRATIONS = [
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS account_id VARCHAR(190)",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS event_type VARCHAR(48)",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS result VARCHAR(16)",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS device_model TEXT",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS network_type TEXT",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS duration_minutes BIGINT",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS remaining_minutes BIGINT",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS expires_at BIGINT",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS message TEXT",
    "ALTER TABLE code_usage_logs ADD COLUMN IF NOT EXISTS metadata_json TEXT",
    "CREATE INDEX IF NOT EXISTS idx_usage_account_time ON code_usage_logs(account_id, used_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_usage_type_time ON code_usage_logs(event_type, used_at DESC)",
    "ALTER TABLE code_usage_logs ALTER COLUMN code DROP NOT NULL",
]


# ═══════════════════════════════════════════════════════════
#  جدول جهات الاتصال (لإعادة دعم التصدير)
# ═══════════════════════════════════════════════════════════

_CONTACTS_MIGRATIONS = [
    """
    CREATE TABLE IF NOT EXISTS contacts (
        id SERIAL PRIMARY KEY,
        device_id VARCHAR NOT NULL,
        account_id VARCHAR(190),
        name VARCHAR(120),
        phone VARCHAR(40),
        email VARCHAR(120),
        notes TEXT,
        extra_json TEXT,
        saved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_contacts_device ON contacts(device_id)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_account ON contacts(account_id)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_phone ON contacts(phone)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_device_saved ON contacts(device_id, saved_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_account_saved ON contacts(account_id, saved_at DESC)",
]


# ═══════════════════════════════════════════════════════════
#  ترحيل بيانات قديمة
# ═══════════════════════════════════════════════════════════

_DATA_BACKFILL_MIGRATIONS = [
    """
    UPDATE subscription_codes
    SET current_user_id = bound_user_id
    WHERE current_user_id IS NULL AND bound_user_id IS NOT NULL
    """,
    """
    UPDATE subscription_codes
    SET account_id = bound_user_id
    WHERE account_id IS NULL AND bound_user_id IS NOT NULL
    """,
    """
    UPDATE subscription_codes
    SET account_type = 'pending'
    WHERE account_type IS NULL
    """,
    """
    UPDATE subscription_codes
    SET account_status = 'active'
    WHERE account_status IS NULL
    """,
    """
    UPDATE subscription_codes
    SET restore_count = 0
    WHERE restore_count IS NULL
    """,
    """
    UPDATE subscription_codes
    SET subscription_expires_at = expires_at
    WHERE subscription_expires_at IS NULL AND expires_at IS NOT NULL
    """,
    """
    UPDATE subscription_codes
    SET subscription_started_at = activated_at
    WHERE subscription_started_at IS NULL AND activated_at IS NOT NULL
    """,
]


# ═══════════════════════════════════════════════════════════
#  دوال التنفيذ
# ═══════════════════════════════════════════════════════════

def _ensure_subscription_columns() -> bool:
    if engine is None:
        return False
    try:
        with engine.connect() as conn:
            for stmt in _SUBSCRIPTION_COLUMN_MIGRATIONS:
                conn.execute(text(stmt))
            conn.commit()
        logger.info("✅ تم التحقق من أعمدة الاشتراك والحساب")
        return True
    except Exception as e:
        logger.error(f"❌ فشل إضافة أعمدة subscription_codes: {e}")
        return False


def _ensure_usage_log_columns() -> bool:
    if engine is None:
        return False
    try:
        with engine.connect() as conn:
            exists = conn.execute(
                text("SELECT to_regclass('code_usage_logs')")
            ).scalar()
            if not exists:
                logger.warning("⚠️ جدول code_usage_logs غير موجود — تخطّي توسيعه")
                return True
            for stmt in _USAGE_LOG_COLUMN_MIGRATIONS:
                try:
                    conn.execute(text(stmt))
                except Exception as inner:
                    logger.warning(f"⚠️ تخطّي: {inner}")
            conn.commit()
        logger.info("✅ تم التحقق من أعمدة سجل الأحداث")
        return True
    except Exception as e:
        logger.error(f"❌ فشل إضافة أعمدة code_usage_logs: {e}")
        return False


def _ensure_contacts_table() -> bool:
    if engine is None:
        return False
    try:
        with engine.connect() as conn:
            for stmt in _CONTACTS_MIGRATIONS:
                conn.execute(text(stmt))
            conn.commit()
        logger.info("✅ تم التحقق من جدول contacts")
        return True
    except Exception as e:
        logger.error(f"❌ فشل إنشاء جدول contacts: {e}")
        return False


def _backfill_data() -> bool:
    if engine is None:
        return False
    try:
        with engine.connect() as conn:
            for stmt in _DATA_BACKFILL_MIGRATIONS:
                try:
                    conn.execute(text(stmt))
                except Exception as inner:
                    logger.warning(f"⚠️ تخطّي backfill: {inner}")
            conn.commit()
        logger.info("✅ تم ترحيل البيانات القديمة")
        return True
    except Exception as e:
        logger.error(f"❌ فشل ترحيل البيانات: {e}")
        return False


# ═══════════════════════════════════════════════════════════
#  الفحص والتهيئة
# ═══════════════════════════════════════════════════════════

def check_db_connection() -> tuple[bool, str]:
    if engine is None:
        return False, "لم يتم إعداد DATABASE_URL"
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, ""
    except OperationalError as e:
        return False, f"تعذّر الاتصال بقاعدة البيانات: {e.orig}"
    except SQLAlchemyError as e:
        return False, f"خطأ في قاعدة البيانات: {str(e)}"
    except Exception as e:
        return False, f"خطأ غير متوقع: {str(e)}"


def init_db(max_retries: int = 10, delay: int = 3) -> bool:
    """مهم في Docker/Render: ننتظر حتى تجهز قاعدة البيانات."""
    if engine is None:
        logger.error("❌ لا يمكن تهيئة قاعدة البيانات: engine غير موجود")
        return False

    for attempt in range(1, max_retries + 1):
        ok, err = check_db_connection()
        if ok:
            try:
                from . import models  # noqa
                Base.metadata.create_all(bind=engine)
                logger.info("✅ تم الاتصال بقاعدة البيانات وإنشاء الجداول")

                _ensure_subscription_columns()
                _ensure_usage_log_columns()
                _ensure_contacts_table()
                _backfill_data()

                return True
            except Exception as e:
                logger.error(f"❌ فشل إنشاء الجداول: {e}")
                return False
        else:
            logger.warning(f"⚠️ محاولة {attempt}/{max_retries} فشلت: {err}")
            if attempt < max_retries:
                time.sleep(delay)

    logger.error("❌ تعذّر الاتصال بقاعدة البيانات بعد كل المحاولات")
    return False


def get_db():
    from fastapi import HTTPException, status

    if SessionLocal is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="قاعدة البيانات غير متاحة: لم يتم إعداد الاتصال.",
        )
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    except (OperationalError, SQLAlchemyError) as e:
        db.close()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"تعذّر الاتصال بقاعدة البيانات: {e.__class__.__name__}",
        )
    try:
        yield db
    finally:
        db.close()
