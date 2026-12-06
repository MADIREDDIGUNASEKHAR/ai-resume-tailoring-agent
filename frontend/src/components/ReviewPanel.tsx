import { useState } from "react";

interface Props {
  tailored: string;
  busy: boolean;
  onApprove: (editedResume?: string) => void;
  onReject: (reason?: string) => void;
}

export function ReviewPanel({ tailored, busy, onApprove, onReject }: Props) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(tailored);
  const [reason, setReason] = useState("");

  const edited = editing && text.trim() !== tailored.trim() ? text : undefined;

  return (
    <div className="card review">
      <h2>Your decision</h2>
      <p className="muted">Nothing is saved or emailed until you approve.</p>
      {editing && <textarea rows={18} value={text} onChange={(e) => setText(e.target.value)} />}
      <div className="actions">
        <button className="primary" disabled={busy} onClick={() => onApprove(edited)}>
          {edited ? "Approve with edits" : "Approve"}
        </button>
        <button disabled={busy} onClick={() => setEditing((v) => !v)}>
          {editing ? "Cancel edit" : "Edit"}
        </button>
        <input
          className="reason"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="Reason (optional)"
          maxLength={500}
        />
        <button className="danger" disabled={busy} onClick={() => onReject(reason.trim() || undefined)}>
          Reject
        </button>
      </div>
    </div>
  );
}
