from __future__ import annotations
from datetime import date
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

import crud
import models
import schemas
from alice import handle_alice_request
from database import Base, engine, get_db

# ── Bootstrap ──────────────────────────────────────────────
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Алиса Запись API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Ensure default business exists
def _ensure_business(db: Session):
    biz = db.get(models.Business, crud.BUSINESS_ID)
    if not biz:
        biz = models.Business(
            id=crud.BUSINESS_ID,
            name="Груминг Белки",
            niche="grooming",
            work_start="09:00",
            work_end="20:00",
            slot_minutes=30,
            days_off=["вс"],
        )
        db.add(biz)
        db.commit()

@app.on_event("startup")
def on_startup():
    db = next(get_db())
    _ensure_business(db)


# ── Alice Webhook ──────────────────────────────────────────

@app.post("/alice")
async def alice_webhook(request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    result = handle_alice_request(body, db)
    # Inject session info required by Yandex
    session = body.get("session", {})
    result["session"] = {
        "session_id": session.get("session_id", ""),
        "user_id": session.get("user", {}).get("user_id", ""),
        "message_id": session.get("message_id", 0),
    }
    return JSONResponse(result)


# ── Business ───────────────────────────────────────────────

@app.get("/api/business", response_model=schemas.BusinessOut)
def get_business(db: Session = Depends(get_db)):
    biz = crud.get_business(db)
    if not biz:
        raise HTTPException(404, "Business not found")
    return biz


@app.patch("/api/business", response_model=schemas.BusinessOut)
def update_business(data: schemas.BusinessUpdate, db: Session = Depends(get_db)):
    return crud.update_business(db, data)


# ── Services ───────────────────────────────────────────────

@app.get("/api/services", response_model=list[schemas.ServiceOut])
def list_services(db: Session = Depends(get_db)):
    return crud.get_services(db)


@app.post("/api/services", response_model=schemas.ServiceOut)
def create_service(data: schemas.ServiceCreate, db: Session = Depends(get_db)):
    return crud.create_service(db, data)


@app.delete("/api/services/{service_id}")
def delete_service(service_id: str, db: Session = Depends(get_db)):
    ok = crud.delete_service(db, service_id)
    if not ok:
        raise HTTPException(404, "Service not found")
    return {"ok": True}


# ── Clients ────────────────────────────────────────────────

@app.get("/api/clients", response_model=list[schemas.ClientOut])
def list_clients(db: Session = Depends(get_db)):
    return crud.get_clients(db)


# ── Appointments ───────────────────────────────────────────

@app.get("/api/appointments", response_model=list[schemas.AppointmentOut])
def list_appointments(
    target_date: Optional[str] = None,
    db: Session = Depends(get_db),
):
    d = date.fromisoformat(target_date) if target_date else None
    return crud.get_appointments(db, d)


@app.get("/api/appointments/{appt_id}", response_model=schemas.AppointmentOut)
def get_appointment(appt_id: str, db: Session = Depends(get_db)):
    appt = crud.get_appointment(db, appt_id)
    if not appt:
        raise HTTPException(404, "Appointment not found")
    return appt


@app.post("/api/appointments", response_model=schemas.AppointmentOut)
def create_appointment(data: schemas.AppointmentCreate, db: Session = Depends(get_db)):
    return crud.create_appointment(db, data)


@app.patch("/api/appointments/{appt_id}", response_model=schemas.AppointmentOut)
def update_appointment(
    appt_id: str,
    data: schemas.AppointmentUpdate,
    db: Session = Depends(get_db),
):
    appt = crud.update_appointment(db, appt_id, data)
    if not appt:
        raise HTTPException(404, "Appointment not found")
    return appt



@app.delete("/api/appointments/{appt_id}")
def delete_appointment(appt_id: str, db: Session = Depends(get_db)):
    ok = crud.delete_appointment(db, appt_id)
    if not ok:
        raise HTTPException(404, "Appointment not found")
    return {"ok": True}



# ── Free slots ─────────────────────────────────────────────

@app.get("/api/slots")
def get_free_slots(
    target_date: str,
    duration_min: int = 60,
    db: Session = Depends(get_db),
):
    d = date.fromisoformat(target_date)
    return {"slots": crud.get_free_slots(db, d, duration_min)}


# ── Dashboard ──────────────────────────────────────────────

@app.get("/api/dashboard", response_model=schemas.DashboardSummary)
def get_dashboard(
    target_date: Optional[str] = None,
    db: Session = Depends(get_db),
):
    d = date.fromisoformat(target_date) if target_date else date.today()
    return crud.get_dashboard(db, d)
