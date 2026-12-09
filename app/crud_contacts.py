from sqlalchemy.orm import Session
from sqlalchemy import text
from datetime import datetime
from . import models, schemas


def get_contacts_for_device(db: Session, device_id: str, limit: int = 5000):
    """كل جهات الاتصال لجهاز معيّن."""
    rows = (
        db.query(models.Contact)
        .filter(models.Contact.device_id == device_id)
        .order_by(models.Contact.saved_at.desc())
        .limit(limit)
        .all()
    )
    return [_serialize(r) for r in rows]


def get_contact(db: Session, device_id: str, contact_id: int):
    return (
        db.query(models.Contact)
        .filter(
            models.Contact.device_id == device_id,
            models.Contact.id == contact_id,
        )
        .first()
    )


def add_contact(db: Session, device_id: str, c: schemas.ContactCreate):
    obj = models.Contact(
        device_id=device_id,
        name=c.name,
        phone=c.phone,
        email=c.email,
        notes=c.notes,
        saved_at=datetime.utcnow(),
    )
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def bulk_add_contacts(db: Session, device_id: str, items: list):
    """رفع دفعة جهات اتصال. يعيد عدد المُضاف."""
    added = 0
    for c in items:
        db.add(models.Contact(
            device_id=device_id,
            name=c.get("name"),
            phone=c.get("phone"),
            email=c.get("email"),
            notes=c.get("notes"),
            saved_at=datetime.utcnow(),
        ))
        added += 1
    db.commit()
    return added


def delete_contact(db: Session, device_id: str, contact_id: int):
    obj = get_contact(db, device_id, contact_id)
    if not obj:
        return False
    db.delete(obj)
    db.commit()
    return True


def _serialize(c: models.Contact) -> dict:
    return {
        "id": c.id,
        "device_id": c.device_id,
        "name": c.name,
        "phone": c.phone,
        "email": c.email,
        "notes": c.notes,
        "saved_at": c.saved_at.isoformat() if c.saved_at else None,
    }
