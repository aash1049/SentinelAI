# SentinelAI

**An AI-Powered Incident Detection, Root Cause Analysis and Response System**

SentinelAI is a project designed to monitor applications, detect abnormal behaviour, create incidents, and investigate possible root causes using application logs and monitoring metrics.

## Features

- Application monitoring using Prometheus
- Metrics dashboards using Grafana
- Centralized logging using Loki and Grafana Alloy
- Machine-learning anomaly detection using Scikit-learn
- Automated incident creation using FastAPI
- PostgreSQL database for incident records
- Redis and Celery for background tasks
- Rule-based root cause analysis

## Technology Stack

- Python and FastAPI
- PostgreSQL and SQLAlchemy
- Redis and Celery
- Scikit-learn
- Prometheus and Grafana
- Loki and Grafana Alloy
- Docker Compose

## Project Structure

- backend/ - FastAPI backend
- ml-engine/ - Machine-learning engine
- sample-app/ - Application for monitoring
- monitoring/ - Prometheus configuration
- logging/ - Loki and Alloy configuration

## Setup

1. Clone the repository:

   git clone https://github.com/aash1049/SentinelAI.git

2. Enter the project:

   cd SentinelAI

3. Create your environment file:

   cp .env.example .env

4. Edit .env with your local database credentials.

5. Start Docker services:

   docker compose up -d

6. Install backend dependencies:

   cd backend
   python3 -m venv ../.venv
   source ../.venv/bin/activate
   pip install -r requirements.txt

7. Start the backend:

   uvicorn app.main:app --reload

API documentation: http://localhost:8000/docs

## Project Status

Currently under active development.

## Security

Never upload .env files, passwords, or access tokens to GitHub.

## Author

Aashritha

GitHub: https://github.com/aash1049
