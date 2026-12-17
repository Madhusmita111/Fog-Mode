export interface AlternativeService {
  train_number: string;
  train_name: string;
  from_station: string;
  to_station: string;
  scheduled_departure: string;
  scheduled_arrival: string;
  caveats: string[];
  source: string;
}

export interface JourneyRecord {
  journey_id: string;
  user_id: string;
  created_at: string;
  updated_at: string;
  train1_number: string;
  train1_name: string;
  train1_run_id: string;
  train1_boarding_station: string;
  interchange_station: string;
  train1_scheduled_arrival: string;
  train2_number: string;
  train2_name: string;
  train2_run_id: string;
  destination_station: string;
  train2_scheduled_departure: string;
  transfer_buffer_min: number;
  safety_margin_min: number;
  contact_email?: string | null;
  notify_on_watch: boolean;
  status: string;
  data_quality: string;
  slack_minutes?: number | null;
  incoming_eta?: string | null;
  data_age_min?: number | null;
  provenance: string;
  source: string;
  reasons: string[];
  explanation: string;
  alternatives: AlternativeService[];
  last_alert_seq: number;
}

export interface AlertIntent {
  journey_id: string;
  seq: number;
  type: string;
  dedupe_key: string;
  payload: {
    subject?: string;
    message?: string;
    status?: string;
    slack_minutes?: number;
    data_quality?: string;
  };
  created_at: string;
  delivery_status: string;
}

export interface ReplayScenarioSummary {
  scenario_id: string;
  title: string;
  description: string;
  route: string;
  frames: {
    step: number;
    label: string;
    train1_delay_min: number;
    train1_age_min: number;
    train1_unavailable: boolean;
  }[];
}
