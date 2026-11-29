
from app.core.celery_app import celery_app
from app.services.ml_detection import run_ml_detection
from app.core.database import SessionLocal
from app.models.incident import Incident

from datetime import datetime, timedelta, timezone


@celery_app.task(
    name="sentinelai.monitor_application",
    bind=True,
    max_retries=2,
    default_retry_delay=30,
)
def monitor_application(self):
    try:
        detection = run_ml_detection()
        metrics = detection["metrics"]
        prediction = detection["prediction"]

        if prediction["status"] != "ANOMALY":
            return {
                "status": "NORMAL",
                "message": "No anomaly detected.",
                "metrics": metrics,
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

        db = SessionLocal()

        try:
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
                    "message": "Existing open incident found.",
                }

            description = (
                "Automatic ML monitoring detected unusual application behaviour.\n"
                f"Anomaly score: {prediction['anomaly_score']}\n"
                f"Metrics: {metrics}"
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
                "incident_created": True,
                "incident_id": incident.id,
                "severity": severity,
                "anomaly_score": prediction["anomaly_score"],
            }

        finally:
            db.close()

    except Exception as error:
        raise self.retry(exc=error)
