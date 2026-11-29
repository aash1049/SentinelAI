from app.core.celery_app import celery_app
from app.core.database import SessionLocal
from app.models.incident import Incident


@celery_app.task(name="sentinelai.analyze_incident")
def analyze_incident_task(incident_id: int):
    db = SessionLocal()

    try:
        incident = db.query(Incident).filter(
            Incident.id == incident_id
        ).first()

        if incident is None:
            return {
                "status": "not_found",
                "incident_id": incident_id,
                "message": "Incident does not exist",
            }

        analysis = {
            "incident_id": incident.id,
            "title": incident.title,
            "severity": incident.severity,
            "assessment": (
                f"Incident '{incident.title}' has "
                f"{incident.severity} severity. "
                "Further investigation is recommended."
            ),
        }

        return {
            "status": "completed",
            "analysis": analysis,
        }

    finally:
        db.close()
