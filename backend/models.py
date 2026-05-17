import uuid
from datetime import datetime
from sqlalchemy import Column, String, Integer, DateTime, Text, JSON

from database import Base


def _uuid():
    return str(uuid.uuid4())


class Business(Base):
    __tablename__ = "businesses"

    id = Column(String, primary_key=True, default=_uuid)
    name = Column(String, nullable=False, default="Груминг Белки")
    niche = Column(String, default="grooming")          # grooming/beauty/tutor/barber
    work_start = Column(String, default="09:00")
    work_end = Column(String, default="20:00")
    slot_minutes = Column(Integer, default=30)
    days_off = Column(JSON, default=list)               # ["вс"]
    created_at = Column(DateTime, default=datetime.utcnow)


class Service(Base):
    __tablename__ = "services"

    id = Column(String, primary_key=True, default=_uuid)
    business_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    price = Column(Integer, nullable=False)
    duration_min = Column(Integer, nullable=False)
    category = Column(String, default="")


class Client(Base):
    __tablename__ = "clients"

    id = Column(String, primary_key=True, default=_uuid)
    business_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    phone = Column(String, default="")
    notes = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class Appointment(Base):
    __tablename__ = "appointments"

    id = Column(String, primary_key=True, default=_uuid)
    business_id = Column(String, nullable=False)
    client_id = Column(String, nullable=False)
    service_id = Column(String, nullable=False)
    datetime_slot = Column(DateTime, nullable=False)
    status = Column(String, default="pending")          # pending/confirmed/done/cancelled
    extra_data = Column(JSON, default=dict)             # {pet_name, breed, ...}
    created_via = Column(String, default="alice")       # alice/manual/web
    notes = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
