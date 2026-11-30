export type Evidence = {
  id: string;
  kind: string;
  service: string;
  source: string;
  label: string;
  value: number | null;
  unit: string | null;
  trace_id: string | null;
  span_id: string | null;
  parent_span_id: string | null;
  artifact: string | null;
};

export type Claim = { statement: string; evidence_ids: string[] };

export type Run = {
  status: string;
  report: {
    status: string;
    reason: string | null;
    conclusion: Claim | null;
    findings: Claim[];
    uncertainties: string[];
  } | null;
  evidence: Evidence[];
};

export type Progress = {
  sequence: number;
  kind: string;
  stage: string;
  tool: string | null;
  issue: string | null;
  duration_ms: number | null;
  tokens: number | null;
  estimated_cost_nanos: number | null;
  evidence_ids: string[];
  trace_ids: string[];
};
