import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { AgenticChatSession, RawMaterial } from "../types";
import styles from "./Page.module.css";
import siStyles from "./StartInventoryIntake.module.css";

interface PersonaGroupOption {
  persona_group: string;
  role_families: string[];
}

interface ExtractedFields {
  company_name: string | null;
  job_title: string | null;
}

export default function StartSchematicBuilder() {
  const navigate = useNavigate();

  const [personaGroups, setPersonaGroups] = useState<PersonaGroupOption[] | null>(null);
  const [personaGroupsError, setPersonaGroupsError] = useState<string | null>(null);
  const [selectedGroup, setSelectedGroup] = useState<string>("");
  const [checkingExisting, setCheckingExisting] = useState(false);

  const [jdMode, setJdMode] = useState<"paste" | "upload">("paste");
  const [jdText, setJdText] = useState("");
  const [extracting, setExtracting] = useState(false);
  const [company, setCompany] = useState("");
  const [title, setTitle] = useState("");
  const [applicationId, setApplicationId] = useState<number | null>(null);
  const [jdError, setJdError] = useState<string | null>(null);

  const [materials, setMaterials] = useState<RawMaterial[]>([
    { type: "writing_sample", content: "" },
  ]);

  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);

  // Persona groups come from this user's own already-authored role
  // families (role_families.yaml, via Stage 2) — not a hardcoded list,
  // since this schema is per-user and only ever matched one person's
  // families otherwise (internal design notes (not in this public copy) §4).
  useEffect(() => {
    api.get<{ persona_groups: PersonaGroupOption[] }>("/profile/persona-groups")
      .then((r) => {
        setPersonaGroups(r.persona_groups);
        if (r.persona_groups.length === 1) setSelectedGroup(r.persona_groups[0].persona_group);
      })
      .catch((err) => setPersonaGroupsError(err instanceof Error ? err.message : "Couldn't load your role families."));
  }, []);

  // A user can have multiple concurrent schematic_builder sessions, one
  // per persona_group (§4.1) — checked once a group is actually picked,
  // not upfront for all of them.
  useEffect(() => {
    if (!selectedGroup) return;
    setCheckingExisting(true);
    api.get<{ session: AgenticChatSession | null }>(
      `/api/agentic-chat/sessions/active?session_type=schematic_builder&persona_group=${encodeURIComponent(selectedGroup)}`
    )
      .then((r) => {
        if (r.session) {
          navigate(`/onboarding/chat/${r.session.id}`, { replace: true });
        } else {
          setCheckingExisting(false);
        }
      })
      .catch(() => setCheckingExisting(false));
  }, [selectedGroup, navigate]);

  async function handleExtract() {
    if (!jdText.trim()) return;
    setExtracting(true);
    setJdError(null);
    try {
      const res = await api.post<ExtractedFields>("/intake/extract", { jd_text: jdText });
      setCompany(res.company_name ?? "");
      setTitle(res.job_title ?? "");
    } catch (err) {
      setJdError(err instanceof Error ? err.message : "Couldn't read that JD — enter company/title directly.");
    } finally {
      setExtracting(false);
    }
  }

  async function handleConfirmJd() {
    if (!company.trim() || !title.trim()) return;
    setJdError(null);
    try {
      // Dedupes on company+title (api/routers/intake.py) — a JD already
      // applied to reuses that real Application rather than creating a
      // scratch one (internal design notes (not in this public copy) §4.1).
      const res = await api.post<{ id: number; duplicate: boolean }>("/intake/single", {
        company_name: company.trim(),
        job_title: title.trim(),
        job_description: jdText,
      });
      setApplicationId(res.id);
    } catch (err) {
      setJdError(err instanceof Error ? err.message : "Couldn't save this JD.");
    }
  }

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setJdError(null);
    setExtracting(true);
    try {
      const fd = new FormData();
      fd.append("files", file);
      const res = await api.postForm<{
        succeeded: { id: number; company_name: string; job_title: string }[];
        needs_review: { filename: string }[];
        failed: { filename: string; error: string }[];
      }>("/intake/bulk", fd);
      if (res.succeeded.length > 0) {
        const s = res.succeeded[0];
        setApplicationId(s.id);
        setCompany(s.company_name);
        setTitle(s.job_title);
      } else if (res.needs_review.length > 0) {
        setJdError("Couldn't tell the company/title from that file — try pasting the text instead.");
      } else {
        setJdError(res.failed[0]?.error ?? "Couldn't read that file.");
      }
    } catch (err) {
      setJdError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setExtracting(false);
    }
  }

  function updateMaterial(index: number, value: string) {
    setMaterials((prev) => prev.map((m, i) => (i === index ? { ...m, content: value } : m)));
  }

  function addMaterial() {
    setMaterials((prev) => [...prev, { type: "writing_sample", content: "" }]);
  }

  function removeMaterial(index: number) {
    setMaterials((prev) => prev.filter((_, i) => i !== index));
  }

  async function handleStart(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedGroup || !applicationId) return;
    setStarting(true);
    setStartError(null);
    try {
      const session = await api.post<AgenticChatSession>("/api/agentic-chat/sessions", {
        session_type: "schematic_builder",
        target_context: {
          persona_group: selectedGroup,
          application_id: applicationId,
          raw_materials: materials.filter((m) => m.content.trim().length > 0),
        },
      });
      navigate(`/onboarding/chat/${session.id}`);
    } catch (err) {
      setStartError(err instanceof Error ? err.message : "Couldn't start the session.");
    } finally {
      setStarting(false);
    }
  }

  const hasContent = materials.some((m) => m.content.trim().length > 0);
  const readyToStart = !!selectedGroup && !!applicationId && hasContent;

  if (personaGroupsError) {
    return (
      <div className={styles.page}>
        <h1 className={styles.heading}>Build your voice</h1>
        <p className={styles.error}>{personaGroupsError}</p>
      </div>
    );
  }

  if (personaGroups === null) {
    return (
      <div className={styles.page}>
        <h1 className={styles.heading}>Build your voice</h1>
        <p className={styles.empty}>Loading…</p>
      </div>
    );
  }

  if (personaGroups.length === 0) {
    return (
      <div className={styles.page}>
        <h1 className={styles.heading}>Build your voice</h1>
        <p className={styles.hint}>
          This needs at least one role family from inventory intake first — nothing to calibrate
          a personal voice against yet.
        </p>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>Build your voice</h1>
      <p className={styles.hint}>
        Share a few past cover letters and a real job description. An agent walks through
        calibrating your personal writing style, one section at a time, then generates a real
        sample letter so you can see it actually working before it's saved.
      </p>

      <form onSubmit={handleStart} className={siStyles.form}>
        <section className={siStyles.section}>
          <h2 className={styles.subheading}>Role family</h2>
          <select
            className={styles.input}
            value={selectedGroup}
            onChange={(e) => { setSelectedGroup(e.target.value); }}
          >
            <option value="">Select one…</option>
            {personaGroups.map((pg) => (
              <option key={pg.persona_group} value={pg.persona_group}>
                {pg.persona_group.replace(/_/g, " ")} ({pg.role_families.join(", ")})
              </option>
            ))}
          </select>
          {checkingExisting && <p className={styles.hint}>Checking for an in-progress session…</p>}
        </section>

        <section className={siStyles.section}>
          <h2 className={styles.subheading}>Reference job description</h2>
          <p className={styles.hint}>
            A real JD to generate a sample letter against — a live target, or one you've already
            applied to that you'd like as a controlled reference.
          </p>
          {applicationId ? (
            <div className={siStyles.materialBlock}>
              <strong>{company}</strong> — {title}
              <button type="button" className={siStyles.removeBtn} onClick={() => setApplicationId(null)}>
                Change
              </button>
            </div>
          ) : (
            <>
              <div style={{ display: "flex", gap: "0.6rem" }}>
                <button type="button" className={styles.btn} disabled={jdMode === "paste"} onClick={() => setJdMode("paste")}>
                  Paste text
                </button>
                <button type="button" className={styles.btn} disabled={jdMode === "upload"} onClick={() => setJdMode("upload")}>
                  Upload a file
                </button>
              </div>
              {jdMode === "paste" ? (
                <>
                  <textarea
                    className={siStyles.materialContent}
                    rows={6}
                    value={jdText}
                    onChange={(e) => setJdText(e.target.value)}
                    placeholder="Paste the job description…"
                  />
                  {!company && !title ? (
                    <button type="button" className={styles.btn} disabled={extracting || !jdText.trim()} onClick={handleExtract}>
                      {extracting ? "Reading…" : "Use this JD"}
                    </button>
                  ) : (
                    <div className={siStyles.materialBlock}>
                      <label className={styles.label}>
                        Company
                        <input className={styles.input} value={company} onChange={(e) => setCompany(e.target.value)} />
                      </label>
                      <label className={styles.label}>
                        Job title
                        <input className={styles.input} value={title} onChange={(e) => setTitle(e.target.value)} />
                      </label>
                      <button type="button" className={styles.btn} disabled={!company.trim() || !title.trim()} onClick={handleConfirmJd}>
                        Confirm
                      </button>
                    </div>
                  )}
                </>
              ) : (
                <input type="file" accept=".pdf,.docx,.txt" onChange={handleUpload} disabled={extracting} />
              )}
              {jdError && <p className={styles.error}>{jdError}</p>}
            </>
          )}
        </section>

        <section className={siStyles.section}>
          <h2 className={styles.subheading}>Writing samples</h2>
          <p className={styles.hint}>Past cover letters — the more real material, the better the calibration.</p>
          {materials.map((m, i) => (
            <div key={i} className={siStyles.materialBlock}>
              <div className={siStyles.materialHeader}>
                <span>Cover letter {i + 1}</span>
                {materials.length > 1 && (
                  <button type="button" className={siStyles.removeBtn} onClick={() => removeMaterial(i)}>
                    Remove
                  </button>
                )}
              </div>
              <textarea
                className={siStyles.materialContent}
                rows={5}
                value={m.content}
                onChange={(e) => updateMaterial(i, e.target.value)}
                placeholder="Paste a past cover letter here…"
              />
            </div>
          ))}
          <button type="button" className={siStyles.addBtn} onClick={addMaterial}>
            + Add another
          </button>
        </section>

        {startError && <p className={styles.error}>{startError}</p>}

        <button className={styles.btn} type="submit" disabled={starting || !readyToStart}>
          {starting ? "Starting…" : "Start"}
        </button>
      </form>
    </div>
  );
}
