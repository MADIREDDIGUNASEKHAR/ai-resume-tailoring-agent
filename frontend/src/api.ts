// Typed client for the NextRoundAI API (see api/main.py).

export const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

export type RunStatus = "running" | "awaiting_approval" | "completed" | "rejected" | "failed";

export interface ScoreFeedback {
  matched_keywords: string[];
  missing_keywords: string[];
  actionable_keywords: string[];
  unsupported_keywords: string[];
  summary: string;
}

export interface FabricationReport {
  passed: boolean;
  skills: string[];
  names: string[];
  degrees: string[];
  certifications: string[];
  dates: string[];
  misattributed: string[];
}

export interface RunState {
  run_id: string;
  status: RunStatus;
  job: { title: string; company: string; url: string } | null;
  match_score: number | null;
  revision_count: number;
  score_feedback: ScoreFeedback | null;
  fabrication_report: FabricationReport | null;
  original_resume: string | null;
  tailored_resume: string | null;
  approved: boolean | null;
  email_status: string | null;
  download_available: boolean;
  errors: string[];
}

export interface ProgressEvent {
  seq: number;
  type: "node" | "awaiting_approval" | "status";
  node?: string;
  status?: RunStatus;
  match_score?: number;
  revision_count?: number;
  fabrication_passed?: boolean;
  approved?: boolean;
  email_status?: string;
  error?: string;
}

export class ApiError extends Error {
  constructor(public code: string, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, init);
  } catch {
    throw new ApiError("network_error", `Cannot reach the API at ${API_BASE}.`);
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const err = body?.error;
    throw new ApiError(err?.code ?? "http_error", err?.message ?? `Request failed (${response.status}).`);
  }
  return body as T;
}

export function createRun(form: { resume: File; jobDescription: string; jobTitle: string; company: string }) {
  const data = new FormData();
  data.append("resume", form.resume);
  data.append("job_description", form.jobDescription);
  if (form.jobTitle.trim()) data.append("job_title", form.jobTitle.trim());
  if (form.company.trim()) data.append("company", form.company.trim());
  return request<{ run_id: string; status: RunStatus }>("/runs", { method: "POST", body: data });
}

export const getRun = (runId: string) => request<RunState>(`/runs/${runId}`);

const postJson = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const approveRun = (runId: string, editedResume?: string) =>
  postJson<RunState>(`/runs/${runId}/approve`, { edited_resume: editedResume ?? null });

export const rejectRun = (runId: string, reason?: string) =>
  postJson<RunState>(`/runs/${runId}/reject`, { reason: reason || null });

export const downloadUrl = (runId: string) => `${API_BASE}/runs/${runId}/download`;
export const eventsUrl = (runId: string) => `${API_BASE}/runs/${runId}/events`;
