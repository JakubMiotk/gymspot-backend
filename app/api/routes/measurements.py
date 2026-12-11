from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from app.core.deps import get_current_person, get_current_user
from app.db.session import get_db
from app.models.person import Person
from app.models.user import User
from app.schemas.measurement import MeasurementCreate, MeasurementOut
from app.services.measurement_service import (
    create_measurement,
    get_measurement,
    get_person_measurements,
    update_measurement,
    delete_measurement,
    get_unassigned_measurements
)

router = APIRouter(tags=["measurements"])

# Utworzenie nowego pomiaru
@router.post("/", response_model=MeasurementOut)
def create_new_measurement(
    measurement: MeasurementCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    current_person: Person = Depends(get_current_person)):
    person_id = measurement.person_id if current_user.role == "trainer" else current_person.id
    measurement_data = measurement.model_copy(update={"person_id": person_id})
    return create_measurement(db, measurement_data)

@router.get("/unassigned", response_model=List[MeasurementOut])
def read_unassigned_measurements(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)):
    if current_user.role != "trainer":
        raise HTTPException(status_code=403, detail="Brak uprawnień")
    return get_unassigned_measurements(db)

@router.post("/{measurement_id}/assign/{person_id}", response_model=MeasurementOut)
def assign_measurement_person(
    measurement_id: int,
    person_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "trainer":
        raise HTTPException(status_code=403, detail="Brak uprawnień")

    measurement = get_measurement(db, measurement_id)
    if not measurement:
        raise HTTPException(status_code=404, detail="Nie znaleziono pomiaru")
    if measurement.person_id is not None:
        raise HTTPException(status_code=409, detail="Pomiar jest już przypisany")

    person = db.query(Person).filter(Person.id == person_id).first()
    if not person:
        raise HTTPException(status_code=404, detail="Nie znaleziono osoby")

    measurement.person_id = person_id
    db.commit()
    db.refresh(measurement)
    return measurement

# Pobranie wszystkich pomiarów dla użytkownika
@router.get("/person/{person_id}", response_model=List[MeasurementOut])
def read_measurements_for_person(
    person_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    current_person: Person = Depends(get_current_person)):
    requested_person_id = person_id if current_user.role == "trainer" else current_person.id
    return get_person_measurements(db, requested_person_id)

# Pobranie pomiaru po id
@router.get("/{measurement_id}", response_model=MeasurementOut)
def read_measurement(
    measurement_id: int,
    db: Session = Depends(get_db)):
    measurement = get_measurement(db, measurement_id)

    if not measurement:
        raise HTTPException(status_code=404, detail="Nie znaleziono pomiaru")

    return measurement

 # Aktualizacja pomiaru w bazie danych
@router.put("/{measurement_id}", response_model=MeasurementOut)
def edit_measurement(
    measurement_id: int,
    measurement_data: MeasurementCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    current_person: Person = Depends(get_current_person)):
    measurement = get_measurement(db, measurement_id)
    if not measurement:
        raise HTTPException(status_code=404, detail="Nie znaleziono pomiaru")
    if current_user.role != "trainer" and measurement.person_id != current_person.id:
        raise HTTPException(status_code=404, detail="Nie znaleziono pomiaru")
    measurement_payload = measurement_data.model_copy(update={"person_id": measurement.person_id})
    measurement = update_measurement(db, measurement_id, measurement_payload)

    if not measurement:
        raise HTTPException(status_code=404, detail="Nie znaleziono pomiaru")

    return measurement

 # Usunięcie pomiaru
@router.delete("/{measurement_id}")
def remove_measurement(
    measurement_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    current_person: Person = Depends(get_current_person)):
    measurement = get_measurement(db, measurement_id)
    if measurement is None or (current_user.role != "trainer" and measurement.person_id != current_person.id):
        raise HTTPException(status_code=404, detail="Nie znaleziono pomiaru")
    success = delete_measurement(db, measurement_id)

    if not success:
        raise HTTPException(status_code=404, detail="Nie znaleziono pomiaru")

    return {"msg": "Pomiar został usunięty"}
