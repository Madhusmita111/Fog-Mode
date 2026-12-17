# Fog Mode

**Uncertainty-aware, event-driven railway connection protection** built for **AWS WinterHack**.

> **Design Principle:** Never turn a stale, missing, or contradictory train update into a confident `SAFE` result.

---

## Architecture

- **Frontend (`frontend/`)**: React + TypeScript + Vite dashboard (ready for **AWS Amplify**).
- **API (`backend/fog_mode/api/app.py`)**: FastAPI wrapped with `Mangum` for **API Gateway + AWS Lambda** (and local `uvicorn`).
- **Risk Engine (`backend/fog_mode/risk_engine.py`, `quality.py`, `transfer.py`)**:
  - Origin-date midnight rollover (`travel_date - day_offset`).
  - Decomposed transfer-time estimator (platform walk, queues, cross-station travel, security, safety margin).
  - 5-layer reliability gate (`HEALTHY`, `STALE`, `DEGRADED`, `BLIND`).
  - Seeded Monte Carlo simulation (`P(miss)`, slack `p10 / p50 / p90`, decision deadline, hysteresis state machine, and verified alternative train recommendations).
- **Event-Driven AWS Pipeline (`backend/fog_mode/lambdas/`)**:
  - **EventBridge** (1-min tick) → `TickLambda` → **SQS** (`fogmode-poll-queue`) → `PollerLambda` (**RailRadar** primary → **RailCore** fallback).
  - **DynamoDB** (`TrainRuns`, `Observations`, `Journeys` w/ GSIs, `AlertOutbox`, `PredictionLog`).
  - **DynamoDB Streams** → `FanoutLambda` → **SQS** (`fogmode-risk-queue`) → `RiskEngineLambda` → atomic `TransactWriteItems` (`Journeys` + `AlertOutbox`).
  - `DispatcherLambda` → **Amazon SNS** (`fogmode-alerts`) with deduplication and 15-minute non-critical cooldown.

---

## 1. Run Unit & Property Tests (No Docker Needed)

```powershell
$env:PYTHONPATH = "e:\FogMode\backend"
e:\FogMode\backend\.venv\Scripts\python.exe -m pytest e:\FogMode\backend\tests -v
```

---

## 2. Run Locally with LocalStack (Docker)

1. Copy `.env.example` to `.env` and fill in your `RAILRADAR_API_KEY` / `RAILCORE_API_KEY` (leave `PROVIDER_MODE=replay` or set `hybrid` when testing live trains).
2. Start **Docker Desktop**, then spin up LocalStack:
   ```powershell
   docker compose -f infra/docker-compose.yml up -d
   ```
3. Bootstrap DynamoDB tables, SQS queues + DLQs, S3, and the SNS alert topic, and run the LocalStack end-to-end verification:
   ```powershell
   $env:PYTHONPATH = "e:\FogMode;e:\FogMode\backend"
   e:\FogMode\backend\.venv\Scripts\python.exe infra/localstack/verify_localstack.py
   ```
4. Start the FastAPI backend and React UI:
   ```powershell
   # Terminal 1 (Backend API talking to LocalStack)
   $env:PYTHONPATH = "e:\FogMode\backend"
   e:\FogMode\backend\.venv\Scripts\python.exe -m uvicorn fog_mode.api.app:app --reload --port 8000

   # Terminal 2 (React Dashboard)
   cd frontend
   npm.cmd run dev
   ```

---

## 3. Ship to AWS

Once verified on LocalStack:

1. **Backend (Lambda, API Gateway, DynamoDB, SQS, EventBridge, SNS)**:
   ```powershell
   cd infra/cdk
   pip install -r requirements.txt
   cdk bootstrap
   cdk deploy
   ```
2. **Frontend (AWS Amplify)**:
   - Connect `frontend/` in AWS Amplify Hosting (or deploy `frontend/dist` after `npm.cmd run build`), setting `VITE_API_BASE_URL` to the `FogModeStack.ApiUrl` output from `cdk deploy`.
