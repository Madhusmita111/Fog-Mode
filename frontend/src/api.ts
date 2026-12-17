import type { AlertIntent, JourneyRecord, ReplayScenarioSummary } from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "http://localhost:8000";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(body.detail || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => req<{ status: string; version: string; env: string; provider_mode: string }>("/health"),
  timetables: () =>
    req<{
      trains: { train_number: string; train_name: string; stops: { station_code: string; station_name: string }[] }[];
      stations: { code: string; name: string; city: string }[];
    }>("/timetables"),
  listJourneys: () => req<JourneyRecord[]>("/journeys"),
  createJourney: (payload: Record<string, unknown>) =>
    req<JourneyRecord>("/journeys", { method: "POST", body: JSON.stringify(payload) }),
  evaluateJourney: (journeyId: string, pollLive = false) =>
    req<{ journey: JourneyRecord }>(`/journeys/${journeyId}/evaluate?poll_live=${pollLive}`, { method: "POST" }),
  journeyHistory: (journeyId: string) =>
    req<{ journey_id: string; alerts: AlertIntent[] }>(`/journeys/${journeyId}/history`),
  listScenarios: () => req<ReplayScenarioSummary[]>("/scenarios"),
  runScenarioStep: (scenarioId: string, step: number, journeyId?: string) =>
    req<{
      scenario_id: string;
      frame: { step: number; label: string; total_steps: number };
      journey: JourneyRecord;
      alerts: AlertIntent[];
    }>(`/scenarios/${scenarioId}/run`, {
      method: "POST",
      body: JSON.stringify({ step, journey_id: journeyId ?? null }),
    }),
};
