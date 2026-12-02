from investigation_support import CAPTURE_ID, WINDOW, new_state

from incident_api.investigation.survey import (
    sample_logs,
    span_comparison,
    span_self_ms,
    survey_action,
)
from incident_api.telemetry.models import (
    LogEvidence,
    Provenance,
    Service,
    SpanEvidence,
    TimeWindow,
)

TRACE = "d" * 32
REPLAY_LOG = Provenance(
    mode="replay", backend="loki", locator="/logs", dataset_id=CAPTURE_ID
)
REPLAY_SPAN = Provenance(
    mode="replay", backend="tempo", locator="/trace", dataset_id=CAPTURE_ID
)


def test_log_survey_prioritizes_errors_and_avoids_counting_truncated_results() -> None:
    ok = LogEvidence(
        evidence_id="1" * 32,
        service=Service.GATEWAY,
        provenance=REPLAY_LOG,
        timestamp_ns=WINDOW.start_ns + 2,
        message="checkout complete",
        trace_id=TRACE,
        http_status=200,
    )
    error = ok.model_copy(
        update={
            "evidence_id": "2" * 32,
            "timestamp_ns": WINDOW.start_ns + 1,
            "http_status": 503,
            "trace_id": "e" * 32,
        }
    )
    sampled = sample_logs((ok, error), WINDOW, truncated=True)
    assert sampled == (ok, error)
    counted = sample_logs((ok, error), WINDOW, truncated=False)
    assert counted[0].value == 2
    assert counted[0].provenance.backend == "loki"
    state = new_state().model_copy(update={"evidence": counted, "survey_step": 1})
    first = survey_action(state)
    assert first.action.trace_id == error.trace_id and first.window == WINDOW
    second = survey_action(state.model_copy(update={"survey_step": 2}))
    assert second.action.trace_id == ok.trace_id


def test_self_time_subtracts_overlap_once_and_excludes_other_traces() -> None:
    parent = SpanEvidence(
        evidence_id="3" * 32,
        service=Service.GATEWAY,
        provenance=REPLAY_SPAN,
        trace_id=TRACE,
        span_id="1" * 16,
        name="checkout",
        start_ns=0,
        end_ns=100_000_000,
        span_kind="server",
        span_status="ok",
    )
    left = parent.model_copy(
        update={
            "parent_span_id": parent.span_id,
            "start_ns": 10_000_000,
            "end_ns": 60_000_000,
        }
    )
    right = left.model_copy(update={"start_ns": 50_000_000, "end_ns": 80_000_000})
    foreign = left.model_copy(update={"trace_id": "e" * 32, "end_ns": 100_000_000})
    assert span_self_ms(parent, (left, right, foreign)) == 30.0
    prior = parent.model_copy(
        update={"evidence_id": "4" * 32, "end_ns": 10_000_000, "start_ns": 1}
    )
    incident = parent.model_copy(update={"start_ns": 50_000_000, "end_ns": 150_000_000})
    [change] = span_comparison(
        (prior, incident), TimeWindow(start_ns=0, end_ns=40_000_000)
    )
    assert change["baseline_id"] == prior.evidence_id
    assert change["incident_id"] == incident.evidence_id
    assert (change["baseline_self_ms"], change["incident_self_ms"]) == (10.0, 100.0)
