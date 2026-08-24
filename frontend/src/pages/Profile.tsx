import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import styles from "./Page.module.css";
import pStyles from "./Profile.module.css";
import type {
  ChapterOption,
  FactItem,
  FactSection,
  FactCorrectionResponse,
  FactDraft,
  BulletDraft,
  SkillDraft,
  ArcDraft,
} from "../components/SelfServeDrafting";
import {
  AddFactViaAI,
  AddBulletViaAI,
  AddSkillViaAI,
  AddArcViaAI,
} from "../components/SelfServeDrafting";

interface ProfileData {
  user_id: number;
  username: string;
  identity: {
    name: string;
    email: string;
    phone: string;
    location: string;
    linkedin: string;
  };
  onboarding_complete: boolean;
}

interface SkillItem {
  display_phrase: string;
  active: boolean;
}

interface SkillCategory {
  category: string;
  tools: SkillItem[];
  status: "safe" | "developing";
}

interface BulletItem {
  id: string;
  title: string;
  bullet: string;
  original: string;
  status: string;
  overridden: boolean;
}

interface BulletSection {
  section: string;
  bullets: BulletItem[];
}

interface ArcItem {
  id: string;
  title: string;
  connective_synthesis: string;
  source_facts: string[];
  themes: string[];
  theme_rationale: Record<string, string>;
  metrics: string[];
  retired: boolean;
}

interface ArcSection {
  section: string;
  label: string;
  arcs: ArcItem[];
}

const SECTION_LABELS: Record<string, string> = {
  ai_projects: "AI & Technology",
  franchise_ops: "Franchise Operations",
  logistics: "Logistics",
};

type Tab = "identity" | "skills" | "bullets" | "facts" | "arcs";

function BulletRow({
  bullet,
  onSave,
  onRetire,
}: {
  bullet: BulletItem;
  onSave: (id: string, text: string) => Promise<void>;
  onRetire: (id: string, currentText: string, retired: boolean) => Promise<void>;
}) {
  const [expanded, setExpanded] = useState(false);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(bullet.bullet);
  const [saving, setSaving] = useState(false);
  const [retiring, setRetiring] = useState(false);
  const areaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    setText(bullet.bullet);
  }, [bullet.bullet]);

  function startEdit() {
    setEditing(true);
    setTimeout(() => areaRef.current?.focus(), 0);
  }

  async function handleSave() {
    setSaving(true);
    await onSave(bullet.id, text);
    setSaving(false);
    setEditing(false);
  }

  function handleCancel() {
    setText(bullet.bullet);
    setEditing(false);
  }

  async function handleReset() {
    setSaving(true);
    await onSave(bullet.id, "");
    setText(bullet.original);
    setSaving(false);
    setEditing(false);
  }

  const retired = bullet.status === "retired";

  async function handleRetireToggle() {
    setRetiring(true);
    await onRetire(bullet.id, bullet.bullet, !retired);
    setRetiring(false);
  }

  return (
    <div className={`${pStyles.bulletCard} ${retired ? pStyles.bulletRetired : ""}`}>
      <div className={pStyles.bulletCardHeader} onClick={() => !editing && setExpanded((v) => !v)}>
        <div className={pStyles.bulletMeta}>
          <span className={pStyles.bulletTitle}>{bullet.title}</span>
          {retired && <span className={pStyles.retiredBadge}>retired</span>}
          {bullet.overridden && !retired && <span className={pStyles.overrideBadge}>edited</span>}
        </div>
        <span className={pStyles.expandIcon}>{expanded ? "▲" : "▼"}</span>
      </div>

      {expanded && (
        <div className={pStyles.bulletBody}>
          {editing ? (
            <>
              <textarea
                ref={areaRef}
                className={pStyles.bulletEditArea}
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={4}
              />
              <div className={pStyles.bulletActions}>
                <button className={pStyles.btnSave} onClick={handleSave} disabled={saving}>
                  {saving ? "Saving…" : "Save"}
                </button>
                <button className={pStyles.btnCancel} onClick={handleCancel}>Cancel</button>
                {bullet.overridden && (
                  <button className={pStyles.btnReset} onClick={handleReset} disabled={saving}>
                    Reset to original
                  </button>
                )}
              </div>
            </>
          ) : (
            <>
              <p className={pStyles.bulletText}>{text}</p>
              <div className={pStyles.bulletActions}>
                {!retired && (
                  <button className={pStyles.btnEdit} onClick={startEdit}>Edit</button>
                )}
                <button className={pStyles.btnEdit} onClick={handleRetireToggle} disabled={retiring}>
                  {retiring ? "Saving…" : retired ? "Restore" : "Retire"}
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function FactCard({
  fact,
  existingThemes,
  onSaveThemes,
  onRetire,
}: {
  fact: FactItem;
  existingThemes: string[];
  onSaveThemes: (id: string, themes: string[], newThemeReasons: Record<string, string>, force: boolean) => Promise<FactCorrectionResponse>;
  onRetire: (id: string, retired: boolean, force: boolean) => Promise<FactCorrectionResponse>;
}) {
  const [expanded, setExpanded] = useState(false);
  const [editing, setEditing] = useState(false);
  const [themes, setThemes] = useState(fact.themes);
  const [newTheme, setNewTheme] = useState("");
  const [newReason, setNewReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState<FactCorrectionResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retiring, setRetiring] = useState(false);
  const [retireConfirm, setRetireConfirm] = useState<FactCorrectionResponse | null>(null);
  const [retireError, setRetireError] = useState<string | null>(null);

  async function handleRetireToggle(force: boolean) {
    setRetiring(true);
    setRetireError(null);
    try {
      const r = await onRetire(fact.id, !fact.retired, force);
      if (r.success) {
        setRetireConfirm(null);
        return;
      }
      if (r.can_apply === false) {
        setRetireError((r.errors ?? []).map((e) => e.message).join("; ") || "Could not do this.");
        return;
      }
      if (r.requires_acknowledgment) {
        setRetireConfirm(r);
        return;
      }
    } catch {
      setRetireError("Something went wrong.");
    } finally {
      setRetiring(false);
    }
  }

  function startEdit() {
    setThemes(fact.themes);
    setNewTheme("");
    setNewReason("");
    setConfirm(null);
    setErrorMsg(null);
    setEditing(true);
  }

  function removeTheme(t: string) {
    setThemes((prev) => prev.filter((x) => x !== t));
  }

  function addTheme() {
    const t = newTheme.trim();
    if (!t || themes.includes(t)) return;
    setThemes((prev) => [...prev, t]);
    setNewTheme("");
    setNewReason("");
  }

  async function submit(force: boolean) {
    setSaving(true);
    setErrorMsg(null);
    try {
      const reasons: Record<string, string> = {};
      if (newReason.trim()) {
        // Only meaningful for a theme added this session, via the input above
        const added = themes.find((t) => !fact.themes.includes(t));
        if (added) reasons[added] = newReason.trim();
      }
      const r = await onSaveThemes(fact.id, themes, reasons, force);
      if (r.success) {
        setConfirm(null);
        setEditing(false);
        return;
      }
      if (r.can_apply === false) {
        setErrorMsg((r.errors ?? []).map((e) => e.message).join("; ") || "Could not save this.");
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

  return (
    <div className={`${pStyles.bulletCard} ${fact.retired ? pStyles.bulletRetired : ""}`}>
      <div className={pStyles.bulletCardHeader} onClick={() => !editing && setExpanded((v) => !v)}>
        <div className={pStyles.bulletMeta}>
          <span className={pStyles.bulletTitle}>{fact.title}</span>
          {fact.retired && <span className={pStyles.retiredBadge}>retired</span>}
        </div>
        <span className={pStyles.expandIcon}>{expanded ? "▲" : "▼"}</span>
      </div>

      {expanded && (
        <div className={pStyles.bulletBody}>
          {fact.verified_facts.length > 0 && (
            <ul>
              {fact.verified_facts.map((vf, i) => (
                <li key={i} className={pStyles.bulletText}>{vf}</li>
              ))}
            </ul>
          )}
          {fact.narrative_anchor && (
            <p className={pStyles.bulletText}>{fact.narrative_anchor}</p>
          )}

          {!editing ? (
            <>
              {fact.themes.length > 0 && (
                <div className={pStyles.skillChips}>
                  {fact.themes.map((t) => (
                    <span
                      key={t}
                      className={pStyles.skillChip}
                      title={fact.theme_rationale[t] || "No reason recorded (tagged before this feature existed)"}
                    >
                      {t}
                    </span>
                  ))}
                </div>
              )}
              <div className={pStyles.bulletActions}>
                <button className={pStyles.btnEdit} onClick={startEdit}>Edit themes</button>
                <button className={pStyles.btnEdit} onClick={() => handleRetireToggle(false)} disabled={retiring}>
                  {retiring ? "Saving…" : fact.retired ? "Restore" : "Retire"}
                </button>
              </div>
              {retireConfirm && (
                <div className={pStyles.issueBox}>
                  {(retireConfirm.warnings ?? []).map((w, i) => (
                    <p key={`rw${i}`} className={pStyles.issueText}>{w.message}</p>
                  ))}
                  {(retireConfirm.issues ?? []).map((iss, i) => (
                    <p key={`ri${i}`} className={pStyles.issueText}><strong>{iss.type}:</strong> {iss.description}</p>
                  ))}
                  <button className={pStyles.btnSave} onClick={() => handleRetireToggle(true)} disabled={retiring}>
                    {retiring ? "Saving…" : "Do it anyway"}
                  </button>
                </div>
              )}
              {retireError && <p className={pStyles.issueText}>{retireError}</p>}
            </>
          ) : (
            <>
              <div className={pStyles.skillChips}>
                {themes.map((t) => (
                  <span key={t} className={pStyles.skillChip}>
                    {t}
                    <button
                      type="button"
                      onClick={() => removeTheme(t)}
                      style={{ marginLeft: 6, cursor: "pointer" }}
                      aria-label={`Remove ${t}`}
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
              <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
                <input
                  className={styles.input}
                  placeholder="Add theme"
                  value={newTheme}
                  onChange={(e) => setNewTheme(e.target.value)}
                  list="existing-theme-vocabulary"
                />
                <input
                  className={styles.input}
                  placeholder="Why (optional)"
                  value={newReason}
                  onChange={(e) => setNewReason(e.target.value)}
                />
                <button type="button" className={pStyles.btnEdit} onClick={addTheme}>Add</button>
              </div>
              {existingThemes.length > 0 && (
                <p className={pStyles.issueText} style={{ marginTop: 4 }}>
                  Your existing themes (prefer reusing one of these): {existingThemes.filter((t) => !themes.includes(t)).join(", ")}
                </p>
              )}

              {confirm && (
                <div className={pStyles.issueBox}>
                  {(confirm.warnings ?? []).map((w, i) => (
                    <p key={`w${i}`} className={pStyles.issueText}>{w.message}</p>
                  ))}
                  {(confirm.issues ?? []).map((iss, i) => (
                    <p key={`i${i}`} className={pStyles.issueText}><strong>{iss.type}:</strong> {iss.description}</p>
                  ))}
                  <button className={pStyles.btnSave} onClick={() => submit(true)} disabled={saving}>
                    {saving ? "Saving…" : "Save anyway"}
                  </button>
                </div>
              )}
              {errorMsg && <p>{errorMsg}</p>}

              {!confirm && (
                <div className={pStyles.bulletActions}>
                  <button className={pStyles.btnSave} onClick={() => submit(false)} disabled={saving}>
                    {saving ? "Saving…" : "Save"}
                  </button>
                  <button className={pStyles.btnCancel} onClick={() => setEditing(false)}>Cancel</button>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

function ArcCard({
  arc,
  onRetire,
}: {
  arc: ArcItem;
  onRetire: (id: string, retired: boolean) => Promise<void>;
}) {
  const [expanded, setExpanded] = useState(false);
  const [retiring, setRetiring] = useState(false);

  async function handleRetireToggle() {
    setRetiring(true);
    await onRetire(arc.id, !arc.retired);
    setRetiring(false);
  }

  return (
    <div className={`${pStyles.bulletCard} ${arc.retired ? pStyles.bulletRetired : ""}`}>
      <div className={pStyles.bulletCardHeader} onClick={() => setExpanded((v) => !v)}>
        <div className={pStyles.bulletMeta}>
          <span className={pStyles.bulletTitle}>{arc.title}</span>
          {arc.retired && <span className={pStyles.retiredBadge}>retired</span>}
        </div>
        <span className={pStyles.expandIcon}>{expanded ? "▲" : "▼"}</span>
      </div>

      {expanded && (
        <div className={pStyles.bulletBody}>
          <p className={pStyles.bulletText}>{arc.connective_synthesis}</p>
          {arc.source_facts.length > 0 && (
            <p className={pStyles.issueText} style={{ fontStyle: "normal" }}>
              Built from {arc.source_facts.length} fact(s): {arc.source_facts.join(", ")}
            </p>
          )}
          {arc.themes.length > 0 && (
            <div className={pStyles.skillChips}>
              {arc.themes.map((t) => (
                <span key={t} className={pStyles.skillChip} title={arc.theme_rationale[t] || ""}>{t}</span>
              ))}
            </div>
          )}
          <div className={pStyles.bulletActions}>
            <button className={pStyles.btnEdit} onClick={handleRetireToggle} disabled={retiring}>
              {retiring ? "Saving…" : arc.retired ? "Restore" : "Retire"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export default function Profile() {
  const [activeTab, setActiveTab] = useState<Tab>("identity");
  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", phone: "", location: "", linkedin: "" });

  const [skillCats, setSkillCats] = useState<SkillCategory[]>([]);
  const [bulletSections, setBulletSections] = useState<BulletSection[]>([]);
  const [factSections, setFactSections] = useState<FactSection[]>([]);
  const [arcSections, setArcSections] = useState<ArcSection[]>([]);
  const [chapters, setChapters] = useState<ChapterOption[]>([]);
  const [existingThemes, setExistingThemes] = useState<string[]>([]);

  // "Build something new from this" pickers (bullet-drafting fact
  // checkboxes, skill-drafting's "link a fact" dropdown) must never offer
  // a retired fact — factSections itself stays retired-inclusive so the
  // Facts tab can show something to restore.
  const activeFactSections = factSections.map((sec) => ({
    ...sec,
    facts: sec.facts.filter((f) => !f.retired),
  }));

  useEffect(() => {
    api.get<ProfileData>("/profile/").then((p) => {
      setProfile(p);
      setForm({ ...p.identity });
    }).catch(() => {});
    api.get<{ categories: SkillCategory[] }>("/profile/skills-catalog")
      .then((r) => setSkillCats(r.categories))
      .catch(() => {});
    api.get<{ sections: BulletSection[] }>("/profile/bullets")
      .then((r) => setBulletSections(r.sections))
      .catch(() => {});
    api.get<{ sections: FactSection[] }>("/profile/facts")
      .then((r) => setFactSections(r.sections))
      .catch(() => {});
    api.get<{ sections: ArcSection[] }>("/profile/arcs")
      .then((r) => setArcSections(r.sections))
      .catch(() => {});
    api.get<{ chapters: ChapterOption[] }>("/profile/chapters")
      .then((r) => setChapters(r.chapters))
      .catch(() => {});
    api.get<{ themes: string[] }>("/profile/themes")
      .then((r) => setExistingThemes(r.themes))
      .catch(() => {});
  }, []);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setSaved(false);
    try {
      const updated = await api.patch<ProfileData>("/profile/identity", form);
      setProfile(updated);
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } finally {
      setSaving(false);
    }
  }

  async function handleBulletSave(id: string, text: string) {
    const result = await api.patch<{ id: string; text: string; overridden: boolean }>(
      `/profile/bullets/${id}`,
      { text }
    );
    setBulletSections((prev) =>
      prev.map((sec) => ({
        ...sec,
        bullets: sec.bullets.map((b) =>
          b.id === id
            ? { ...b, bullet: result.overridden ? result.text : b.original, overridden: result.overridden }
            : b
        ),
      }))
    );
  }

  async function handleBulletRetire(id: string, currentText: string, retired: boolean) {
    const result = await api.patch<{ id: string; retired: boolean }>(
      `/profile/bullets/${id}`,
      { text: currentText, retired }
    );
    setBulletSections((prev) =>
      prev.map((sec) => ({
        ...sec,
        bullets: sec.bullets.map((b) =>
          b.id === id ? { ...b, status: result.retired ? "retired" : "active" } : b
        ),
      }))
    );
  }

  async function handleFactThemesSave(
    id: string,
    themes: string[],
    newThemeReasons: Record<string, string>,
    force: boolean
  ): Promise<FactCorrectionResponse> {
    const result = await api.patch<FactCorrectionResponse>(`/profile/facts/${id}`, {
      themes,
      new_theme_reasons: newThemeReasons,
      force,
    });
    if (result.success) {
      setFactSections((prev) =>
        prev.map((sec) => ({
          ...sec,
          facts: sec.facts.map((f) =>
            f.id === id
              ? { ...f, themes: result.themes ?? f.themes, theme_rationale: result.theme_rationale ?? f.theme_rationale }
              : f
          ),
        }))
      );
    }
    return result;
  }

  async function handleFactRetire(id: string, retired: boolean, force: boolean): Promise<FactCorrectionResponse> {
    const result = await api.patch<FactCorrectionResponse>(`/profile/facts/${id}`, { retired, force });
    if (result.success) {
      setFactSections((prev) =>
        prev.map((sec) => ({
          ...sec,
          facts: sec.facts.map((f) => (f.id === id ? { ...f, retired: result.retired ?? retired } : f)),
        }))
      );
    }
    return result;
  }

  async function handleFactDraft(rawInput: string, chapterFactPool: string): Promise<FactDraft> {
    return api.post<FactDraft>("/profile/facts/draft", { raw_input: rawInput, chapter_fact_pool: chapterFactPool });
  }

  async function handleFactAccept(
    draft: FactDraft,
    chapterFactPool: string,
    force: boolean
  ): Promise<FactCorrectionResponse> {
    const result = await api.post<FactCorrectionResponse>("/profile/facts", {
      ...draft,
      chapter_fact_pool: chapterFactPool,
      force,
    });
    if (result.success) {
      const r = await api.get<{ sections: FactSection[] }>("/profile/facts");
      setFactSections(r.sections);
    }
    return result;
  }

  async function handleBulletDraft(factIds: string[], chapterBulletPool: string): Promise<BulletDraft> {
    return api.post<BulletDraft>("/profile/bullets/draft", { fact_ids: factIds, chapter_bullet_pool: chapterBulletPool });
  }

  async function handleBulletAccept(
    draft: BulletDraft,
    factIds: string[],
    chapterBulletPool: string,
    force: boolean
  ): Promise<FactCorrectionResponse> {
    const result = await api.post<FactCorrectionResponse>("/profile/bullets", {
      title: draft.title,
      bullet: draft.bullet,
      fact_ids: factIds,
      themes: draft.themes ?? [],
      theme_rationale: draft.theme_rationale,
      metrics: draft.metrics ?? [],
      chapter_bullet_pool: chapterBulletPool,
      force,
    });
    if (result.success) {
      const r = await api.get<{ sections: BulletSection[] }>("/profile/bullets");
      setBulletSections(r.sections);
    }
    return result;
  }

  async function handleSkillDraft(rawInput: string, linkedFactId: string | null): Promise<SkillDraft> {
    return api.post<SkillDraft>("/profile/skills/draft", { raw_input: rawInput, linked_fact_id: linkedFactId });
  }

  async function handleSkillAccept(draft: SkillDraft, force: boolean): Promise<FactCorrectionResponse> {
    const result = await api.post<FactCorrectionResponse>("/profile/skills", {
      display_phrase: draft.display_phrase,
      skill_type: draft.skill_type,
      tags: draft.tags,
      evidence_level: draft.evidence_level,
      justification: draft.justification,
      force,
    });
    if (result.success) {
      const r = await api.get<{ categories: SkillCategory[] }>("/profile/skills-catalog");
      setSkillCats(r.categories);
    }
    return result;
  }

  async function handleSkillRetire(displayPhrase: string, active: boolean) {
    await api.patch(`/profile/skills/${encodeURIComponent(displayPhrase)}`, { active });
    const r = await api.get<{ categories: SkillCategory[] }>("/profile/skills-catalog");
    setSkillCats(r.categories);
  }

  async function handleArcDraft(factIds: string[], chapterId: string): Promise<ArcDraft> {
    return api.post<ArcDraft>("/profile/arcs/draft", { fact_ids: factIds, chapter_id: chapterId });
  }

  async function handleArcAccept(
    draft: ArcDraft,
    factIds: string[],
    chapterId: string,
    force: boolean
  ): Promise<FactCorrectionResponse> {
    const result = await api.post<FactCorrectionResponse>("/profile/arcs", {
      title: draft.title,
      connective_synthesis: draft.connective_synthesis,
      fact_ids: factIds,
      chapter_id: chapterId,
      source_evidence: draft.source_evidence ?? [],
      themes: draft.themes ?? [],
      theme_rationale: draft.theme_rationale,
      metrics: draft.metrics ?? [],
      force,
    });
    if (result.success) {
      const r = await api.get<{ sections: ArcSection[] }>("/profile/arcs");
      setArcSections(r.sections);
    }
    return result;
  }

  async function handleArcRetire(id: string, retired: boolean) {
    const result = await api.patch<{ id: string; retired: boolean }>(`/profile/arcs/${id}`, { retired });
    setArcSections((prev) =>
      prev.map((sec) => ({
        ...sec,
        arcs: sec.arcs.map((a) => (a.id === id ? { ...a, retired: result.retired } : a)),
      }))
    );
  }

  const TABS: { id: Tab; label: string }[] = [
    { id: "identity", label: "Identity" },
    { id: "skills", label: "Skills Catalog" },
    { id: "bullets", label: "Resume Bullets" },
    { id: "facts", label: "Facts" },
    { id: "arcs", label: "Story Arcs" },
  ];

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>Profile</h1>

      {!profile ? (
        <p className={styles.empty}>Loading…</p>
      ) : (
        <>
          <div className={pStyles.tabBar}>
            {TABS.map((t) => (
              <button
                key={t.id}
                className={`${pStyles.tabBtn} ${activeTab === t.id ? pStyles.tabBtnActive : ""}`}
                onClick={() => setActiveTab(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>

          {activeTab === "identity" && (
            <section className={pStyles.tabPanel}>
              <div className={pStyles.sectionHeader}>
                <div>
                  <h2 className={styles.subheading}>Identity</h2>
                  <p className={styles.hint}>Contact info sourced from your master inventory.</p>
                </div>
                <Link to="/onboarding/start" className={pStyles.btnUpdate} style={{ textDecoration: "none", display: "inline-block" }}>
                  Run inventory intake
                </Link>
              </div>
              <dl className={pStyles.identityGrid}>
                {([
                  ["Full name", profile.identity.name],
                  ["Email", profile.identity.email],
                  ["Phone", profile.identity.phone],
                  ["Location", profile.identity.location],
                  ["LinkedIn", profile.identity.linkedin],
                ] as [string, string][]).map(([label, value]) => (
                  <div key={label} className={pStyles.identityRow}>
                    <dt className={pStyles.identityLabel}>{label}</dt>
                    <dd className={pStyles.identityValue}>{value || <span className={pStyles.identityEmpty}>—</span>}</dd>
                  </div>
                ))}
              </dl>
              <h3 className={pStyles.editHeading}>Edit</h3>
              <form onSubmit={handleSave} className={styles.form}>
                {(["name", "email", "phone", "location", "linkedin"] as const).map((key) => (
                  <label key={key} className={styles.label}>
                    {key === "linkedin" ? "LinkedIn URL" : key.charAt(0).toUpperCase() + key.slice(1)}
                    <input
                      className={styles.input}
                      type={key === "email" ? "email" : "text"}
                      value={form[key]}
                      onChange={(e) => setForm((f) => ({ ...f, [key]: e.target.value }))}
                    />
                  </label>
                ))}
                <button className={styles.btn} type="submit" disabled={saving}>
                  {saving ? "Saving…" : saved ? "Saved!" : "Save"}
                </button>
              </form>
            </section>
          )}

          {activeTab === "skills" && (
            <section className={pStyles.tabPanel}>
              <div className={pStyles.sectionHeader}>
                <div>
                  <h2 className={styles.subheading}>Skills Catalog</h2>
                  <p className={styles.hint}>Verified safe-to-claim skills from master inventory.</p>
                </div>
                <AddSkillViaAI factSections={activeFactSections} onDraft={handleSkillDraft} onAccept={handleSkillAccept} />
              </div>
              {skillCats.length === 0 ? (
                <p className={styles.empty}>No skills catalog found.</p>
              ) : (
                <div className={pStyles.skillsWrap}>
                  {skillCats.map((cat) => (
                    <div key={cat.category} className={pStyles.skillCat}>
                      <div className={pStyles.skillCatLabel}>
                        {cat.category}
                        {cat.status === "developing" && (
                          <span className={pStyles.devBadge}>in progress</span>
                        )}
                      </div>
                      <div className={pStyles.skillChips}>
                        {cat.tools.map((tool) => (
                          <span
                            key={tool.display_phrase}
                            className={`${pStyles.skillChip} ${cat.status === "developing" ? pStyles.skillChipDev : ""}`}
                            style={tool.active ? undefined : { opacity: 0.6, textDecoration: "line-through" }}
                          >
                            {tool.display_phrase}
                            <button
                              type="button"
                              onClick={() => handleSkillRetire(tool.display_phrase, !tool.active)}
                              style={{ marginLeft: 6, cursor: "pointer", textDecoration: "none" }}
                              aria-label={tool.active ? `Retire ${tool.display_phrase}` : `Restore ${tool.display_phrase}`}
                              title={tool.active ? "Retire" : "Restore"}
                            >
                              {tool.active ? "×" : "↺"}
                            </button>
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {activeTab === "bullets" && (
            <section className={pStyles.tabPanel}>
              <div className={pStyles.sectionHeader}>
                <div>
                  <h2 className={styles.subheading}>Resume Bullets</h2>
                  <p className={styles.hint}>
                    Click any bullet to expand. Edit to create a personal override — original is preserved and can be restored.
                  </p>
                </div>
                <AddBulletViaAI chapters={chapters} factSections={activeFactSections} onDraft={handleBulletDraft} onAccept={handleBulletAccept} />
              </div>
              {bulletSections.length === 0 ? (
                <p className={styles.empty}>No bullets found.</p>
              ) : (
                bulletSections.map((sec) => (
                  <div key={sec.section} className={pStyles.bulletSection}>
                    <div className={pStyles.bulletSectionLabel}>
                      {SECTION_LABELS[sec.section] ?? sec.section}
                    </div>
                    {sec.bullets.map((b) => (
                      <BulletRow key={b.id} bullet={b} onSave={handleBulletSave} onRetire={handleBulletRetire} />
                    ))}
                  </div>
                ))
              )}
            </section>
          )}

          {activeTab === "facts" && (
            <section className={pStyles.tabPanel}>
              <div className={pStyles.sectionHeader}>
                <div>
                  <h2 className={styles.subheading}>Facts</h2>
                  <p className={styles.hint}>
                    Source facts behind your resume bullets and cover letters. Themes are editable — hover a theme to see why it's assigned, or use "Edit themes" to correct one.
                  </p>
                </div>
                {chapters.length > 0 && (
                  <AddFactViaAI chapters={chapters} onDraft={handleFactDraft} onAccept={handleFactAccept} />
                )}
              </div>
              <datalist id="existing-theme-vocabulary">
                {existingThemes.map((t) => <option key={t} value={t} />)}
              </datalist>
              {factSections.length === 0 ? (
                <p className={styles.empty}>No facts found.</p>
              ) : (
                factSections.map((sec) => (
                  <div key={sec.section} className={pStyles.bulletSection}>
                    <div className={pStyles.bulletSectionLabel}>{sec.label}</div>
                    {sec.facts.map((f) => (
                      <FactCard key={f.id} fact={f} existingThemes={existingThemes} onSaveThemes={handleFactThemesSave} onRetire={handleFactRetire} />
                    ))}
                  </div>
                ))
              )}
            </section>
          )}

          {activeTab === "arcs" && (
            <section className={pStyles.tabPanel}>
              <div className={pStyles.sectionHeader}>
                <div>
                  <h2 className={styles.subheading}>Story Arcs</h2>
                  <p className={styles.hint}>
                    The connective throughline across 2+ related facts, used only for cover
                    letters — never for resumes. Optional: most chapters won't need one.
                  </p>
                </div>
                {chapters.length > 0 && (
                  <AddArcViaAI chapters={chapters} factSections={activeFactSections} onDraft={handleArcDraft} onAccept={handleArcAccept} />
                )}
              </div>
              {arcSections.length === 0 ? (
                <p className={styles.empty}>No story arcs yet.</p>
              ) : (
                arcSections.map((sec) => (
                  <div key={sec.section} className={pStyles.bulletSection}>
                    <div className={pStyles.bulletSectionLabel}>{sec.label}</div>
                    {sec.arcs.map((a) => (
                      <ArcCard key={a.id} arc={a} onRetire={handleArcRetire} />
                    ))}
                  </div>
                ))
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
