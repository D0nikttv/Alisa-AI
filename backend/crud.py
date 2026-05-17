from __future__ import annotations
from datetime import date, datetime, time, timedelta
from typing import Optional
import uuid

from sqlalchemy.orm import Session

import models
import schemas


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

BUSINESS_ID = "default-business"  # single-tenant MVP


def _enrich(appt: models.Appointment, db: Session) -> schemas.AppointmentOut:
    client = db.get(models.Client, appt.client_id)
    service = db.get(models.Service, appt.service_id)
    out = schemas.AppointmentOut.model_validate(appt)
    out.client_name = client.name if client else "—"
    out.service_name = service.name if service else "—"
    out.service_price = service.price if service else None
    out.service_duration = service.duration_min if service else None
    return out


# ─────────────────────────────────────────────
# Business
# ─────────────────────────────────────────────

def get_business(db: Session) -> Optional[models.Business]:
    return db.query(models.Business).filter_by(id=BUSINESS_ID).first()


def update_business(db: Session, data: schemas.BusinessUpdate) -> models.Business:
    biz = get_business(db)
    for field, value in data.model_dump(exclude_none=True).items():
        setattr(biz, field, value)
    db.commit()
    db.refresh(biz)
    return biz


# ─────────────────────────────────────────────
# Services
# ─────────────────────────────────────────────

def get_services(db: Session) -> list[models.Service]:
    return db.query(models.Service).filter_by(business_id=BUSINESS_ID).all()


def create_service(db: Session, data: schemas.ServiceCreate) -> models.Service:
    svc = models.Service(
        id=str(uuid.uuid4()),
        business_id=BUSINESS_ID,
        **data.model_dump(),
    )
    db.add(svc)
    db.commit()
    db.refresh(svc)
    return svc


def delete_service(db: Session, service_id: str) -> bool:
    svc = db.get(models.Service, service_id)
    if not svc or svc.business_id != BUSINESS_ID:
        return False
    db.delete(svc)
    db.commit()
    return True


# ─────────────────────────────────────────────
# Clients
# ─────────────────────────────────────────────

def get_clients(db: Session) -> list[schemas.ClientOut]:
    clients = db.query(models.Client).filter_by(business_id=BUSINESS_ID).all()
    result = []
    for c in clients:
        count = db.query(models.Appointment).filter_by(client_id=c.id).count()
        out = schemas.ClientOut.model_validate(c)
        out.appointment_count = count
        result.append(out)
    return result


def get_or_create_client(db: Session, name: str, phone: str = "") -> models.Client:
    name = name.strip()
    client = (
        db.query(models.Client)
        .filter_by(business_id=BUSINESS_ID)
        .filter(models.Client.name.ilike(name))
        .first()
    )
    if client:
        return client
    client = models.Client(
        id=str(uuid.uuid4()),
        business_id=BUSINESS_ID,
        name=name,
        phone=phone,
    )
    db.add(client)
    db.commit()
    db.refresh(client)
    return client


def find_client_by_name(db: Session, name: str) -> Optional[models.Client]:
    return (
        db.query(models.Client)
        .filter_by(business_id=BUSINESS_ID)
        .filter(models.Client.name.ilike(f"%{name.strip()}%"))
        .first()
    )


# ─────────────────────────────────────────────
# Appointments
# ─────────────────────────────────────────────

def get_appointments(db: Session, target_date: Optional[date] = None) -> list[schemas.AppointmentOut]:
    q = db.query(models.Appointment).filter_by(business_id=BUSINESS_ID)
    if target_date:
        start = datetime.combine(target_date, time.min)
        end = datetime.combine(target_date, time.max)
        q = q.filter(models.Appointment.datetime_slot.between(start, end))
    q = q.order_by(models.Appointment.datetime_slot)
    return [_enrich(a, db) for a in q.all()]


def get_appointment(db: Session, appt_id: str) -> Optional[schemas.AppointmentOut]:
    a = db.get(models.Appointment, appt_id)
    if not a or a.business_id != BUSINESS_ID:
        return None
    return _enrich(a, db)


def create_appointment(db: Session, data: schemas.AppointmentCreate) -> schemas.AppointmentOut:
    client = get_or_create_client(db, data.client_name, data.client_phone)
    appt = models.Appointment(
        id=str(uuid.uuid4()),
        business_id=BUSINESS_ID,
        client_id=client.id,
        service_id=data.service_id,
        datetime_slot=data.datetime_slot,
        extra_data=data.extra_data,
        notes=data.notes,
        created_via=data.created_via,
        status="confirmed",
    )
    db.add(appt)
    db.commit()
    db.refresh(appt)
    return _enrich(appt, db)


def update_appointment(db: Session, appt_id: str, data: schemas.AppointmentUpdate) -> Optional[schemas.AppointmentOut]:
    appt = db.get(models.Appointment, appt_id)
    if not appt or appt.business_id != BUSINESS_ID:
        return None
    for field, value in data.model_dump(exclude_none=True).items():
        setattr(appt, field, value)
    db.commit()
    db.refresh(appt)
    return _enrich(appt, db)


def cancel_appointment(db: Session, appt_id: str) -> bool:
    appt = db.get(models.Appointment, appt_id)
    if not appt or appt.business_id != BUSINESS_ID:
        return False
    appt.status = "cancelled"
    db.commit()
    return True


def delete_appointment(db: Session, appt_id: str) -> bool:
    """Физически удаляет запись из БД (только для владельца)."""
    appt = db.get(models.Appointment, appt_id)
    if not appt or appt.business_id != BUSINESS_ID:
        return False
    db.delete(appt)
    db.commit()
    return True


def find_latest_appointment_by_client(db: Session, client_id: str) -> Optional[models.Appointment]:
    return (
        db.query(models.Appointment)
        .filter_by(business_id=BUSINESS_ID, client_id=client_id)
        .filter(models.Appointment.status.in_(["pending", "confirmed"]))
        .order_by(models.Appointment.datetime_slot)
        .first()
    )


# ─────────────────────────────────────────────
# Slots
# ─────────────────────────────────────────────

def get_free_slots(db: Session, target_date: date, duration_min: int = 60) -> list[str]:
    biz = get_business(db)
    if not biz:
        return []

    day_names = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
    day_off_list = biz.days_off or []
    if day_names[target_date.weekday()] in day_off_list:
        return []

    ws_h, ws_m = map(int, biz.work_start.split(":"))
    we_h, we_m = map(int, biz.work_end.split(":"))
    work_start = datetime.combine(target_date, time(ws_h, ws_m))
    work_end = datetime.combine(target_date, time(we_h, we_m))

    slot_step = timedelta(minutes=biz.slot_minutes)
    all_slots: list[datetime] = []
    current = work_start
    while current + timedelta(minutes=duration_min) <= work_end:
        all_slots.append(current)
        current += slot_step

    booked = (
        db.query(models.Appointment)
        .filter_by(business_id=BUSINESS_ID)
        .filter(models.Appointment.status.notin_(["cancelled"]))
        .filter(
            models.Appointment.datetime_slot >= datetime.combine(target_date, time.min),
            models.Appointment.datetime_slot <= datetime.combine(target_date, time.max),
        )
        .all()
    )

    busy_intervals: list[tuple[datetime, datetime]] = []
    for a in booked:
        svc = db.get(models.Service, a.service_id)
        dur = svc.duration_min if svc else 60
        busy_intervals.append((a.datetime_slot, a.datetime_slot + timedelta(minutes=dur)))

    free: list[str] = []
    for slot in all_slots:
        slot_end = slot + timedelta(minutes=duration_min)
        overlap = any(
            not (slot_end <= b_start or slot >= b_end)
            for b_start, b_end in busy_intervals
        )
        if not overlap:
            free.append(slot.strftime("%H:%M"))
    return free


# ─────────────────────────────────────────────
# Dashboard
# ─────────────────────────────────────────────

def get_dashboard(db: Session, target_date: date) -> schemas.DashboardSummary:
    """
    Возвращает сводку за target_date.

    ИСПРАВЛЕНИЕ: next_appointment теперь ищет ближайшую запись по ВСЕМ
    будущим датам, а не только в пределах target_date.
    Это решает проблему «следующей записи», когда все сегодняшние записи
    уже прошли, а завтра есть записи.
    """
    appts = get_appointments(db, target_date)
    active = [a for a in appts if a.status != "cancelled"]
    revenue = sum((a.service_price or 0) for a in active)
    confirmed = len([a for a in active if a.status == "confirmed"])
    free_slots = get_free_slots(db, target_date, 60)

    # ── Ближайшая запись — ищем по ВСЕМ будущим записям ──────────────────
    now = datetime.now()
    next_raw = (
        db.query(models.Appointment)
        .filter_by(business_id=BUSINESS_ID)
        .filter(models.Appointment.status.in_(["pending", "confirmed"]))
        .filter(models.Appointment.datetime_slot >= now)
        .order_by(models.Appointment.datetime_slot)
        .first()
    )
    next_appt = _enrich(next_raw, db) if next_raw else None

    return schemas.DashboardSummary(
        date=target_date.isoformat(),
        total_appointments=len(active),
        confirmed_appointments=confirmed,
        expected_revenue=revenue,
        free_slots=free_slots,
        next_appointment=next_appt,
        appointments=appts,
    )
