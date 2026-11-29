import logging
import time
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

# Save application logs in the folder monitored by Grafana Alloy.
LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("demo-service")
logger.setLevel(logging.INFO)
logger.propagate = False

# Prevent duplicate handlers when the application reloads.
for handler in logger.handlers[:]:
    handler.close()
    logger.removeHandler(handler)

formatter = logging.Formatter(
    "%(asctime)s - %(levelname)s - %(message)s"
)

file_handler = logging.FileHandler(
    LOG_DIR / "sample-app.log",
    encoding="utf-8",
)
file_handler.setFormatter(formatter)

console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)

logger.addHandler(file_handler)
logger.addHandler(console_handler)

app = FastAPI(
    title="SentinelAI Demo Shopping Service",
    description="Sample application monitored by SentinelAI",
    version="1.0.0",
)

REQUEST_COUNT = Counter(
    "demo_requests_total",
    "Total number of requests",
    ["endpoint", "method"],
)

ERROR_COUNT = Counter(
    "demo_errors_total",
    "Total number of application errors",
)

REQUEST_LATENCY = Histogram(
    "demo_request_duration_seconds",
    "Request processing time in seconds",
    ["endpoint"],
)


@app.middleware("http")
async def monitor_requests(request, call_next):
    start_time = time.time()
    endpoint = request.url.path

    if endpoint == "/metrics":
        return await call_next(request)

    error_counted = False

    try:
        response = await call_next(request)

    except Exception:
        duration = time.time() - start_time
        ERROR_COUNT.inc()
        error_counted = True

        logger.exception(
            "Application error: %s - Duration: %.4f seconds",
            endpoint,
            duration,
        )

        response = JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    duration = time.time() - start_time

    REQUEST_COUNT.labels(
        endpoint=endpoint,
        method=request.method,
    ).inc()

    REQUEST_LATENCY.labels(endpoint=endpoint).observe(duration)

    if response.status_code >= 500 and not error_counted:
        ERROR_COUNT.inc()

    logger.info(
        "%s %s - Status: %s - Duration: %.4f seconds",
        request.method,
        endpoint,
        response.status_code,
        duration,
    )

    return response


@app.get("/")
def home():
    return {
        "service": "SentinelAI Demo Shopping Service",
        "status": "running",
    }


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/products")
def products():
    return {
        "products": [
            {"id": 1, "name": "Laptop", "price": 55000},
            {"id": 2, "name": "Headphones", "price": 2000},
            {"id": 3, "name": "Keyboard", "price": 1500},
        ]
    }


@app.get("/simulate/slow")
def simulate_slow():
    logger.warning("Simulating slow application response")
    time.sleep(3)

    return {
        "message": "Slow response simulation completed",
        "delay_seconds": 3,
    }


@app.get("/simulate/error")
def simulate_error():
    logger.error("Simulated application error")
    raise RuntimeError("Simulated demo service failure")


@app.get("/metrics")
def metrics():
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )
