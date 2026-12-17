"""Deduplicated Alert Policy and SNS message formatting (Report 1 Section 5)."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Optional

from fog_mode.contracts import (
    AlertIntent,
    AlertType,
    ConnectionStatus,
    JourneyRecord,
    RiskResult,
)
from fog_mode.timetable import IST

SEVERITY_ORDER = {
    ConnectionStatus.SAFE: 0,
    ConnectionStatus.WATCH: 1,
    ConnectionStatus.UNCERTAIN: 2,
    ConnectionStatus.AT_RISK: 3,
    ConnectionStatus.LIKELY_MISSED: 4,
    ConnectionStatus.MISSED: 5,
}


def _format_sns_alert(journey: JourneyRecord, result: RiskResult, alert_type: AlertType) -> tuple[str, str]:
    """Build exact actionable message style from Report 1 Section 5."""
    eta_str = result.incoming_eta.astimezone(IST).strftime("%I:%M %p") if result.incoming_eta else "unavailable"
    dep_str = result.connecting_departure.astimezone(IST).strftime("%I:%M %p")
    slack_str = f"{result.slack_minutes:.0f} minutes" if result.slack_minutes is not None else "unknown"
    age_str = f"{result.data_age_min:.0f} minutes ago" if result.data_age_min is not None else "unavailable"

    subject = (
        f"[Fog Mode] {alert_type.value.replace('_', ' ')} — "
        f"{journey.train1_number} -> {journey.train2_number} ({journey.interchange_station})"
    )[:100]

    lines = [
        f"Connection {alert_type.value.lower().replace('_', ' ')} — {journey.interchange_station}",
        f"Your incoming train ({journey.train1_number} {journey.train1_name}) is currently estimated to reach {journey.interchange_station} at {eta_str} (source: {result.source}, {result.provenance}).",
        f"Your connecting train ({journey.train2_number} {journey.train2_name}) departs at {dep_str}.",
        f"After your selected {journey.transfer_buffer_min}-minute transfer buffer and {journey.safety_margin_min}-minute safety margin, estimated slack is {slack_str}.",
        f"Latest train update was received {age_str}.",
    ]
    if result.status == ConnectionStatus.UNCERTAIN:
        lines.append("Data quality is degraded/stale — please check live station information before assuming the connection is safe.")
    if result.alternatives:
        alt = result.alternatives[0]
        alt_dep = alt.scheduled_departure.astimezone(IST).strftime("%b %d, %I:%M %p")
        lines.append(f"Suggested alternative: Train {alt.train_number} ({alt.train_name}) departing {alt.from_station} at {alt_dep} (seat availability not guaranteed).")
    else:
        lines.append("Please check the latest station information for platform and next-service details.")

    return subject, "\n".join(lines)


def decide_alert_intent(
    prev_journey: JourneyRecord,
    result: RiskResult,
    now: datetime,
    reminder_interval_min: int = 15,
) -> Optional[AlertIntent]:
    """Send deduplicated alerts only on meaningful status transitions or material worsening."""
    prev_status = prev_journey.last_notified_status
    new_status = result.status

    if new_status == ConnectionStatus.SAFE:
        # Optional recovery alert only if previously warned
        if prev_status in (ConnectionStatus.WATCH, ConnectionStatus.AT_RISK, ConnectionStatus.UNCERTAIN):
            alert_type = AlertType.RECOVERED
            is_urgent = False
        else:
            return None
    elif new_status == ConnectionStatus.WATCH:
        if not prev_journey.notify_on_watch or prev_status == ConnectionStatus.WATCH:
            return None
        alert_type = AlertType.WATCH
        is_urgent = False
    elif new_status == ConnectionStatus.AT_RISK:
        if prev_status == ConnectionStatus.AT_RISK:
            # Resend only if slack dropped materially (>= 5 min) or reminder interval passed
            slack_worsened = (
                prev_journey.last_notified_slack is not None
                and result.slack_minutes is not None
                and (prev_journey.last_notified_slack - result.slack_minutes) >= 5.0
            )
            interval_passed = (
                prev_journey.last_notified_at is not None
                and (now - prev_journey.last_notified_at) >= timedelta(minutes=reminder_interval_min)
            )
            if not (slack_worsened or interval_passed):
                return None
        alert_type = AlertType.AT_RISK
        is_urgent = False
    elif new_status == ConnectionStatus.LIKELY_MISSED:
        if prev_status == ConnectionStatus.LIKELY_MISSED:
            return None
        alert_type = AlertType.CANCELLATION if "incoming_train_cancelled" in result.reasons else AlertType.LIKELY_MISSED
        is_urgent = True
    elif new_status == ConnectionStatus.MISSED:
        if prev_status == ConnectionStatus.MISSED:
            return None
        alert_type = AlertType.MISSED
        is_urgent = True
    elif new_status == ConnectionStatus.UNCERTAIN:
        # Keep Uncertain separate from Safe: warn if previously Safe/Watch/At Risk and tight or unnotified
        if prev_status == ConnectionStatus.UNCERTAIN:
            return None
        if prev_journey.slack_minutes is not None and prev_journey.slack_minutes > 30.0 and prev_status is None:
            return None
        alert_type = AlertType.UNCERTAIN
        is_urgent = False
    else:
        return None

    # Enforce reminder cooldown on non-urgent notifications
    if not is_urgent and prev_journey.last_notified_at is not None:
        if (now - prev_journey.last_notified_at) < timedelta(minutes=reminder_interval_min):
            # Allow escalation in severity even during cooldown
            if prev_status is not None and SEVERITY_ORDER[new_status] <= SEVERITY_ORDER[prev_status]:
                return None

    seq = prev_journey.last_alert_seq + 1
    digest = hashlib.sha1(f"{prev_journey.journey_id}|{alert_type.value}|{seq}".encode()).hexdigest()[:8]
    dedupe_key = f"{prev_journey.journey_id}#{alert_type.value}#{digest}"
    subject, message = _format_sns_alert(prev_journey, result, alert_type)

    return AlertIntent(
        journey_id=prev_journey.journey_id,
        seq=seq,
        type=alert_type,
        dedupe_key=dedupe_key,
        payload={
            "subject": subject,
            "message": message,
            "status": result.status.value,
            "slack_minutes": result.slack_minutes,
            "data_quality": result.data_quality.value,
            "contact_email": prev_journey.contact_email,
        },
        created_at=now,
    )
