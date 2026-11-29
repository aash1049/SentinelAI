from app.api.incidents import router as incident_router
from app.api.rca import router as rca_router
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from prometheus_fastapi_instrumentator import Instrumentator

from app.core.logging_config import setup_logging
from app.services.connection_health import check_database, check_redis

setup_logging()
logger = logging.getLogger("sentinelai")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("SentinelAI backend started successfully")
    yield
    logger.info("SentinelAI backend shutting down")


app = FastAPI(
    title="SentinelAI",
    description="AI-Powered Incident Response Copilot",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(incident_router)
app.include_router(rca_router)
@app.get("/")
async def home():
    return {
        "project": "SentinelAI",
        "message": "AI-Powered Incident Response Copilot",
        "status": "running",
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "sentinelai-backend",
    }


@app.get("/api/v1/status")
async def system_status():
    return {
        "project": "SentinelAI",
        "backend": "running",
        "version": "1.0.0",
        "message": "Backend is ready for integration",
    }


@app.get("/api/v1/health/dependencies")
async def dependency_health():
    database_ok = check_database()
    redis_ok = check_redis()

    return {
        "status": "healthy" if database_ok and redis_ok else "degraded",
        "dependencies": {
            "postgresql": "connected" if database_ok else "unavailable",
            "redis": "connected" if redis_ok else "unavailable",
        },
    }


Instrumentator().instrument(app).expose(app, endpoint="/metrics")
