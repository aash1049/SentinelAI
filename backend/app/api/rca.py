
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.incident import Incident
from app.models.rca_report import RCAReport
from app.services.rca_engine import generate_rca


router = APIRouter(
    prefix="/api/v1/incidents",
    tags=["Root Cause Analysis"],
)


@router.post("/{incident_id}/rca")
def create_rca_report(
    incident_id: int,
    db: Session = Depends(get_db),
):
    incident = (
        db.query(Incident)
        .filter(Incident.id == incident_id)
        .first()
    )

    if incident is None:
        raise HTTPException(
            status_code=404,
            detail="Incident not found",
        )

    try:
        analysis = generate_rca(incident)

        report = RCAReport(
            incident_id=incident.id,
            likely_cause=analysis["likely_cause"],
            evidence=analysis["evidence"],
            impact=analysis["impact"],
            recommendations=analysis["recommendations"],
            confidence=analysis["confidence"],
        )

        db.add(report)
        db.commit()
        db.refresh(report)

        return {
            "message": "RCA report generated successfully",
            "report": {
                "id": report.id,
                "incident_id": report.incident_id,
                "likely_cause": report.likely_cause,
                "evidence": report.evidence,
                "impact": report.impact,
                "recommendations": report.recommendations,
                "confidence": report.confidence,
                "created_at": report.created_at,
            },
        }

    except Exception:
        db.rollback()
        raise


@router.get("/{incident_id}/rca")
def get_latest_rca_report(
    incident_id: int,
    db: Session = Depends(get_db),
):
    incident = (
        db.query(Incident)
        .filter(Incident.id == incident_id)
        .first()
    )

    if incident is None:
        raise HTTPException(
            status_code=404,
            detail="Incident not found",
        )

    report = (
        db.query(RCAReport)
        .filter(RCAReport.incident_id == incident_id)
        .order_by(RCAReport.created_at.desc())
        .first()
    )

    if report is None:
        raise HTTPException(
            status_code=404,
            detail="No RCA report exists for this incident",
        )

    return {
        "id": report.id,
        "incident_id": report.incident_id,
        "likely_cause": report.likely_cause,
        "evidence": report.evidence,
        "impact": report.impact,
        "recommendations": report.recommendations,
        "confidence": report.confidence,
        "created_at": report.created_at,
    }
