import { useEffect, useState } from "react";
import { api } from "./api";
import type { AlertIntent, JourneyRecord, ReplayScenarioSummary } from "./types";

function badgeClass(val: string) {
  return `badge badge-${val}`;
}

function fmtTime(iso?: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function fmtDateTime(iso?: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function App() {
  const [mode, setMode] = useState<"replay" | "create">("replay");
  const [apiInfo, setApiInfo] = useState<string>("Connecting...");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [scenarios, setScenarios] = useState<ReplayScenarioSummary[]>([]);
  const [selectedScenario, setSelectedScenario] = useState<string>("creeping_delay");
  const [activeStep, setActiveStep] = useState<number>(0);

  const [journeys, setJourneys] = useState<JourneyRecord[]>([]);
  const [activeJourney, setActiveJourney] = useState<JourneyRecord | null>(null);
  const [alerts, setAlerts] = useState<AlertIntent[]>([]);

  const today = new Date().toISOString().slice(0, 10);
  const [form, setForm] = useState({
    train1_number: "12919",
    train1_boarding_station: "INDB",
    train1_boarding_date: today,
    interchange_station: "BINA",
    train2_number: "12138",
    train2_boarding_date: today,
    destination_station: "BPL",
    transfer_buffer_min: 10,
    safety_margin_min: 5,
    notify_on_watch: true,
    contact_email: "passenger@fogmode.demo",
    train1_scheduled_arrival_time: "",
    train2_scheduled_departure_time: "",
  });

  useEffect(() => {
    api
      .health()
      .then((h) => setApiInfo(`API v${h.version} (${h.env} · ${h.provider_mode})`))
      .catch(() => setApiInfo("API Offline — start FastAPI on :8000"));

    api
      .listScenarios()
      .then((s) => {
        setScenarios(s);
        if (s.length > 0) setSelectedScenario(s[0].scenario_id);
      })
      .catch((e: Error) => setError(e.message));

    api
      .listJourneys()
      .then((list) => {
        setJourneys(list);
        if (list.length > 0) setActiveJourney(list[0]);
      })
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    if (!activeJourney) return;
    api
      .journeyHistory(activeJourney.journey_id)
      .then((h) => setAlerts(h.alerts))
      .catch(() => setAlerts([]));
  }, [activeJourney?.journey_id, activeJourney?.updated_at]);

  async function runScenarioFrame(scenarioId: string, step: number, reuseJourneyId?: string) {
    setError(null);
    setLoading(true);
    try {
      const res = await api.runScenarioStep(scenarioId, step, reuseJourneyId);
      setActiveStep(step);
      setActiveJourney(res.journey);
      setAlerts(res.alerts);
      const list = await api.listJourneys();
      setJourneys(list);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to run replay step");
    } finally {
      setLoading(false);
    }
  }

  async function handleCreateJourney(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const created = await api.createJourney({
        user_id: "demo-user",
        train1_number: form.train1_number,
        train1_boarding_station: form.train1_boarding_station,
        train1_boarding_date: form.train1_boarding_date,
        interchange_station: form.interchange_station,
        train2_number: form.train2_number,
        train2_boarding_date: form.train2_boarding_date,
        destination_station: form.destination_station,
        transfer_buffer_min: Number(form.transfer_buffer_min),
        safety_margin_min: Number(form.safety_margin_min),
        notify_on_watch: form.notify_on_watch,
        contact_email: form.contact_email || null,
        train1_scheduled_arrival_time: form.train1_scheduled_arrival_time || null,
        train2_scheduled_departure_time: form.train2_scheduled_departure_time || null,
      });
      setActiveJourney(created);
      const list = await api.listJourneys();
      setJourneys(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create journey");
    } finally {
      setLoading(false);
    }
  }

  async function handleEvaluate(pollLive: boolean) {
    if (!activeJourney) return;
    setError(null);
    setLoading(true);
    try {
      const res = await api.evaluateJourney(activeJourney.journey_id, pollLive);
      setActiveJourney(res.journey);
      const h = await api.journeyHistory(res.journey.journey_id);
      setAlerts(h.alerts);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Evaluation failed");
    } finally {
      setLoading(false);
    }
  }

  const currentScenarioObj = scenarios.find((s) => s.scenario_id === selectedScenario);

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <h1>Fog Mode</h1>
          <p>Uncertainty-Aware Passenger Connection Protection · {apiInfo}</p>
        </div>
        <div className="tabs">
          <button
            className={`btn ${mode === "replay" ? "btn-primary" : ""}`}
            onClick={() => setMode("replay")}
          >
            Demo Replay Scenarios
          </button>
          <button
            className={`btn ${mode === "create" ? "btn-primary" : ""}`}
            onClick={() => setMode("create")}
          >
            + Register Two-Train Trip
          </button>
        </div>
      </header>

      {error && <div className="error-banner">{error}</div>}

      <div className="grid-main">
        <div className="card">
          {mode === "replay" ? (
            <>
              <h2>Demo & Reliability Scenarios</h2>
              <p style={{ color: "var(--muted)", fontSize: "0.85rem", marginTop: 0 }}>
                Prove Fog Mode handles patchy updates, RailRadar→RailCore fallback, provider
                conflicts, and deduplicated SNS alerts without faking Safe.
              </p>
              <label>
                Select Scenario
                <select
                  value={selectedScenario}
                  onChange={(e) => {
                    setSelectedScenario(e.target.value);
                    setActiveStep(0);
                  }}
                >
                  {scenarios.map((sc) => (
                    <option key={sc.scenario_id} value={sc.scenario_id}>
                      {sc.title}
                    </option>
                  ))}
                </select>
              </label>

              {currentScenarioObj && (
                <>
                  <p style={{ fontSize: "0.82rem", color: "var(--muted)", margin: "10px 0 4px" }}>
                    <strong>Route:</strong> {currentScenarioObj.route}
                  </p>
                  <p style={{ fontSize: "0.82rem", color: "var(--muted)", margin: "0 0 10px" }}>
                    {currentScenarioObj.description}
                  </p>

                  <div className="timeline-steps">
                    {currentScenarioObj.frames.map((fr) => {
                      const canReuse =
                        activeJourney &&
                        fr.step > 0 &&
                        activeJourney.user_id === "replay-demo" &&
                        activeJourney.train1_number === currentScenarioObj.route.split(" ")[0];
                      return (
                        <button
                          key={fr.step}
                          disabled={loading}
                          className={`step-btn ${
                            activeStep === fr.step && activeJourney ? "active" : ""
                          }`}
                          onClick={() =>
                            runScenarioFrame(
                              currentScenarioObj.scenario_id,
                              fr.step,
                              canReuse ? activeJourney?.journey_id : undefined
                            )
                          }
                        >
                          <div style={{ fontWeight: 600, fontSize: "0.86rem" }}>
                            Step {fr.step + 1}: {fr.label}
                          </div>
                          <div style={{ fontSize: "0.75rem", color: "var(--muted)", marginTop: 3 }}>
                            {fr.train1_unavailable
                              ? "Both providers unavailable"
                              : `Delay +${fr.train1_delay_min}m · Update age ${fr.train1_age_min}m`}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </>
              )}
            </>
          ) : (
            <>
              <h2>Register Two-Train Journey</h2>
              <form className="form-grid" onSubmit={handleCreateJourney}>
                <div className="form-row">
                  <label>
                    Train 1 No.
                    <input
                      value={form.train1_number}
                      onChange={(e) => setForm({ ...form, train1_number: e.target.value })}
                    />
                  </label>
                  <label>
                    Boarding Station
                    <input
                      value={form.train1_boarding_station}
                      onChange={(e) => setForm({ ...form, train1_boarding_station: e.target.value })}
                    />
                  </label>
                </div>
                <div className="form-row">
                  <label>
                    Leg 1 Date
                    <input
                      type="date"
                      value={form.train1_boarding_date}
                      onChange={(e) => setForm({ ...form, train1_boarding_date: e.target.value })}
                    />
                  </label>
                  <label>
                    Interchange Station
                    <input
                      value={form.interchange_station}
                      onChange={(e) => setForm({ ...form, interchange_station: e.target.value })}
                    />
                  </label>
                </div>

                <div className="form-row">
                  <label>
                    Train 2 No.
                    <input
                      value={form.train2_number}
                      onChange={(e) => setForm({ ...form, train2_number: e.target.value })}
                    />
                  </label>
                  <label>
                    Destination Station
                    <input
                      value={form.destination_station}
                      onChange={(e) => setForm({ ...form, destination_station: e.target.value })}
                    />
                  </label>
                </div>
                <div className="form-row">
                  <label>
                    Leg 2 Date
                    <input
                      type="date"
                      value={form.train2_boarding_date}
                      onChange={(e) => setForm({ ...form, train2_boarding_date: e.target.value })}
                    />
                  </label>
                  <label>
                    Transfer Buffer (min)
                    <input
                      type="number"
                      value={form.transfer_buffer_min}
                      onChange={(e) =>
                        setForm({ ...form, transfer_buffer_min: Number(e.target.value) })
                      }
                    />
                  </label>
                </div>

                <div className="form-row">
                  <label>
                    Safety Margin (min)
                    <input
                      type="number"
                      value={form.safety_margin_min}
                      onChange={(e) =>
                        setForm({ ...form, safety_margin_min: Number(e.target.value) })
                      }
                    />
                  </label>
                  <label>
                    SNS / Contact Email
                    <input
                      type="email"
                      value={form.contact_email}
                      onChange={(e) => setForm({ ...form, contact_email: e.target.value })}
                    />
                  </label>
                </div>

                <div className="form-row">
                  <label>
                    Leg 1 Arrival (optional)
                    <input
                      type="time"
                      value={form.train1_scheduled_arrival_time}
                      onChange={(e) =>
                        setForm({ ...form, train1_scheduled_arrival_time: e.target.value })
                      }
                    />
                  </label>
                  <label>
                    Leg 2 Dep. (optional)
                    <input
                      type="time"
                      value={form.train2_scheduled_departure_time}
                      onChange={(e) =>
                        setForm({ ...form, train2_scheduled_departure_time: e.target.value })
                      }
                    />
                  </label>
                </div>

                <div className="checkbox-row">
                  <label>
                    <input
                      type="checkbox"
                      checked={form.notify_on_watch}
                      onChange={(e) => setForm({ ...form, notify_on_watch: e.target.checked })}
                    />
                    Send early Watch heads-up
                  </label>
                </div>

                <button className="btn btn-primary" type="submit" disabled={loading}>
                  {loading ? "Validating & Polling..." : "Create & Monitor Journey"}
                </button>
              </form>
            </>
          )}

          {journeys.length > 0 && (
            <div style={{ marginTop: 20, borderTop: "1px solid var(--border)", paddingTop: 14 }}>
              <h3>Tracked Journeys ({journeys.length})</h3>
              <div className="timeline-steps">
                {journeys.slice(0, 6).map((j) => (
                  <button
                    key={j.journey_id}
                    className={`step-btn ${
                      activeJourney?.journey_id === j.journey_id ? "active" : ""
                    }`}
                    onClick={() => setActiveJourney(j)}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                      }}
                    >
                      <span style={{ fontWeight: 600, fontSize: "0.84rem" }}>
                        {j.train1_number} → {j.train2_number}
                      </span>
                      <span className={badgeClass(j.status)}>{j.status}</span>
                    </div>
                    <div style={{ fontSize: "0.75rem", color: "var(--muted)", marginTop: 3 }}>
                      {j.interchange_station} → {j.destination_station} ·{" "}
                      {j.slack_minutes !== null && j.slack_minutes !== undefined
                        ? `Slack ${j.slack_minutes}m`
                        : "Uncertain"}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <div style={{ display: "grid", gap: 18 }}>
          {!activeJourney ? (
            <div className="card">
              <h2>Ready to Monitor</h2>
              <p style={{ color: "var(--muted)" }}>
                Pick a demo scenario on the left or register a two-train trip with your live
                RailRadar/RailCore keys to see deterministic slack, data quality gates, and
                deduplicated SNS alerts.
              </p>
            </div>
          ) : (
            <>
              <div className="card">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "flex-start",
                    flexWrap: "wrap",
                    gap: 12,
                  }}
                >
                  <div>
                    <div style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
                      Journey {activeJourney.journey_id} · Interchange{" "}
                      {activeJourney.interchange_station}
                    </div>
                    <h2 style={{ marginTop: 4, fontSize: "1.22rem" }}>
                      {activeJourney.train1_number} {activeJourney.train1_name} (
                      {activeJourney.train1_boarding_station} → {activeJourney.interchange_station})
                      → {activeJourney.train2_number} {activeJourney.train2_name} (
                      {activeJourney.interchange_station} → {activeJourney.destination_station})
                    </h2>
                  </div>
                  <div style={{ display: "flex", gap: 8 }}>
                    <button
                      className="btn btn-primary"
                      onClick={() => handleEvaluate(true)}
                      disabled={loading}
                    >
                      Poll Live API & Check
                    </button>
                  </div>
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 12 }}>
                  <span className={badgeClass(activeJourney.status)}>
                    STATUS: {activeJourney.status}
                  </span>
                  <span className={badgeClass(activeJourney.data_quality)}>
                    DATA QUALITY: {activeJourney.data_quality}
                  </span>
                  <span className="reason-pill">
                    source: {activeJourney.source} ({activeJourney.provenance})
                  </span>
                </div>

                <div className="metrics-row">
                  <div className="metric-box">
                    <div className="label">Calculated Slack</div>
                    <div className="value">
                      {activeJourney.slack_minutes !== null &&
                      activeJourney.slack_minutes !== undefined
                        ? `${activeJourney.slack_minutes} min`
                        : "—"}
                    </div>
                  </div>
                  <div className="metric-box">
                    <div className="label">Incoming ETA</div>
                    <div className="value" style={{ fontSize: "1.15rem" }}>
                      {fmtTime(activeJourney.incoming_eta)}
                    </div>
                  </div>
                  <div className="metric-box">
                    <div className="label">Leg 2 Departure</div>
                    <div className="value" style={{ fontSize: "1.15rem" }}>
                      {fmtTime(activeJourney.train2_scheduled_departure)}
                    </div>
                  </div>
                  <div className="metric-box">
                    <div className="label">Update Age</div>
                    <div className="value">
                      {activeJourney.data_age_min !== null &&
                      activeJourney.data_age_min !== undefined
                        ? `${activeJourney.data_age_min} min`
                        : "—"}
                    </div>
                  </div>
                </div>

                <p style={{ margin: "4px 0 12px", fontSize: "0.9rem", color: "var(--text)" }}>
                  {activeJourney.explanation}
                </p>

                <div style={{ fontSize: "0.78rem", color: "var(--muted)", marginBottom: 8 }}>
                  Formula: Slack = Connecting Departure ({fmtTime(activeJourney.train2_scheduled_departure)}) − Incoming ETA ({fmtTime(activeJourney.incoming_eta)}) − Transfer Buffer ({activeJourney.transfer_buffer_min}m) − Safety Margin ({activeJourney.safety_margin_min}m)
                </div>

                <div className="pill-list">
                  {activeJourney.reasons.map((r, i) => (
                    <span key={i} className="reason-pill">
                      {r}
                    </span>
                  ))}
                </div>
              </div>

              <div className="card">
                <h3>Next Suitable Services</h3>
                {activeJourney.alternatives.length === 0 ? (
                  <p style={{ color: "var(--muted)", fontSize: "0.85rem", margin: 0 }}>
                    No alternative required right now (or no verified timetable option available).
                  </p>
                ) : (
                  <div style={{ display: "grid", gap: 10 }}>
                    {activeJourney.alternatives.map((alt) => (
                      <div
                        key={`${alt.train_number}-${alt.scheduled_departure}`}
                        style={{
                          background: "var(--panel-alt)",
                          borderRadius: 8,
                          padding: 10,
                          border: "1px solid var(--border)",
                        }}
                      >
                        <div style={{ fontWeight: 700, fontSize: "0.9rem" }}>
                          {alt.train_number} · {alt.train_name}
                        </div>
                        <div style={{ fontSize: "0.8rem", color: "var(--muted)", marginTop: 2 }}>
                          Dep {alt.from_station} {fmtDateTime(alt.scheduled_departure)} → Arr{" "}
                          {alt.to_station} {fmtDateTime(alt.scheduled_arrival)}
                        </div>
                        <div style={{ fontSize: "0.74rem", color: "#fbbf24", marginTop: 4 }}>
                          {alt.caveats.join(" ")}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="card">
                <h3>SNS Alert History ({alerts.length})</h3>
                {alerts.length === 0 ? (
                  <p style={{ color: "var(--muted)", fontSize: "0.85rem", margin: 0 }}>
                    No alerts triggered yet — Fog Mode stays silent until risk crosses a meaningful
                    threshold.
                  </p>
                ) : (
                  alerts.map((a) => (
                    <div key={`${a.journey_id}-${a.seq}`} className="alert-card">
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                        <strong>
                          #{a.seq} · {a.type} ({a.delivery_status})
                        </strong>
                        <span style={{ fontSize: "0.75rem", color: "var(--muted)" }}>
                          dedupe: {a.dedupe_key}
                        </span>
                      </div>
                      <pre>{a.payload.message}</pre>
                    </div>
                  ))
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
