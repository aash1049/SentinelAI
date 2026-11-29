from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from celery.result import AsyncResult

from app.core.database import get_db
from app.core.celery_app import celery_app
from app.models.incident import Incident
from app.models.incident_schema import (
    IncidentCreate,
    IncidentUpdate,
    IncidentResponse,
)
from app.tasks.incident_tasks import analyze_incident_task


router = APIRouter(prefix="/api/v1/incidents", tags=["Incidents"])


# CREATE INCIDENT
@router.post("/", response_model=IncidentResponse, status_code=status.HTTP_201_CREATED)
def create_incident(data: IncidentCreate, db: Session = Depends(get_db)):
    incident = Incident(**data.model_dump())
    db.add(incident)
    db.commit()
    db.refresh(incident)
    return incident


# GET ALL INCIDENTS
@router.get("/", response_model=list[IncidentResponse])
def get_incidents(db: Session = Depends(get_db)):
    return db.query(Incident).order_by(Incident.id.desc()).all()


# TRIGGER BACKGROUND ANALYSIS
@router.post("/{incident_id}/analyze", status_code=status.HTTP_202_ACCEPTED)
def start_incident_analysis(
    incident_id: int,
    db: Session = Depends(get_db),
):
    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()

    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    task = analyze_incident_task.delay(incident_id)

    return {
        "message": "Incident analysis submitted successfully",
        "incident_id": incident_id,
        "task_id": task.id,
        "task_status": "PENDING",
    }


# CHECK BACKGROUND TASK STATUS
@router.get("/analysis-tasks/{task_id}")
def get_analysis_task_status(task_id: str):
    task_result = AsyncResult(task_id, app=celery_app)

    result = None

    if task_result.successful():
        result = task_result.result
    elif task_result.failed():
        result = str(task_result.result)

    return {
        "task_id": task_id,
        "task_status": task_result.state,
        "result": result,
    }


# GET SINGLE INCIDENT
@router.get("/{incident_id}", response_model=IncidentResponse)
def get_incident(incident_id: int, db: Session = Depends(get_db)):
    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()

    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    return incident


# UPDATE INCIDENT
@router.put("/{incident_id}", response_model=IncidentResponse)
def update_incident(
    incident_id: int,
    data: IncidentUpdate,
    db: Session = Depends(get_db),
):
    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()

    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    updates = data.model_dump(exclude_unset=True)

    for field, value in updates.items():
        setattr(incident, field, value)

    db.commit()
    db.refresh(incident)
    return incident


# DELETE INCIDENT
@router.delete("/{incident_id}")
def delete_incident(incident_id: int, db: Session = Depends(get_db)):
    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()

    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    db.delete(incident)
    db.commit()

    return {"message": "Incident deleted successfully"}


# LIVE ML ANOMALY DETECTION AND INCIDENT CREATION
from datetime import datetime, timedelta, timezone

from app.services.ml_detection import run_ml_detection


@router.post("/detect")
def detect_and_create_incident(db: Session = Depends(get_db)):
    try:
        detection = run_ml_detection()
    except Exception as error:
        raise HTTPException(
            status_code=503,
            detail=f"ML detection failed: {error}",
        )

    metrics = detection["metrics"]
    prediction = detection["prediction"]

    if prediction["status"] != "ANOMALY":
        return {
            "status": "NORMAL",
            "message": "No anomaly detected. No incident created.",
            "metrics": metrics,
            "anomaly_score": prediction["anomaly_score"],
        }

    # Assign severity based on observed metric thresholds.
    if (
        metrics["error_rate"] >= 0.20
        or metrics["avg_response_time"] >= 1.0
        or metrics["cpu_usage"] >= 80
    ):
        severity = "critical"
    elif (
        metrics["error_rate"] >= 0.10
        or metrics["avg_response_time"] >= 0.5
        or metrics["cpu_usage"] >= 60
    ):
        severity = "high"
    else:
        severity = "medium"

    # Avoid duplicate open ML incidents within 15 minutes.
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)

    existing = db.query(Incident).filter(
        Incident.source == "ml-anomaly-detector",
        Incident.title == "ML Anomaly Detected",
        Incident.status == "open",
        Incident.created_at >= cutoff,
    ).first()

    if existing:
        return {
            "status": "ANOMALY",
            "message": "An existing open ML incident was found.",
            "incident_id": existing.id,
            "incident_created": False,
            "metrics": metrics,
        }

    description = (
        "Isolation Forest detected unusual application behaviour.\n\n"
        f"Anomaly score: {prediction['anomaly_score']}\n"
        f"Request rate: {metrics['request_rate']:.4f} requests/sec\n"
        f"Average response time: {metrics['avg_response_time']:.4f} sec\n"
        f"Error rate: {metrics['error_rate']:.4f}\n"
        f"CPU usage: {metrics['cpu_usage']:.2f}%"
    )

    incident = Incident(
        title="ML Anomaly Detected",
        description=description,
        severity=severity,
        status="open",
        source="ml-anomaly-detector",
    )

    db.add(incident)
    db.commit()
    db.refresh(incident)

    return {
        "status": "ANOMALY",
        "message": "New incident created successfully.",
        "incident_created": True,
        "incident_id": incident.id,
        "severity": incident.severity,
        "metrics": metrics,
        "anomaly_score": prediction["anomaly_score"],
    }

@router.post("/test-detection")
def test_detection_and_create_incident(
    metrics: dict,
    db: Session = Depends(get_db),
):
    from app.services.ml_detection import detect_supplied_metrics

    try:
        prediction = detect_supplied_metrics(metrics)
    except Exception as error:
        raise HTTPException(
            status_code=400,
            detail=f"Test detection failed: {error}",
        )

    if prediction["status"] != "ANOMALY":
        return {
            "status": "NORMAL",
            "message": "No incident created.",
            "prediction": prediction,
        }

    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)

    existing = db.query(Incident).filter(
        Incident.source == "ml-anomaly-detector",
        Incident.title == "ML Anomaly Detected",
        Incident.status == "open",
        Incident.created_at >= cutoff,
    ).first()

    if existing:
        return {
            "status": "ANOMALY",
            "incident_created": False,
            "incident_id": existing.id,
            "message": "Existing open ML incident found.",
        }

    if (
        metrics["error_rate"] >= 0.20
        or metrics["avg_response_time"] >= 1.0
        or metrics["cpu_usage"] >= 80
    ):
        severity = "critical"
    elif (
        metrics["error_rate"] >= 0.10
        or metrics["avg_response_time"] >= 0.5
        or metrics["cpu_usage"] >= 60
    ):
        severity = "high"
    else:
        severity = "medium"

    incident = Incident(
        title="ML Anomaly Detected",
        description=(
            "Test anomaly detected by Isolation Forest.\n"
            f"Metrics: {metrics}\n"
            f"Anomaly score: {prediction['anomaly_score']}"
        ),
        severity=severity,
        status="open",
        source="ml-anomaly-detector",
    )

    db.add(incident)
    db.commit()
    db.refresh(incident)

    return {
        "status": "ANOMALY",
        "incident_created": True,
        "incident_id": incident.id,
        "severity": severity,
        "prediction": prediction,
    }
