import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  approveRun,
  createRun,
  downloadUrl,
  eventsUrl,
  getRun,
  rejectRun,
  type ProgressEvent,
  type RunState,
} from "./api";
import { DiffView } from "./components/DiffView";
import { ReviewPanel } from "./components/ReviewPanel";
import { ScorePanel } from "./components/ScorePanel";
import { Timeline } from "./components/Timeline";
import { UploadForm, type UploadValues } from "./components/UploadForm";

const POLL_MS = 2000;

export default function App() {
  const [runId, setRunId] = useState<string | null>(null);
  const [events, setEvents] = useState<ProgressEvent[]>([]);
  const [run, setRun] = useState<RunState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pollTimer = useRef<number | null>(null);

  const report = (e: unknown) => setError(e instanceof ApiError ? e.message : String(e));

  const refresh = useCallback(async (id: string) => {
    const state = await getRun(id);
    setRun(state);
    return state;
  }, []);

  // Live progress over SSE; falls back to polling if the stream drops.
  useEffect(() => {
    if (!runId) return;
    const source = new EventSource(eventsUrl(runId));

    const poll = async () => {
      try {
        const state = await refresh(runId);
        if (state.status === "running") pollTimer.current = window.setTimeout(poll, POLL_MS);
      } catch (e) {
        report(e);
      }
    };

    const onEvent = (msg: MessageEvent) => {
      const event: ProgressEvent = JSON.parse(msg.data);
      setEvents((prev) => [...prev, event]);
      if (event.type === "status") {
        source.close(); // the server closes the stream too; stop EventSource reconnecting
        void poll();
      }
    };
    for (const type of ["node", "awaiting_approval", "status"]) source.addEventListener(type, onEvent);
    source.onerror = () => {
      source.close();
      void poll();
    };

    return () => {
      source.close();
      if (pollTimer.current) window.clearTimeout(pollTimer.current);
    };
  }, [runId, refresh]);

  async function start(values: UploadValues) {
    setBusy(true);
    setError(null);
    try {
      const { run_id } = await createRun(values);
      setEvents([]);
      setRun(null);
      setRunId(run_id);
    } catch (e) {
      report(e);
    } finally {
      setBusy(false);
    }
  }

  async function decide(action: () => Promise<RunState>) {
    setBusy(true);
    setError(null);
    try {
      setRun(await action());
    } catch (e) {
      report(e);
    } finally {
      setBusy(false);
    }
  }

  function reset() {
    setRunId(null);
    setRun(null);
    setEvents([]);
    setError(null);
  }

  const status = run?.status ?? (runId ? "running" : null);

  return (
    <div className="app">
      <header>
        <h1>NextRoundAI</h1>
        <span className="muted">Tailor your resume to a job — honestly, with you in the loop.</span>
        {runId && (
          <button className="link" onClick={reset}>
            Start over
          </button>
        )}
      </header>

      {error && <div className="banner error">{error}</div>}

      {!runId && <UploadForm busy={busy} onSubmit={start} />}

      {runId && (
        <>
          {run?.job && (
            <p className="job">
              <strong>{run.job.title}</strong> at {run.job.company}
            </p>
          )}
          <Timeline events={events} status={status} />

          {run && run.match_score !== null && <ScorePanel run={run} />}

          {run?.original_resume && run.tailored_resume && (
            <DiffView original={run.original_resume} tailored={run.tailored_resume} />
          )}

          {run?.status === "awaiting_approval" && run.tailored_resume && (
            <ReviewPanel
              key={run.run_id}
              tailored={run.tailored_resume}
              busy={busy}
              onApprove={(edited) => decide(() => approveRun(run.run_id, edited))}
              onReject={(reason) => decide(() => rejectRun(run.run_id, reason))}
            />
          )}

          {run?.status === "completed" && (
            <div className="card done">
              <h2>Approved</h2>
              <p className="muted">{run.email_status}</p>
              {run.download_available && (
                <a className="button primary" href={downloadUrl(run.run_id)}>
                  Download DOCX
                </a>
              )}
            </div>
          )}

          {run?.status === "rejected" && (
            <div className="card">
              <h2>Rejected</h2>
              <p className="muted">{run.email_status}</p>
            </div>
          )}

          {run?.status === "failed" && (
            <div className="banner error">
              Run failed: {run.errors.join("; ") || "unknown error"}
            </div>
          )}
        </>
      )}
    </div>
  );
}
