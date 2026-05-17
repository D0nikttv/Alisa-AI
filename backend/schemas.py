from __future__ import annotations
from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel


# ── Business ──────────────────────────────────────────────
class BusinessOut(BaseModel):
    id: str
    name: str
    niche: str
    work_start: str
    work_end: str
    slot_minutes: int
    days_off: list[str]

    class Config:
        from_attributes = True


class BusinessUpdate(BaseModel):
    name: Optional[str] = None
    niche: Optional[str] = None
    work_start: Optional[str] = None
    work_end: Optional[str] = None
    slot_minutes: Optional[int] = None
    days_off: Optional[list[str]] = None


# ── Service ───────────────────────────────────────────────
class ServiceOut(BaseModel):
    id: str
    business_id: str
    name: str
    price: int
    duration_min: int
    category: str

    class Config:
        from_attributes = True


class ServiceCreate(BaseModel):
    name: str
    price: int
    duration_min: int
    category: str = ""


# ── Client ────────────────────────────────────────────────
class ClientOut(BaseModel):
    id: str
    business_id: str
    name: str
    phone: str
    notes: str
    created_at: datetime
    appointment_count: int = 0

    class Config:
        from_attributes = True


# ── Appointment ───────────────────────────────────────────
class AppointmentOut(BaseModel):
    id: str
    business_id: str
    client_id: str
    service_id: str
    datetime_slot: datetime
    status: str
    extra_data: dict[str, Any]
    created_via: str
    notes: str
    created_at: datetime
    # joined fields
    client_name: Optional[str] = None
    service_name: Optional[str] = None
    service_price: Optional[int] = None
    service_duration: Optional[int] = None

    class Config:
        from_attributes = True


class AppointmentCreate(BaseModel):
    client_name: str
    client_phone: str = ""
    service_id: str
    datetime_slot: datetime
    extra_data: dict[str, Any] = {}
    notes: str = ""
    created_via: str = "web"


class AppointmentUpdate(BaseModel):
    datetime_slot: Optional[datetime] = None
    status: Optional[str] = None
    notes: Optional[str] = None


# ── Dashboard ─────────────────────────────────────────────
class DashboardSummary(BaseModel):
    date: str
    total_appointments: int
    confirmed_appointments: int
    expected_revenue: int
    free_slots: list[str]
    next_appointment: Optional[AppointmentOut] = None
    appointments: list[AppointmentOut] = []
