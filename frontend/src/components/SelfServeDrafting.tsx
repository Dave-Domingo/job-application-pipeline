import { useState } from "react";
import pStyles from "../pages/Profile.module.css";
import styles from "../pages/Page.module.css";

// Self-Serve Profile Agent (2A) — AI-drafting UI shared between the
// Profile tab (standalone add) and the Applications-page gap-seeded
// entry point (chained: draft already produced upstream, this just
// reviews/accepts it). Every component here behaves exactly as it did
// standalone when its optional `initial*`/`onAccepted`/`onCancel` props
// are absent — the embedded/chained mode is additive, not a rewrite.

export interface ChapterOption {
  id: string;
  label: string;
  fact_pool: string;
  bullet_pool: string;
}

export interface FactItem {
  id: string;
  title: string;
  verified_facts: string[];
  mechanism_arc: string;
  narrative_anchor: string;
  themes: string[];
  theme_rationale: Record<string, string>;
  retired?: boolean;
}

export interface FactSection {
  section: string;
  label: string;
  facts: FactItem[];
}

export interface FactCorrectionResponse {
  success: boolean;
  can_apply?: boolean;
  requires_acknowledgment?: boolean;
  issues?: { type: string; description: string }[];
  warnings?: { check: string; message: string }[];
  errors?: { message: string }[];
  themes?: string[];
  theme_rationale?: Record<string, string>;
  id?: string;
  retired?: boolean;
}

export interface FactDraft {
  title: string;
  verified_facts: string[];
  verified_metrics: string[];
  mechanism_arc: string;
  narrative_anchor: string;
  themes: string[];
  theme_rationale: Record<string, string>;
  outcome_tier: number;
  upgrade_questions: string[];
  // F's sharpened nudge trigger (internal design notes (not in this public copy),
  // Section 3F) — only meaningful when outcome_tier >= 4.
  bullet_potential: boolean;
}

export interface BulletDraft {
  title: string | null;
  bullet: string | null;
  source_evidence: { fact_id: string; excerpt: string }[] | null;
  themes: string[] | null;
  theme_rationale: Record<string, string>;
  metrics: string[] | null;
  outcome_tier: number | null;
  coherence_concern: string | null;
  theme_overlap_warning?: string;
  grounding_warning?: { fact_id: string; excerpt: string }[];
}

export interface ArcDraft {
  title: string | null;
  connective_synthesis: string | null;
  source_evidence: { fact_id: string; excerpt: string }[] | null;
  themes: string[] | null;
  theme_rationale: Record<string, string>;
  metrics: string[] | null;
  coherence_concern: string | null;
  theme_overlap_warning?: string;
  grounding_warning?: { fact_id: string; excerpt: string }[];
}

export interface SkillDraft {
  display_phrase: string;
  skill_type: string;
  tags: string[];
  evidence_level: string;
  justification: string;
  linked_fact_id: string | null;
  upgrade_questions: string[];
}

export const EVIDENCE_LABELS: Record<string, string> = {
  strong: "Strong — a specific, traceable instance",
  moderate: "Moderate — real but general context",
  light: "Light — asserted with no example yet",
};

export const TIER_LABELS: Record<number, string> = {
  1: "Tier 1 — Quantified outcome",
  2: "Tier 2 — Quantified range",
  3: "Tier 3 — Qualitative outcome",
  4: "Tier 4 — Capability/responsibility, no outcome",
  5: "Tier 5 — Vague trait claim",
};

export function AddFactViaAI({
  chapters,
  onDraft,
  onAccept,
  initialDraft,
  initialRawInput,
  initialChapterFactPool,
  onAccepted,
  onCancel,
}: {
  chapters: ChapterOption[];
  onDraft: (rawInput: string, chapterFactPool: string) => Promise<FactDraft>;
  onAccept: (draft: FactDraft, chapterFactPool: string, force: boolean) => Promise<FactCorrectionResponse>;
  initialDraft?: FactDraft;
  initialRawInput?: string;
  initialChapterFactPool?: string;
  onAccepted?: (result: FactCorrectionResponse) => void;
  onCancel?: () => void;
}) {
  const [open, setOpen] = useState(!!initialDraft);
  const [rawInput, setRawInput] = useState(initialRawInput ?? "");
  const [moreDetail, setMoreDetail] = useState("");
  const [chapterFactPool, setChapterFactPool] = useState(initialChapterFactPool ?? chapters[0]?.fact_pool ?? "");
  const [drafting, setDrafting] = useState(false);
  const [draft, setDraft] = useState<FactDraft | null>(initialDraft ?? null);
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState<FactCorrectionResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  async function handleDraft() {
    setDrafting(true);
    setErrorMsg(null);
    try {
      const d = await onDraft(rawInput, chapterFactPool);
      setDraft(d);
    } catch {
      setErrorMsg("Couldn't draft this — try rephrasing or adding more detail.");
    } finally {
      setDrafting(false);
    }
  }

  async function handleTryAgain() {
    // Fold the added detail into the base description (not replace it) so
    // repeated retries keep accumulating context instead of losing what
    // was already said.
    const combined = moreDetail.trim() ? `${rawInput}\n\n${moreDetail.trim()}` : rawInput;
    setDrafting(true);
    setErrorMsg(null);
    try {
      const d = await onDraft(combined, chapterFactPool);
      setRawInput(combined);
      setMoreDetail("");
      setDraft(d);
    } catch {
      setErrorMsg("Couldn't redraft this — try rephrasing.");
    } finally {
      setDrafting(false);
    }
  }

  function updateDraftField<K extends keyof FactDraft>(key: K, value: FactDraft[K]) {
    setDraft((d) => (d ? { ...d, [key]: value } : d));
  }

  function removeDraftTheme(t: string) {
    setDraft((d) => {
      if (!d) return d;
      const { [t]: _removed, ...rest } = d.theme_rationale;
      return { ...d, themes: d.themes.filter((x) => x !== t), theme_rationale: rest };
    });
  }

  async function submit(force: boolean) {
    if (!draft) return;
    setSaving(true);
    setErrorMsg(null);
    try {
      const r = await onAccept(draft, chapterFactPool, force);
      if (r.success) {
        setConfirm(null);
        if (onAccepted) {
          onAccepted(r);
        } else {
          setSuccessMsg("Added. It'll show up in your Facts list, and can be cited by a future bullet.");
        }
        return;
      }
      if (r.can_apply === false) {
        setErrorMsg((r.errors ?? []).map((e) => e.message).join("; ") || "Could not add this.");
        return;
      }
      if (r.requires_acknowledgment) {
        setConfirm(r);
        return;
      }
    } catch {
      setErrorMsg("Something went wrong saving this.");
    } finally {
      setSaving(false);
    }
  }

  function reset() {
    setOpen(false);
    setRawInput("");
    setMoreDetail("");
    setDraft(null);
    setConfirm(null);
    setErrorMsg(null);
    setSuccessMsg(null);
  }

  const handleCancel = onCancel ?? reset;

  if (!open) {
    return (
      <button className={pStyles.btnUpdate} onClick={() => setOpen(true)}>
        + Add a fact via AI
      </button>
    );
  }

  if (successMsg) {
    return (
      <div className={pStyles.bulletCard}>
        <p className={pStyles.bulletText}>{successMsg}</p>
        <button className={pStyles.btnEdit} onClick={reset}>Add another</button>
      </div>
    );
  }

  return (
    <div className={pStyles.bulletCard} style={{ padding: "0.75rem" }}>
      {!draft ? (
        <>
          <label className={styles.label}>
            Chapter
            <select
              className={styles.input}
              value={chapterFactPool}
              onChange={(e) => setChapterFactPool(e.target.value)}
            >
              {chapters.map((c) => (
                <option key={c.fact_pool} value={c.fact_pool}>{c.label}</option>
              ))}
            </select>
          </label>
          <label className={styles.label}>
            Describe what happened, in your own words
            <textarea
              className={pStyles.bulletEditArea}
              rows={4}
              value={rawInput}
              onChange={(e) => setRawInput(e.target.value)}
              placeholder="e.g. I trained two new techs on our digital radiography system after we upgraded from film..."
            />
          </label>
          {errorMsg && <p className={pStyles.issueText}>{errorMsg}</p>}
          <div className={pStyles.bulletActions}>
            <button className={pStyles.btnSave} onClick={handleDraft} disabled={drafting || !rawInput.trim()}>
              {drafting ? "Drafting…" : "Draft with AI"}
            </button>
            <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          <label className={styles.label}>
            Title
            <input className={styles.input} value={draft.title} onChange={(e) => updateDraftField("title", e.target.value)} />
          </label>
          <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
            {TIER_LABELS[draft.outcome_tier] || `Tier ${draft.outcome_tier}`}
          </p>
          <label className={styles.label}>
            Verified facts (one per line)
            <textarea
              className={pStyles.bulletEditArea}
              rows={4}
              value={draft.verified_facts.join("\n")}
              onChange={(e) => updateDraftField("verified_facts", e.target.value.split("\n"))}
            />
          </label>
          <label className={styles.label}>
            Verified metrics (one per line, leave empty if nothing was actually quantified)
            <textarea
              className={pStyles.bulletEditArea}
              rows={2}
              value={draft.verified_metrics.join("\n")}
              onChange={(e) => updateDraftField("verified_metrics", e.target.value.split("\n").filter((s) => s.trim()))}
            />
          </label>
          <label className={styles.label}>
            Mechanism (what happened)
            <textarea
              className={pStyles.bulletEditArea}
              rows={2}
              value={draft.mechanism_arc}
              onChange={(e) => updateDraftField("mechanism_arc", e.target.value)}
            />
          </label>
          <label className={styles.label}>
            Narrative anchor (the judgment/why, if any)
            <textarea
              className={pStyles.bulletEditArea}
              rows={2}
              value={draft.narrative_anchor}
              onChange={(e) => updateDraftField("narrative_anchor", e.target.value)}
            />
          </label>
          <div className={pStyles.skillChips}>
            {draft.themes.map((t) => (
              <span key={t} className={pStyles.skillChip} title={draft.theme_rationale[t] || ""}>
                {t}
                <button type="button" onClick={() => removeDraftTheme(t)} style={{ marginLeft: 6, cursor: "pointer" }} aria-label={`Remove ${t}`}>×</button>
              </span>
            ))}
          </div>

          {!confirm && draft.upgrade_questions.length > 0 && (
            <div style={{ marginTop: 8 }}>
              <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
                Answering any of these could strengthen this fact (optional):
              </p>
              <ul>
                {draft.upgrade_questions.map((q, i) => (
                  <li key={i} className={pStyles.bulletText}>{q}</li>
                ))}
              </ul>
            </div>
          )}
          {!confirm && (
            <label className={styles.label} style={{ marginTop: 8 }}>
              Not quite right? Add more detail and try again
              <textarea
                className={pStyles.bulletEditArea}
                rows={2}
                value={moreDetail}
                onChange={(e) => setMoreDetail(e.target.value)}
                placeholder="e.g. it was actually three techs, not two, and I also updated the training checklist afterward..."
              />
            </label>
          )}

          {confirm && (
            <div className={pStyles.issueBox}>
              {(confirm.issues ?? []).map((iss, i) => (
                <p key={i} className={pStyles.issueText}><strong>{iss.type}:</strong> {iss.description}</p>
              ))}
              <button className={pStyles.btnSave} onClick={() => submit(true)} disabled={saving}>
                {saving ? "Saving…" : "Save anyway"}
              </button>
            </div>
          )}
          {errorMsg && <p className={pStyles.issueText}>{errorMsg}</p>}

          {!confirm && (
            <div className={pStyles.bulletActions}>
              <button className={pStyles.btnSave} onClick={() => submit(false)} disabled={saving}>
                {saving ? "Saving…" : "Accept"}
              </button>
              <button className={pStyles.btnEdit} onClick={handleTryAgain} disabled={drafting}>
                {drafting ? "Redrafting…" : "Try again"}
              </button>
              <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export function AddBulletViaAI({
  chapters,
  factSections,
  onDraft,
  onAccept,
  initialDraft,
  initialFactIds,
  initialChapterBulletPool,
  onAccepted,
  onCancel,
}: {
  chapters: ChapterOption[];
  factSections: FactSection[];
  onDraft: (factIds: string[], chapterBulletPool: string) => Promise<BulletDraft>;
  onAccept: (draft: BulletDraft, factIds: string[], chapterBulletPool: string, force: boolean) => Promise<FactCorrectionResponse>;
  initialDraft?: BulletDraft;
  initialFactIds?: string[];
  initialChapterBulletPool?: string;
  onAccepted?: (result: FactCorrectionResponse) => void;
  onCancel?: () => void;
}) {
  const [open, setOpen] = useState(!!initialDraft);
  const [selectedFactIds, setSelectedFactIds] = useState<string[]>(initialFactIds ?? []);
  const [chapterBulletPool, setChapterBulletPool] = useState(initialChapterBulletPool ?? chapters[0]?.bullet_pool ?? "");
  const [drafting, setDrafting] = useState(false);
  const [draft, setDraft] = useState<BulletDraft | null>(initialDraft ?? null);
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState<FactCorrectionResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  function toggleFact(id: string) {
    setSelectedFactIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  async function handleDraft() {
    setDrafting(true);
    setErrorMsg(null);
    try {
      const d = await onDraft(selectedFactIds, chapterBulletPool);
      setDraft(d);
    } catch {
      setErrorMsg("Couldn't draft this — try a different combination of facts.");
    } finally {
      setDrafting(false);
    }
  }

  async function submit(force: boolean) {
    if (!draft || !draft.bullet) return;
    setSaving(true);
    setErrorMsg(null);
    try {
      const r = await onAccept(draft, selectedFactIds, chapterBulletPool, force);
      if (r.success) {
        setConfirm(null);
        if (onAccepted) {
          onAccepted(r);
        } else {
          setSuccessMsg("Added. It'll show up in your Resume Bullets list.");
        }
        return;
      }
      if (r.can_apply === false) {
        setErrorMsg((r.errors ?? []).map((e) => e.message).join("; ") || "Could not add this.");
        return;
      }
      if (r.requires_acknowledgment) {
        setConfirm(r);
        return;
      }
    } catch {
      setErrorMsg("Something went wrong saving this.");
    } finally {
      setSaving(false);
    }
  }

  function reset() {
    setOpen(false);
    setSelectedFactIds([]);
    setDraft(null);
    setConfirm(null);
    setErrorMsg(null);
    setSuccessMsg(null);
  }

  const handleCancel = onCancel ?? reset;

  if (!open) {
    return (
      <button className={pStyles.btnUpdate} onClick={() => setOpen(true)}>
        + Add a bullet via AI
      </button>
    );
  }

  if (successMsg) {
    return (
      <div className={pStyles.bulletCard}>
        <p className={pStyles.bulletText}>{successMsg}</p>
        <button className={pStyles.btnEdit} onClick={reset}>Add another</button>
      </div>
    );
  }

  return (
    <div className={pStyles.bulletCard} style={{ padding: "0.75rem" }}>
      {!draft ? (
        <>
          <label className={styles.label}>
            Chapter
            <select className={styles.input} value={chapterBulletPool} onChange={(e) => setChapterBulletPool(e.target.value)}>
              {chapters.map((c) => (
                <option key={c.bullet_pool} value={c.bullet_pool}>{c.label}</option>
              ))}
            </select>
          </label>
          <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
            Select the fact(s) this bullet is built from — pick more than one if they together
            describe the same achievement.
          </p>
          {factSections.map((sec) => (
            <div key={sec.section}>
              <div className={pStyles.bulletSectionLabel}>{sec.label}</div>
              {sec.facts.map((f) => (
                <label key={f.id} className={pStyles.bulletText} style={{ display: "block" }}>
                  <input
                    type="checkbox"
                    checked={selectedFactIds.includes(f.id)}
                    onChange={() => toggleFact(f.id)}
                    style={{ marginRight: 6 }}
                  />
                  {f.title}
                </label>
              ))}
            </div>
          ))}
          {errorMsg && <p className={pStyles.issueText}>{errorMsg}</p>}
          <div className={pStyles.bulletActions}>
            <button className={pStyles.btnSave} onClick={handleDraft} disabled={drafting || selectedFactIds.length === 0}>
              {drafting ? "Drafting…" : "Draft with AI"}
            </button>
            <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
          </div>
        </>
      ) : draft.coherence_concern ? (
        <>
          <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
            These facts don't combine into one strong bullet:
          </p>
          <p className={pStyles.bulletText}>{draft.coherence_concern}</p>
          <div className={pStyles.bulletActions}>
            <button className={pStyles.btnEdit} onClick={() => setDraft(null)}>Choose different facts</button>
            <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          {draft.theme_overlap_warning && (
            <p className={pStyles.issueText}>{draft.theme_overlap_warning}</p>
          )}
          <label className={styles.label}>
            Title
            <input
              className={styles.input}
              value={draft.title ?? ""}
              onChange={(e) => setDraft((d) => (d ? { ...d, title: e.target.value } : d))}
            />
          </label>
          <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
            {draft.outcome_tier ? TIER_LABELS[draft.outcome_tier] || `Tier ${draft.outcome_tier}` : ""}
          </p>
          <label className={styles.label}>
            Bullet
            <textarea
              className={pStyles.bulletEditArea}
              rows={3}
              value={draft.bullet ?? ""}
              onChange={(e) => setDraft((d) => (d ? { ...d, bullet: e.target.value } : d))}
            />
          </label>
          {draft.source_evidence && draft.source_evidence.length > 0 && (
            <details>
              <summary className={pStyles.issueText} style={{ fontStyle: "normal", cursor: "pointer" }}>
                Grounding — what this bullet is based on ({draft.source_evidence.length} citation(s))
              </summary>
              <ul>
                {draft.source_evidence.map((se, i) => (
                  <li key={i} className={pStyles.bulletText}>[{se.fact_id}] "{se.excerpt}"</li>
                ))}
              </ul>
            </details>
          )}
          {draft.grounding_warning && (
            <p className={pStyles.issueText}>
              Note: {draft.grounding_warning.length} citation(s) could not be automatically verified against the selected facts — review before accepting.
            </p>
          )}
          <div className={pStyles.skillChips}>
            {(draft.themes ?? []).map((t) => (
              <span key={t} className={pStyles.skillChip} title={draft.theme_rationale[t] || ""}>{t}</span>
            ))}
          </div>

          {confirm && (
            <div className={pStyles.issueBox}>
              {(confirm.issues ?? []).map((iss, i) => (
                <p key={i} className={pStyles.issueText}><strong>{iss.type}:</strong> {iss.description}</p>
              ))}
              <button className={pStyles.btnSave} onClick={() => submit(true)} disabled={saving}>
                {saving ? "Saving…" : "Save anyway"}
              </button>
            </div>
          )}
          {errorMsg && <p className={pStyles.issueText}>{errorMsg}</p>}

          {!confirm && (
            <div className={pStyles.bulletActions}>
              <button className={pStyles.btnSave} onClick={() => submit(false)} disabled={saving}>
                {saving ? "Saving…" : "Accept"}
              </button>
              <button className={pStyles.btnEdit} onClick={handleDraft} disabled={drafting}>
                {drafting ? "Redrafting…" : "Try again"}
              </button>
              <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export function AddArcViaAI({
  chapters,
  factSections,
  onDraft,
  onAccept,
  initialDraft,
  initialFactIds,
  initialChapterId,
  onAccepted,
  onCancel,
}: {
  chapters: ChapterOption[];
  factSections: FactSection[];
  onDraft: (factIds: string[], chapterId: string) => Promise<ArcDraft>;
  onAccept: (draft: ArcDraft, factIds: string[], chapterId: string, force: boolean) => Promise<FactCorrectionResponse>;
  initialDraft?: ArcDraft;
  initialFactIds?: string[];
  initialChapterId?: string;
  onAccepted?: (result: FactCorrectionResponse) => void;
  onCancel?: () => void;
}) {
  // Arcs need 2+ facts (a single fact isn't an arc), so — unlike
  // AddBulletViaAI, which needs only 1+ — a chapter with fewer than 2
  // active facts is a guaranteed dead end: selectable, but "Draft with
  // AI" could never un-disable. Filtered out of the dropdown entirely
  // rather than shown and left broken.
  const eligibleChapters = chapters.filter((c) => {
    const sec = factSections.find((s) => s.section === c.fact_pool);
    return (sec?.facts.length ?? 0) >= 2;
  });

  const [open, setOpen] = useState(!!initialDraft);
  const [selectedFactIds, setSelectedFactIds] = useState<string[]>(initialFactIds ?? []);
  const [chapterId, setChapterId] = useState(initialChapterId ?? eligibleChapters[0]?.id ?? "");
  const [drafting, setDrafting] = useState(false);
  const [draft, setDraft] = useState<ArcDraft | null>(initialDraft ?? null);
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState<FactCorrectionResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Unlike AddBulletViaAI's fact list (checked directly — it shows every
  // chapter's facts regardless of the chapter dropdown), this list is
  // filtered to the selected chapter only. Arcs are constrained to facts
  // within one chapter (chapter-dependent scoring signals have no clean
  // rule for a cross-chapter arc), so the picker can't inherit bullets'
  // looser assumption. Filtering to one chapter also means the
  // per-section label heading AddBulletViaAI shows would just repeat the
  // dropdown's own selection — omitted here on purpose.
  const selectedChapter = chapters.find((c) => c.id === chapterId);
  const chapterFacts = factSections.find((s) => s.section === selectedChapter?.fact_pool)?.facts ?? [];

  function toggleFact(id: string) {
    setSelectedFactIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  function handleChapterChange(id: string) {
    setChapterId(id);
    setSelectedFactIds([]); // facts belong to the old chapter — clear rather than leave a stale, hidden selection
  }

  async function handleDraft() {
    setDrafting(true);
    setErrorMsg(null);
    try {
      const d = await onDraft(selectedFactIds, chapterId);
      setDraft(d);
    } catch {
      setErrorMsg("Couldn't draft this — try a different combination of facts.");
    } finally {
      setDrafting(false);
    }
  }

  async function submit(force: boolean) {
    if (!draft || !draft.connective_synthesis) return;
    setSaving(true);
    setErrorMsg(null);
    try {
      const r = await onAccept(draft, selectedFactIds, chapterId, force);
      if (r.success) {
        setConfirm(null);
        if (onAccepted) {
          onAccepted(r);
        } else {
          setSuccessMsg("Added. It'll show up in your Story Arcs list.");
        }
        return;
      }
      if (r.can_apply === false) {
        setErrorMsg((r.errors ?? []).map((e) => e.message).join("; ") || "Could not add this.");
        return;
      }
      if (r.requires_acknowledgment) {
        setConfirm(r);
        return;
      }
    } catch {
      setErrorMsg("Something went wrong saving this.");
    } finally {
      setSaving(false);
    }
  }

  function reset() {
    setOpen(false);
    setSelectedFactIds([]);
    setDraft(null);
    setConfirm(null);
    setErrorMsg(null);
    setSuccessMsg(null);
  }

  const handleCancel = onCancel ?? reset;

  if (!open) {
    return (
      <button
        className={pStyles.btnUpdate}
        onClick={() => setOpen(true)}
        disabled={eligibleChapters.length === 0}
        title={eligibleChapters.length === 0 ? "Needs a chapter with at least 2 facts" : undefined}
      >
        + Add a story arc via AI
      </button>
    );
  }

  if (successMsg) {
    return (
      <div className={pStyles.bulletCard}>
        <p className={pStyles.bulletText}>{successMsg}</p>
        <button className={pStyles.btnEdit} onClick={reset}>Add another</button>
      </div>
    );
  }

  return (
    <div className={pStyles.bulletCard} style={{ padding: "0.75rem" }}>
      {!draft ? (
        <>
          <label className={styles.label}>
            Chapter
            <select className={styles.input} value={chapterId} onChange={(e) => handleChapterChange(e.target.value)}>
              {eligibleChapters.map((c) => (
                <option key={c.id} value={c.id}>{c.label}</option>
              ))}
            </select>
          </label>
          <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
            Select 2 or more facts from this chapter that tell one connected story — pick facts
            where one sets up or builds on the other, not just facts that happen to be related.
          </p>
          {chapterFacts.map((f) => (
            <label key={f.id} className={pStyles.bulletText} style={{ display: "block" }}>
              <input
                type="checkbox"
                checked={selectedFactIds.includes(f.id)}
                onChange={() => toggleFact(f.id)}
                style={{ marginRight: 6 }}
              />
              {f.title}
            </label>
          ))}
          {errorMsg && <p className={pStyles.issueText}>{errorMsg}</p>}
          <div className={pStyles.bulletActions}>
            <button className={pStyles.btnSave} onClick={handleDraft} disabled={drafting || selectedFactIds.length < 2}>
              {drafting ? "Drafting…" : "Draft with AI"}
            </button>
            <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
          </div>
        </>
      ) : draft.coherence_concern ? (
        <>
          <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
            These facts don't form one throughline:
          </p>
          <p className={pStyles.bulletText}>{draft.coherence_concern}</p>
          <div className={pStyles.bulletActions}>
            <button className={pStyles.btnEdit} onClick={() => setDraft(null)}>Choose different facts</button>
            <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          {draft.theme_overlap_warning && (
            <p className={pStyles.issueText}>{draft.theme_overlap_warning}</p>
          )}
          <label className={styles.label}>
            Title
            <input
              className={styles.input}
              value={draft.title ?? ""}
              onChange={(e) => setDraft((d) => (d ? { ...d, title: e.target.value } : d))}
            />
          </label>
          <label className={styles.label}>
            Connective synthesis (the throughline — used only for cover letters)
            <textarea
              className={pStyles.bulletEditArea}
              rows={6}
              value={draft.connective_synthesis ?? ""}
              onChange={(e) => setDraft((d) => (d ? { ...d, connective_synthesis: e.target.value } : d))}
            />
          </label>
          {draft.source_evidence && draft.source_evidence.length > 0 && (
            <details>
              <summary className={pStyles.issueText} style={{ fontStyle: "normal", cursor: "pointer" }}>
                Grounding — what this arc is based on ({draft.source_evidence.length} citation(s))
              </summary>
              <ul>
                {draft.source_evidence.map((se, i) => (
                  <li key={i} className={pStyles.bulletText}>[{se.fact_id}] "{se.excerpt}"</li>
                ))}
              </ul>
            </details>
          )}
          {draft.grounding_warning && (
            <p className={pStyles.issueText}>
              Note: {draft.grounding_warning.length} citation(s) could not be automatically verified against the selected facts — review before accepting.
            </p>
          )}
          <div className={pStyles.skillChips}>
            {(draft.themes ?? []).map((t) => (
              <span key={t} className={pStyles.skillChip} title={draft.theme_rationale[t] || ""}>{t}</span>
            ))}
          </div>

          {confirm && (
            <div className={pStyles.issueBox}>
              {(confirm.issues ?? []).map((iss, i) => (
                <p key={i} className={pStyles.issueText}><strong>{iss.type}:</strong> {iss.description}</p>
              ))}
              <button className={pStyles.btnSave} onClick={() => submit(true)} disabled={saving}>
                {saving ? "Saving…" : "Save anyway"}
              </button>
            </div>
          )}
          {errorMsg && <p className={pStyles.issueText}>{errorMsg}</p>}

          {!confirm && (
            <div className={pStyles.bulletActions}>
              <button className={pStyles.btnSave} onClick={() => submit(false)} disabled={saving}>
                {saving ? "Saving…" : "Accept"}
              </button>
              <button className={pStyles.btnEdit} onClick={handleDraft} disabled={drafting}>
                {drafting ? "Redrafting…" : "Try again"}
              </button>
              <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export function AddSkillViaAI({
  factSections,
  onDraft,
  onAccept,
  initialDraft,
  initialRawInput,
  initialLinkedFactId,
  onAccepted,
  onCancel,
}: {
  factSections: FactSection[];
  onDraft: (rawInput: string, linkedFactId: string | null) => Promise<SkillDraft>;
  onAccept: (draft: SkillDraft, force: boolean) => Promise<FactCorrectionResponse>;
  initialDraft?: SkillDraft;
  initialRawInput?: string;
  initialLinkedFactId?: string | null;
  onAccepted?: (result: FactCorrectionResponse) => void;
  onCancel?: () => void;
}) {
  const [open, setOpen] = useState(!!initialDraft);
  const [rawInput, setRawInput] = useState(initialRawInput ?? "");
  const [linkedFactId, setLinkedFactId] = useState<string>(initialLinkedFactId ?? "");
  const [drafting, setDrafting] = useState(false);
  const [draft, setDraft] = useState<SkillDraft | null>(initialDraft ?? null);
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState<FactCorrectionResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  async function handleDraft() {
    setDrafting(true);
    setErrorMsg(null);
    try {
      const d = await onDraft(rawInput, linkedFactId || null);
      setDraft(d);
    } catch {
      setErrorMsg("Couldn't draft this — try rephrasing or adding more detail.");
    } finally {
      setDrafting(false);
    }
  }

  function updateDraftField<K extends keyof SkillDraft>(key: K, value: SkillDraft[K]) {
    setDraft((d) => (d ? { ...d, [key]: value } : d));
  }

  async function submit(force: boolean) {
    if (!draft) return;
    setSaving(true);
    setErrorMsg(null);
    try {
      const r = await onAccept(draft, force);
      if (r.success) {
        setConfirm(null);
        if (onAccepted) {
          onAccepted(r);
        } else {
          setSuccessMsg("Added. It'll show up in your Skills Catalog.");
        }
        return;
      }
      if (r.can_apply === false) {
        setErrorMsg((r.errors ?? []).map((e) => e.message).join("; ") || "Could not add this.");
        return;
      }
      if (r.requires_acknowledgment) {
        setConfirm(r);
        return;
      }
    } catch {
      setErrorMsg("Something went wrong saving this.");
    } finally {
      setSaving(false);
    }
  }

  function reset() {
    setOpen(false);
    setRawInput("");
    setLinkedFactId("");
    setDraft(null);
    setConfirm(null);
    setErrorMsg(null);
    setSuccessMsg(null);
  }

  const handleCancel = onCancel ?? reset;

  if (!open) {
    return (
      <button className={pStyles.btnUpdate} onClick={() => setOpen(true)}>
        + Add a skill via AI
      </button>
    );
  }

  if (successMsg) {
    return (
      <div className={pStyles.bulletCard}>
        <p className={pStyles.bulletText}>{successMsg}</p>
        <button className={pStyles.btnEdit} onClick={reset}>Add another</button>
      </div>
    );
  }

  const allFacts = factSections.flatMap((sec) => sec.facts);

  return (
    <div className={pStyles.bulletCard} style={{ padding: "0.75rem" }}>
      {!draft ? (
        <>
          <label className={styles.label}>
            Describe the skill or capability, in your own words
            <textarea
              className={pStyles.bulletEditArea}
              rows={3}
              value={rawInput}
              onChange={(e) => setRawInput(e.target.value)}
              placeholder="e.g. I'm comfortable writing SQL queries to pull and join data across a few tables..."
            />
          </label>
          <label className={styles.label}>
            Link an existing fact for stronger grounding (optional)
            <select className={styles.input} value={linkedFactId} onChange={(e) => setLinkedFactId(e.target.value)}>
              <option value="">— None —</option>
              {allFacts.map((f) => (
                <option key={f.id} value={f.id}>{f.title}</option>
              ))}
            </select>
          </label>
          {errorMsg && <p className={pStyles.issueText}>{errorMsg}</p>}
          <div className={pStyles.bulletActions}>
            <button className={pStyles.btnSave} onClick={handleDraft} disabled={drafting || !rawInput.trim()}>
              {drafting ? "Drafting…" : "Draft with AI"}
            </button>
            <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          <label className={styles.label}>
            Skill phrase (this is what appears on your resume)
            <input className={styles.input} value={draft.display_phrase} onChange={(e) => updateDraftField("display_phrase", e.target.value)} />
          </label>
          <label className={styles.label}>
            Type
            <select className={styles.input} value={draft.skill_type} onChange={(e) => updateDraftField("skill_type", e.target.value)}>
              {["method", "tool", "technical", "domain"].map((t) => (
                <option key={t} value={t}>{t.charAt(0).toUpperCase() + t.slice(1)}</option>
              ))}
            </select>
          </label>
          <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
            {EVIDENCE_LABELS[draft.evidence_level] || draft.evidence_level}
          </p>
          {draft.evidence_level === "light" && (
            <p className={pStyles.issueText}>
              Light-evidence skills still get saved — they're kept off the resume for now (Developing bucket) but still count for keyword matching.
            </p>
          )}
          <label className={styles.label}>
            Tags (comma-separated, used for JD/bullet matching)
            <input
              className={styles.input}
              value={draft.tags.join(", ")}
              onChange={(e) => updateDraftField("tags", e.target.value.split(",").map((s) => s.trim()).filter(Boolean))}
            />
          </label>
          <label className={styles.label}>
            Justification
            <textarea
              className={pStyles.bulletEditArea}
              rows={2}
              value={draft.justification}
              onChange={(e) => updateDraftField("justification", e.target.value)}
            />
          </label>

          {!confirm && draft.upgrade_questions.length > 0 && (
            <div style={{ marginTop: 8 }}>
              <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
                Answering this could strengthen this skill (optional):
              </p>
              <ul>
                {draft.upgrade_questions.map((q, i) => (
                  <li key={i} className={pStyles.bulletText}>{q}</li>
                ))}
              </ul>
            </div>
          )}

          {confirm && (
            <div className={pStyles.issueBox}>
              {(confirm.issues ?? []).map((iss, i) => (
                <p key={i} className={pStyles.issueText}><strong>{iss.type}:</strong> {iss.description}</p>
              ))}
              <button className={pStyles.btnSave} onClick={() => submit(true)} disabled={saving}>
                {saving ? "Saving…" : "Save anyway"}
              </button>
            </div>
          )}
          {errorMsg && <p className={pStyles.issueText}>{errorMsg}</p>}

          {!confirm && (
            <div className={pStyles.bulletActions}>
              <button className={pStyles.btnSave} onClick={() => submit(false)} disabled={saving}>
                {saving ? "Saving…" : "Accept"}
              </button>
              <button className={pStyles.btnEdit} onClick={handleDraft} disabled={drafting}>
                {drafting ? "Redrafting…" : "Try again"}
              </button>
              <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
