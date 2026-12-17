🌫️ Fog Mode

Connection-risk prediction and alerting for multi-train journeys.

You're taking two trains and the first one is running late. Enter both legs of your trip and Fog Mode tells you whether your connection is safe, at risk, critical or likely missed, when you need to act, and which service you could take instead.

Built for AWS WinterHack.

Status: hackathon project, design-first. Sections marked (planned) describe the target design and may not be implemented yet. Update this file as features land.

Why Fog Mode?

Most apps say "your train is 25 minutes late." That is not what a passenger needs to know. They need to know:

Will I reach the transfer station before my next train leaves?
How long does the transfer really take, especially across stations (e.g. New Delhi → Anand Vihar)?
Is my next train also delayed?
When must I decide, and what is my backup?

Fog Mode treats this as a decision problem under uncertainty, not a delay display.

Key features
Probabilistic risk. Outputs P(miss) with a buffer interval and a confidence level, not a single number.
Cross-station transfers. Transfer time is modelled from components: platform exit, queues, inter-station travel, entry security and the walk to the next platform.
Feasibility check at setup. Tells you immediately if a connection is unsafe even when everything is on time.
Staleness-aware confidence. Old or missing updates widen uncertainty; the app never shows a false "Safe".
Decision deadlines. Alerts when the best action changes and time is running out, not at the first sign of delay.
Alert discipline. Hysteresis, deduplication, cooldowns and "all clear" messages to avoid panic and alert fatigue.
Alternatives. Next feasible services to your destination, with honest caveats about availability.
Fog-aware correlation. Corridor-wide delays shift all estimates together.
Replay simulator and calibration. Replay a recorded fog day through the real pipeline and measure prediction accuracy.
How the risk is calculated

The brief's formula is B = D2 − A1 − Tp. Every term is uncertain, so each becomes a distribution:

Slack S = (D2 − gate_buffer) − (A1 + T)
P(miss) = P(S < 0)       # estimated with 1,000–2,000 Monte Carlo samples
Term	Meaning
A1	Arrival of train 1: schedule + delay + expected route change + outer-signal wait + staleness noise
T	Transfer time: sum of component distributions
D2	Departure of train 2: max(scheduled, rake_ready) + delay₂
Status levels (with hysteresis)
State	Enter at P(miss)	Downgrade when
✅ SAFE	below 5%	re-enter below 3%
⚠️ AT_RISK	8% or more	below 5%
🟠 CRITICAL	30% or more	below 22%
🔴 LIKELY_MISSED	70% or more	below 60%

Override states: CANCELLED_T1, CANCELLED_T2, MISSED, CONNECTED, DEGRADED, INFEASIBLE.

These thresholds are illustrative and tunable, not railway rules.

Architecture
conditional write
raw payloads
Streams
receipts, feedback
Amplify web app / PWA
API Gateway + WAF
Journey API Lambda validate, resolve, feasibility
Query API Lambda status, history, alternatives
DynamoDB
EventBridge Scheduler per train run, adaptive
Poller Lambda RailRadar + fallback
Normalizer / Validator / Fusion
S3
Fan-out Lambda GSI: run → journeys
SQS + DLQ
Risk Engine Lambda Monte Carlo + state machine
AlertOutbox
Dispatcher Lambda
SNS / SES / Web Push
Passenger

Design principles

Fail loud, not silent. Degraded data means low confidence, never a false "Safe".
Train-centric, not user-centric. Each train run is polled once; the result fans out to every dependent journey.
Everything is a distribution with a timestamp.
Alert on decisions, not data.
Idempotent and replayable. Duplicate or out-of-order events cannot corrupt state.
UTC internally, IST at the edges. Trains are identified by origin date, not travel date.
AWS services
Service	Role
Amplify	Hosts the frontend
API Gateway + WAF	Public API, throttling, abuse protection
Lambda	Journey API, poller, fan-out, risk engine, dispatcher
DynamoDB	Timetable, train runs, journeys, caches, alert outbox, prediction log
EventBridge Scheduler	Adaptive per-train polling and time-driven re-evaluation
SQS (+ DLQ)	Buffers and batches risk evaluations
SNS / SES	Alert delivery (email first; SMS is future work)
S3	Raw payloads, replay datasets, calibration reports
CloudWatch	Metrics, alarms, dead-man's-switch heartbeat
Data model (summary)
Table	Key
Timetable	TRAIN#<no> / VERSION#<effective_from>
TrainRun	RUN#<no>#<origin_date>
Observation	RUN#… / OBS#<observed_at>#<source>
Journey	USER#<id> / J#<id> (GSI1: run → journeys, GSI2: next-eval bucket)
TransferCache	PAIR#<A>#<B>#<mode> / HOUR#<bucket>
StationProfile	STN#<code>
AlertOutbox	JOURNEY#… / ALERT#<seq>
PredictionLog	JOURNEY#… / T#<ts>

origin_date = travel_date_at_boarding_station − day_offset_of_boarding_stop

Adaptive polling
Time until relevant	Poll interval
more than 12 h	30 min
3 to 12 h	15 min
1 to 3 h	5 min
under 1 h	2 min
train 1 has arrived	stop train 1, keep polling train 2 until it departs

A run's interval is the minimum needed by any journey on it.

Edge cases handled

The full catalog is in the design report. Highlights:

Setup: impossible connections, wrong station order, train not running that day, midnight rollover, timetable revisions, same-city different-station transfers, separate tickets versus one PNR.
Train 1: cancelled, short-terminated, diverted, waiting at the outer signal, platform change, delay jumps or going backwards, long data silence.
Train 2: rescheduled, cancelled, late rake at an originating station, boarding mid-route.
Transfer: traffic or metro disruption, no metro at night, luggage or accessibility needs, security queue spikes, Google API failure.
System: duplicate or out-of-order events, schema changes, source outage, conflicting sources, hot trains, Lambda retries, scheduler failure, delivery failure, abuse, PII, cost control.
Alerts
Type	When
AT_RISK, CRITICAL, LIKELY_MISSED	State transition (with hysteresis)
RECOVERED	Back to safe
CANCELLATION, RESCHEDULE, PLATFORM_CHANGE	Immediately, bypassing cooldown
GO_NOW	Train 1 has arrived; step-by-step guidance
DEGRADED	Monitoring is unreliable
INFEASIBLE_AT_CREATION	Unsafe even on schedule

Rules: dedupe on state and material change, at most one non-critical alert per 15 minutes, critical alerts always get through, channel escalation without delivery receipt.

Example:

Connection at risk. Buffer about 7 to 14 min (confidence medium; last update 18 min ago). Leave by the nearest exit and take the metro. Backup: train 12345 at 11:20.

Repository structure (planned)
fog-mode/
├── README.md
├── docs/
│   └── design-report.md        # full design report
├── frontend/                   # Amplify web app / PWA
├── backend/
│   ├── api/                    # journey + query Lambdas
│   ├── ingestion/              # poller, normalizer, fusion
│   ├── risk_engine/            # Monte Carlo, state machine, alternatives
│   ├── alerts/                 # outbox dispatcher, templates
│   └── common/                 # models, time utils, config
├── infra/                      # IaC (AWS CDK or SAM)
├── data/
│   ├── station_profiles/       # per-station walk/queue estimates
│   └── replay/                 # recorded fog-day datasets
├── tests/
│   ├── unit/
│   ├── property/               # monotonicity, midnight, idempotency
│   └── fault_injection/
└── tools/
    └── calibration/            # reliability diagram, Brier score
Getting started (planned)
Prerequisites
AWS account and AWS CLI configured
Python 3.12+ and Node.js 20+
A RailRadar API key (confirm their terms and rate limits)
A Google Maps Platform key with the Routes API enabled
Setup
bash
git clone https://github.com/<your-org>/fog-mode.git
cd fog-mode

# backend
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt

# frontend
cd frontend && npm install && cd ..
Configuration

Copy .env.example to .env and fill in:

Variable	Purpose
RAILRADAR_API_KEY	Live train status
GOOGLE_ROUTES_API_KEY	Inter-station travel time
GOOGLE_DAILY_BUDGET	Cap on daily Routes API calls
ALERT_FROM_EMAIL	Verified SES sender
AWS_REGION	Deployment region
Deploy
bash
cd infra
# CDK:  cdk bootstrap && cdk deploy --all
# SAM:  sam build && sam deploy --guided
Run the replay simulator
bash
python -m tools.replay --dataset data/replay/fog_day_sample.json --speed 60

Replay feeds recorded updates through the same ingestion and risk pipeline, so the demo works without live data.

Testing
bash
pytest tests/unit
pytest tests/property        # more delay never lowers P(miss); midnight rollover; idempotency
pytest tests/fault_injection # dropped, duplicated, reordered events; schema change; source outage

Calibration: every prediction and its outcome is logged. tools/calibration produces a reliability diagram and Brier score.

Observability
Metrics: poll success rate, data freshness (p50, p95), evaluation latency, queue depth, DLQ count, alert delivery success, API spend, journeys per state.
Alarms: no polls in N minutes, stale data across many runs, non-empty DLQ, spend over budget.
Roadmap
[ ] Timetable and train-run model
[ ] RailRadar ingestion plus replay source
[ ] Monte Carlo risk engine
[ ] State machine with hysteresis
[ ] Setup feasibility check
[ ] Email alerts
[ ] Cross-station transfer model with cached Google data
[ ] Staleness-aware confidence and DEGRADED mode
[ ] Decision deadlines and alternatives list
[ ] Calibration dashboard
[ ] GO_NOW mode and fog-correlation factor
[ ] SMS (requires DLT registration in India)
[ ] Multi-leg journeys, learned station profiles, intercept routing
Limitations
Accuracy depends on the availability and quality of the train-status data source. Without live data this is a simulation.
Platform walking times start as hand-estimated values and improve with user feedback.
Alternative trains are suggestions only; seat availability is not guaranteed.
Thresholds are illustrative, not official railway rules.
Separate tickets carry no railway connection protection.
Privacy

Minimal data is stored: contact details for alerts (verified opt-in) and journey details. PNR numbers are not stored. Completed journeys expire via TTL.

Contributing
Fork the repo and create a branch.
Add or update tests.
Open a pull request describing the change.
Team

Add team names and roles here.

License

Add a license (for example MIT) before publishing.
