import { FormEvent, useState } from "react";

export interface UploadValues {
  resume: File;
  jobDescription: string;
  jobTitle: string;
  company: string;
}

const MIN_JD_CHARS = 50;

export function UploadForm({ busy, onSubmit }: { busy: boolean; onSubmit: (v: UploadValues) => void }) {
  const [resume, setResume] = useState<File | null>(null);
  const [jobTitle, setJobTitle] = useState("");
  const [company, setCompany] = useState("");
  const [jobDescription, setJobDescription] = useState("");

  const jdOk = jobDescription.trim().length >= MIN_JD_CHARS;
  const canSubmit = !busy && resume !== null && jdOk;

  function submit(e: FormEvent) {
    e.preventDefault();
    if (resume && canSubmit) onSubmit({ resume, jobDescription, jobTitle, company });
  }

  return (
    <form className="card form" onSubmit={submit}>
      <h2>New tailoring run</h2>
      <label>
        Resume (.docx or .pdf)
        <input type="file" accept=".docx,.pdf" onChange={(e) => setResume(e.target.files?.[0] ?? null)} />
      </label>
      <div className="row">
        <label>
          Job title
          <input value={jobTitle} onChange={(e) => setJobTitle(e.target.value)} placeholder="Backend Engineer" />
        </label>
        <label>
          Company
          <input value={company} onChange={(e) => setCompany(e.target.value)} placeholder="Acme Inc." />
        </label>
      </div>
      <label>
        Job description
        <textarea
          rows={10}
          value={jobDescription}
          onChange={(e) => setJobDescription(e.target.value)}
          placeholder="Paste the full job description here…"
        />
        {!jdOk && jobDescription.length > 0 && (
          <span className="hint">At least {MIN_JD_CHARS} characters.</span>
        )}
      </label>
      <button type="submit" className="primary" disabled={!canSubmit}>
        {busy ? "Starting…" : "Tailor my resume"}
      </button>
    </form>
  );
}
