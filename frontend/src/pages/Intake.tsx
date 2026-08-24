import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { BulkIntakeResult } from "../types";
import styles from "./Intake.module.css";

interface ExtractedFields {
  company_name: string | null;
  company_confidence: string;
  job_title: string | null;
  job_title_confidence: string;
  role_family: string | null;
  salary_min: number | null;
  salary_max: number | null;
  salary_source: string | null;
  salary_confidence: string;
  cover_letter_required: boolean | null;
}

interface PersonaGroupOption {
  persona_group: string;
  role_families: string[];
}

function ConfidenceBadge({ level }: { level: string }) {
  const color =
    level === "high" ? styles.badgeHigh
    : level === "medium" ? styles.badgeMed
    : styles.badgeLow;
  return <span className={`${styles.badge} ${color}`}>{level}</span>;
}

function ReviewCard({
  item,
  onSaved,
}: {
  item: { filename: string; text: string; company_name: string | null; job_title: string | null };
  onSaved: () => void;
}) {
  const [company, setCompany] = useState(item.company_name ?? "");
  const [title, setTitle] = useState(item.job_title ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function handleSave() {
    if (!company.trim() || !title.trim()) return;
    setSaving(true);
    setError("");
    try {
      await api.post("/intake/single", {
        company_name: company.trim(),
        job_title: title.trim(),
        job_description: item.text,
      });
      onSaved();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className={styles.reviewCard}>
      <p className={styles.reviewFilename}>{item.filename}</p>
      <div className={styles.reviewFields}>
        <label className={styles.reviewLabel}>
          Company
          <input
            className={styles.reviewInput}
            value={company}
            onChange={(e) => setCompany(e.target.value)}
            placeholder="Company name"
          />
        </label>
        <label className={styles.reviewLabel}>
          Job Title
          <input
            className={styles.reviewInput}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Job title"
          />
        </label>
      </div>
      {error && <p className={styles.error}>{error}</p>}
      <button
        className={styles.btn}
        onClick={handleSave}
        disabled={saving || !company.trim() || !title.trim()}
      >
        {saving ? "Saving…" : "Save"}
      </button>
    </div>
  );
}

export default function Intake() {
  const navigate = useNavigate();

  // Bulk upload state
  const [files, setFiles] = useState<FileList | null>(null);
  const [bulkResult, setBulkResult] = useState<BulkIntakeResult | null>(null);
  const [bulkLoading, setBulkLoading] = useState(false);
  const [bulkError, setBulkError] = useState("");

  // needs_review dismissal tracking (keyed by filename)
  const [reviewDismissed, setReviewDismissed] = useState<Set<string>>(new Set());

  // Custom questions follow-up
  const [cqPanelOpen, setCqPanelOpen] = useState(false);
  // map of app_id -> { checked, text }
  const [cqEntries, setCqEntries] = useState<Record<number, { checked: boolean; text: string }>>({});
  const [cqSaving, setCqSaving] = useState(false);
  const [cqSaved, setCqSaved] = useState(false);
  const [cqError, setCqError] = useState("");

  // Manual intake state
  const [jdText, setJdText] = useState("");
  const [extracting, setExtracting] = useState(false);
  const [extracted, setExtracted] = useState<ExtractedFields | null>(null);
  const [extractError, setExtractError] = useState("");

  // Editable form state (populated after extraction)
  const [form, setForm] = useState({
    company_name: "",
    job_title: "",
    role_family: "",
    salary_min: "",
    salary_max: "",
    salary_source: "unknown",
    cover_letter_required: false,
    notes: "",
  });
  const [saving, setSaving] = useState(false);

  // This user's real role families (persona_group-grouped), for the
  // manual-intake Role Family selector below — was a hardcoded list that
  // only ever matched Joe's own families (same bug class as the
  // cover-letter Branch dropdown, fixed 2026-08-01; this dropdown never
  // got the equivalent fix). See api/routers/profile.py's persona-groups
  // endpoint.
  const [personaGroups, setPersonaGroups] = useState<PersonaGroupOption[]>([]);
  useEffect(() => {
    api
      .get<{ persona_groups: PersonaGroupOption[] }>("/profile/persona-groups")
      .then((res) => setPersonaGroups(res.persona_groups))
      .catch(() => setPersonaGroups([]));
  }, []);

  async function handleBulk(e: React.FormEvent) {
    e.preventDefault();
    if (!files?.length) return;
    setBulkLoading(true);
    setBulkError("");
    setBulkResult(null);
    setCqPanelOpen(false);
    setCqSaved(false);
    setCqError("");
    setReviewDismissed(new Set());
    try {
      const fd = new FormData();
      for (const f of Array.from(files)) fd.append("files", f);
      const res = await api.postForm<BulkIntakeResult>("/intake/bulk", fd);
      setBulkResult(res);
      // Initialise CQ entry map for succeeded apps
      const initial: Record<number, { checked: boolean; text: string }> = {};
      for (const s of res.succeeded) initial[s.id] = { checked: false, text: "" };
      setCqEntries(initial);
    } catch (err: unknown) {
      setBulkError(err instanceof Error ? err.message : "Bulk intake failed");
    } finally {
      setBulkLoading(false);
    }
  }

  async function handleSaveCQ() {
    setCqSaving(true);
    setCqError("");
    try {
      const toSave = Object.entries(cqEntries).filter(
        ([, v]) => v.checked && v.text.trim()
      );
      await Promise.all(
        toSave.map(([id, v]) => {
          const questions = v.text
            .split("\n")
            .map((q) => q.trim())
            .filter(Boolean);
          return api.put(`/pipeline/${id}/questions`, { questions });
        })
      );
      setCqSaved(true);
      setCqPanelOpen(false);
    } catch (err: unknown) {
      setCqError(err instanceof Error ? err.message : "Failed to save questions");
    } finally {
      setCqSaving(false);
    }
  }

  async function handleExtract(e: React.FormEvent) {
    e.preventDefault();
    if (!jdText.trim()) return;
    setExtracting(true);
    setExtractError("");
    setExtracted(null);
    try {
      const res = await api.post<ExtractedFields>("/intake/extract", { jd_text: jdText });
      setExtracted(res);
      setForm({
        company_name: res.company_name ?? "",
        job_title: res.job_title ?? "",
        role_family: res.role_family ?? "",
        salary_min: res.salary_min?.toString() ?? "",
        salary_max: res.salary_max?.toString() ?? "",
        salary_source: res.salary_source ?? "unknown",
        cover_letter_required: res.cover_letter_required ?? false,
        notes: "",
      });
    } catch (err: unknown) {
      setExtractError(err instanceof Error ? err.message : "Extraction failed");
    } finally {
      setExtracting(false);
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      await api.post("/intake/single", {
        company_name: form.company_name,
        job_title: form.job_title,
        job_description: jdText,
        role_family: form.role_family || null,
        salary_min: form.salary_min ? parseFloat(form.salary_min) : null,
        salary_max: form.salary_max ? parseFloat(form.salary_max) : null,
        salary_source: form.salary_source,
        cover_letter_required: form.cover_letter_required,
        notes: form.notes || null,
      });
      navigate("/applications");
    } catch (err: unknown) {
      setExtractError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  }

  function f(key: keyof typeof form, label: string, type = "text") {
    return (
      <label className={styles.label}>
        {label}
        <input
          className={styles.input}
          type={type}
          value={form[key] as string}
          onChange={(e) => setForm((p) => ({ ...p, [key]: e.target.value }))}
        />
      </label>
    );
  }

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>Intake</h1>

      {/* ── Bulk upload ──────────────────────────────────────────── */}
      <section className={styles.section}>
        <h2 className={styles.subheading}>Bulk Upload</h2>
        <p className={styles.hint}>
          Attach multiple JDs (PDF, DOCX, TXT). Each file is processed
          independently — a failure on one won't stop the rest.
        </p>
        <form onSubmit={handleBulk} className={styles.row}>
          <input
            type="file"
            accept=".pdf,.docx,.txt"
            multiple
            onChange={(e) => setFiles(e.target.files)}
            className={styles.fileInput}
          />
          <button className={styles.btn} type="submit" disabled={bulkLoading || !files?.length}>
            {bulkLoading ? "Processing…" : "Upload & Parse"}
          </button>
        </form>
        {bulkError && <p className={styles.error}>{bulkError}</p>}

        {bulkResult && (
          <div className={styles.results}>
            {bulkResult.succeeded.length > 0 && (
              <div>
                <p className={styles.resultHeading + " " + styles.green}>
                  Succeeded ({bulkResult.succeeded.length})
                </p>
                {bulkResult.succeeded.map((r) => (
                  <div key={r.id} className={styles.resultCard}>
                    <strong>{r.company_name}</strong> — {r.job_title}
                    {r.salary_min && (
                      <span className={styles.salary}>
                        {" "}${(r.salary_min / 1000).toFixed(0)}k–
                        ${((r.salary_max ?? r.salary_min) / 1000).toFixed(0)}k
                        {r.salary_source === "estimated" ? " (est)" : ""}
                      </span>
                    )}
                    {r.duplicate && (
                      <span className={styles.dupeBadge}>already exists</span>
                    )}
                  </div>
                ))}
              </div>
            )}
            {bulkResult.needs_review.filter((r) => !reviewDismissed.has(r.filename)).length > 0 && (
              <div>
                <p className={styles.resultHeading + " " + styles.yellow}>
                  Needs review — fill in the missing fields and save
                </p>
                {bulkResult.needs_review
                  .filter((r) => !reviewDismissed.has(r.filename))
                  .map((r) => (
                    <ReviewCard
                      key={r.filename}
                      item={r}
                      onSaved={() =>
                        setReviewDismissed((prev) => new Set([...prev, r.filename]))
                      }
                    />
                  ))}
              </div>
            )}
            {bulkResult.failed.length > 0 && (
              <div>
                <p className={styles.resultHeading + " " + styles.red}>
                  Failed ({bulkResult.failed.length})
                </p>
                {bulkResult.failed.map((r) => (
                  <div key={r.filename} className={styles.resultCardError}>
                    <strong>{r.filename}</strong>: {r.error}
                  </div>
                ))}
              </div>
            )}

            {/* Custom questions follow-up */}
            {bulkResult.succeeded.length > 0 && (
              <div className={styles.cqBanner}>
                {cqSaved ? (
                  <p className={styles.cqSavedMsg}>Custom questions saved.</p>
                ) : (
                  <>
                    <button
                      className={styles.cqToggle}
                      onClick={() => setCqPanelOpen((v) => !v)}
                    >
                      {cqPanelOpen ? "▲" : "▼"}{" "}
                      Any of these applications have custom questions on the site?
                    </button>

                    {cqPanelOpen && (
                      <div className={styles.cqPanel}>
                        <p className={styles.cqHint}>
                          Check each application that has custom questions, then type them in — one per line.
                          You can add or edit these later in the Applications tab.
                        </p>
                        {bulkResult.succeeded.map((r) => {
                          const entry = cqEntries[r.id] ?? { checked: false, text: "" };
                          return (
                            <div key={r.id} className={styles.cqRow}>
                              <label className={styles.cqCheckLabel}>
                                <input
                                  type="checkbox"
                                  checked={entry.checked}
                                  onChange={(e) =>
                                    setCqEntries((prev) => ({
                                      ...prev,
                                      [r.id]: { ...prev[r.id], checked: e.target.checked },
                                    }))
                                  }
                                />
                                <span className={styles.cqAppName}>
                                  {r.company_name} — {r.job_title}
                                </span>
                              </label>
                              {entry.checked && (
                                <textarea
                                  className={styles.cqTextarea}
                                  placeholder={"One question per line\ne.g. What is your approach to stakeholder alignment?"}
                                  value={entry.text}
                                  rows={3}
                                  onChange={(e) =>
                                    setCqEntries((prev) => ({
                                      ...prev,
                                      [r.id]: { ...prev[r.id], text: e.target.value },
                                    }))
                                  }
                                />
                              )}
                            </div>
                          );
                        })}
                        {cqError && <p className={styles.error}>{cqError}</p>}
                        <div className={styles.row} style={{ marginTop: "0.75rem" }}>
                          <button
                            className={styles.btn}
                            onClick={handleSaveCQ}
                            disabled={
                              cqSaving ||
                              !Object.values(cqEntries).some((v) => v.checked && v.text.trim())
                            }
                          >
                            {cqSaving ? "Saving…" : "Save Questions"}
                          </button>
                          <button
                            className={styles.btnSecondary}
                            onClick={() => setCqPanelOpen(false)}
                          >
                            Skip
                          </button>
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        )}
      </section>

      {/* ── Manual intake ────────────────────────────────────────── */}
      <section className={styles.section}>
        <h2 className={styles.subheading}>Manual Entry</h2>
        <p className={styles.hint}>
          Paste a job description and hit Extract — fields will be pre-filled
          for you to review and correct before saving.
        </p>

        {!extracted ? (
          <form onSubmit={handleExtract} className={styles.manualForm}>
            <textarea
              className={styles.textarea}
              placeholder="Paste full job description here…"
              value={jdText}
              onChange={(e) => setJdText(e.target.value)}
              rows={12}
            />
            {extractError && <p className={styles.error}>{extractError}</p>}
            <button className={styles.btn} type="submit" disabled={extracting || !jdText.trim()}>
              {extracting ? "Extracting…" : "Extract Fields"}
            </button>
          </form>
        ) : (
          <form onSubmit={handleSave} className={styles.reviewForm}>
            <p className={styles.hint}>
              Review extracted fields. Adjust anything that looks wrong, then save.
            </p>

            <div className={styles.fieldRow}>
              <label className={styles.label}>
                Company
                <ConfidenceBadge level={extracted.company_confidence} />
                <input
                  className={styles.input}
                  value={form.company_name}
                  onChange={(e) => setForm((p) => ({ ...p, company_name: e.target.value }))}
                  required
                />
              </label>
              <label className={styles.label}>
                Job Title
                <ConfidenceBadge level={extracted.job_title_confidence} />
                <input
                  className={styles.input}
                  value={form.job_title}
                  onChange={(e) => setForm((p) => ({ ...p, job_title: e.target.value }))}
                  required
                />
              </label>
            </div>

            <div className={styles.fieldRow}>
              <label className={styles.label}>
                Role Family
                <select
                  className={styles.input}
                  value={form.role_family}
                  onChange={(e) => setForm((p) => ({ ...p, role_family: e.target.value }))}
                >
                  <option value="">— select —</option>
                  {personaGroups.flatMap((pg) => pg.role_families).map((rf) => (
                    <option key={rf} value={rf}>{rf}</option>
                  ))}
                  <option value="other">other</option>
                </select>
              </label>
              <label className={styles.label}>
                Salary Source
                <select
                  className={styles.input}
                  value={form.salary_source}
                  onChange={(e) => setForm((p) => ({ ...p, salary_source: e.target.value }))}
                >
                  <option value="posted">posted</option>
                  <option value="estimated">estimated</option>
                  <option value="unknown">unknown</option>
                </select>
              </label>
            </div>

            <div className={styles.fieldRow}>
              {f("salary_min", "Salary Min", "number")}
              {f("salary_max", "Salary Max", "number")}
            </div>

            <label className={styles.checkLabel}>
              <input
                type="checkbox"
                checked={form.cover_letter_required}
                onChange={(e) => setForm((p) => ({ ...p, cover_letter_required: e.target.checked }))}
              />
              Cover letter required
            </label>

            {f("notes", "Notes (optional)")}

            {extractError && <p className={styles.error}>{extractError}</p>}

            <div className={styles.row}>
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => { setExtracted(null); }}
              >
                Back
              </button>
              <button className={styles.btn} type="submit" disabled={saving}>
                {saving ? "Saving…" : "Save Application"}
              </button>
            </div>
          </form>
        )}
      </section>
    </div>
  );
}
