import { Fragment, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { api } from "../api/client";
import type { Application, PdfFile, TrackerCard } from "../types";
import styles from "./Applications.module.css";
import type {
  ChapterOption,
  FactDraft,
  BulletDraft,
  SkillDraft,
  FactCorrectionResponse,
} from "../components/SelfServeDrafting";
import { AddFactViaAI, AddBulletViaAI, AddSkillViaAI } from "../components/SelfServeDrafting";

// ── Types ────────────────────────────────────────────────────────────────────

interface PersonaGroupOption {
  persona_group: string;
  role_families: string[];
}

interface Bullet {
  label: string;
  text: string;
  full_bullet: string;
  over_budget: boolean;
  section: string;
}

interface ExperienceSection {
  role_title: string;
  date_range: string;
  bullets: Bullet[];
  // Chapter id (e.g. "logistics", "franchise_ops") — the join key back to a
  // SelectedBlock's own `section` field, both sourced from the same chapter
  // config (pipeline/retriever.py). Used to scope the per-section "Compare"
  // drawer to candidates that actually belong to that section, instead of
  // fragile matching on the human-readable chapter_label.
  section_id: string;
}

interface Draft1Content {
  profile: string | null;
  experience_sections: ExperienceSection[];
  skills: string[];
  education: string;
}

interface CoveredReq {
  jd_requirement: string;
  resume_evidence: string;
  strength: string;
}

interface RelatedBullet {
  title: string;
  chapter_label: string;
  adjusted_score: number;
}

interface WeakReq {
  jd_requirement: string;
  gap_type: string;
  current_coverage: string;
  suggested_fix: string;
  related_bullets?: RelatedBullet[];
}

interface MissingReq {
  jd_requirement: string;
  gap_type: string;
  needs_user_input: boolean;
  question_for_user?: string;
  related_bullets?: RelatedBullet[];
}

interface GapReport {
  covered_requirements: CoveredReq[];
  weak_requirements: WeakReq[];
  missing_requirements: MissingReq[];
}

// Visibility panel (internal design notes (not in this public copy), Section 3H) — mirrors
// pipeline/retriever.py's SelectedBlock.to_dict(). This data already flows through
// as part of every draft's saved retrieval package; nothing new is computed for it.
interface SelectedBlock {
  block_id: string;
  title: string;
  bullet: string;
  source_facts: string[];
  relevance_score: number;
  adjusted_score: number;
  relevance_reason: string;
  dedup_flags: string[];
  section: string; // chapter id — join key to ExperienceSection.section_id
  chapter_label: string;
  slot: number;
}

interface RetrievalPackage {
  selected_resume_blocks: SelectedBlock[];
  alternate_blocks: SelectedBlock[];
  near_misses: SelectedBlock[];
}

interface DraftPayload {
  draft3: {
    draft2_content: {
      draft1_content: Draft1Content;
    };
  };
  fit_scores: { fit_score?: number; fit_category?: string; score_rationale?: string };
  gap_report: GapReport;
  parsed_jd?: { job_summary?: string };
  // Regression protection (internal design notes (not in this public copy), Section 3A) —
  // requirements that were covered in the previous draft and aren't now.
  regression_warnings?: { jd_requirement: string; new_status: "weak" | "missing" }[];
  retrieval?: RetrievalPackage;
}

interface SkillStatus {
  display_phrase: string;
  skill_type: string | null;
  evidence_level: "light" | "moderate" | "strong" | null;
  active: boolean;
  resume_safe: boolean;
  justification: string | null;
}

// Per-JD skill scoring (internal design notes (not in this public copy), Section 3H
// follow-up) — pipeline/resume_writer.py's score_skill_relevance(), the real
// mechanism deciding which skills make a given resume's top 8. Recomputed
// fresh per application, not persisted — deterministic, no model call.
interface SkillScore {
  display_phrase: string;
  score: number;
  included: boolean;
}

interface PipelineStatus {
  step: string | null;
  status: "idle" | "running" | "complete" | "error";
  error: string | null;
  draft: DraftPayload | null;
}

interface CLDraft {
  letter_text: string | null;
  salutation: string | null;
  salutation_requires_review: boolean;
  branch_name: string | null;
  generation_status: string;
}

interface CLStatus {
  step: string | null;
  status: "idle" | "running" | "complete" | "error";
  error: string | null;
  warning: string | null;
  draft: CLDraft | null;
}

// ── Helpers ──────────────────────────────────────────────────────────────────

const STEP_LABELS: Record<string, string> = {
  parse_jd: "Parsing job description",
  fit_score: "Scoring fit",
  retrieval: "Selecting content",
  draft_1: "Building draft",
  draft_2: "Gap analysis",
  reconcile: "Reconciling",
  complete: "Complete",
};

const RESUME_STEPS = ["parse_jd", "fit_score", "retrieval", "draft_1", "draft_2", "reconcile", "complete"];

function formatSalary(a: Application) {
  if (!a.salary_min && !a.salary_max) return null;
  const fmt = (n: number) => `$${(n / 1000).toFixed(0)}k`;
  const range = a.salary_min && a.salary_max
    ? `${fmt(a.salary_min)}–${fmt(a.salary_max)}`
    : a.salary_min ? fmt(a.salary_min) : fmt(a.salary_max!);
  return a.salary_source === "estimated" ? `~${range} (est)` : range;
}

// Shared by ScoringPanel's Skills tab and ResumePreview's inline Skills
// Compare drawer (internal design notes (not in this public copy), Section 9 follow-up,
// 2026-08-13) — both need the same real per-JD split (on this resume /
// scored-but-not-top-8 / never entered scoring), extracted once rather than
// maintained twice.
function groupSkillsByJdFit(skills: SkillStatus[], skillScores: SkillScore[]) {
  const scoreByPhrase = new Map(skillScores.map((s) => [s.display_phrase, s]));
  const scoredPhrases = new Set(skillScores.map((s) => s.display_phrase));
  const byScoreDesc = (a: SkillStatus, b: SkillStatus) =>
    (scoreByPhrase.get(b.display_phrase)?.score ?? 0) - (scoreByPhrase.get(a.display_phrase)?.score ?? 0);
  const included = skills.filter((s) => scoreByPhrase.get(s.display_phrase)?.included).sort(byScoreDesc);
  const notSelected = skills
    .filter((s) => scoredPhrases.has(s.display_phrase) && !scoreByPhrase.get(s.display_phrase)?.included)
    .sort(byScoreDesc);
  const unscored = skills.filter((s) => !scoredPhrases.has(s.display_phrase));
  return { included, notSelected, unscored, scoreByPhrase };
}

function renderSkillRow(s: SkillStatus, scoreByPhrase: Map<string, SkillScore>) {
  const scoreInfo = scoreByPhrase.get(s.display_phrase);
  // Only active + resume_safe skills are valid swap-in candidates (matches
  // swap_skill's server-side pool check) — dragging a retired/developing
  // skill would just 400.
  const draggableRow = s.active && s.resume_safe;
  return (
    <div
      key={s.display_phrase}
      className={`${styles.skillRow} ${draggableRow ? styles.dragHandleRow : ""}`}
      draggable={draggableRow}
      onDragStart={
        draggableRow
          ? (e) => e.dataTransfer.setData(SKILL_DRAG_TYPE, s.display_phrase)
          : undefined
      }
      title={draggableRow ? "Drag onto a skill in the resume above to swap it in — this only changes this draft, your saved skills aren't touched." : undefined}
    >
      <span>{s.display_phrase}</span>
      {scoreInfo && (
        <span className={styles.scoringScore}>score {scoreInfo.score}</span>
      )}
      {s.evidence_level && (
        <span
          className={`${styles.skillBadge} ${
            s.evidence_level === "strong" ? styles.skillBadgeStrong
              : s.evidence_level === "moderate" ? styles.skillBadgeModerate
              : styles.skillBadgeLight
          }`}
        >
          {s.evidence_level}
        </span>
      )}
      {!s.active && <span className={styles.skillBadge}>retired</span>}
      {s.active && !s.resume_safe && <span className={styles.skillBadge}>developing</span>}
    </div>
  );
}

// Drag source row for a bullet candidate (near-miss or otherwise-excluded) —
// shared between ScoringPanel's Bullets tab and ResumePreview's per-section
// Compare drawer.
function CompareBulletRow({ block, variant }: { block: SelectedBlock; variant: "nearMiss" | "alternate" }) {
  return (
    <div
      className={`${styles.scoringBlock} ${variant === "nearMiss" ? styles.scoringBlockNearMiss : styles.scoringBlockExcluded} ${styles.dragHandleRow}`}
      draggable
      onDragStart={(e) => e.dataTransfer.setData(BULLET_DRAG_TYPE, block.block_id)}
      title="Drag onto a bullet above to swap it in — this only changes this draft, your saved bullets aren't touched."
    >
      <strong>{block.title}</strong>{" "}
      <span className={styles.scoringScore}>score {block.adjusted_score} · {block.chapter_label}</span>
      <p className={styles.scoringReason}>{block.relevance_reason}</p>
    </div>
  );
}

// ── Sub-components ───────────────────────────────────────────────────────────

function ProgressBar({ step, status }: { step: string | null; status: string }) {
  const idx = step ? RESUME_STEPS.indexOf(step) : -1;
  const pct = idx < 0 ? 0 : Math.round(((idx + 1) / RESUME_STEPS.length) * 100);
  return (
    <div className={styles.progressWrap}>
      <div className={styles.progressBar} style={{ width: `${pct}%` }} />
      <span className={styles.progressLabel}>
        {status === "running" && <span className={styles.spinner} />}
        {status === "error" ? "Error" : step ? STEP_LABELS[step] ?? step : ""}
      </span>
    </div>
  );
}

// Drag-and-drop (internal design notes (not in this public copy), Section J follow-up,
// 2026-08-13) — plain HTML5 dataTransfer, not React state, so drag sources in
// ScoringPanel (a sibling section on the page) and drop targets here don't
// need any shared component wiring beyond these two MIME-style keys.
const BULLET_DRAG_TYPE = "application/x-bullet-block-id";
const SKILL_DRAG_TYPE = "application/x-skill-phrase";

function ResumePreview({
  content,
  appId,
  retrieval,
  onBulletEdit,
  onBulletSwap,
  onSkillSwap,
}: {
  content: Draft1Content;
  appId: number;
  retrieval?: RetrievalPackage;
  onBulletEdit: (si: number, bi: number, text: string) => void;
  onBulletSwap: (si: number, bi: number, bullet: Bullet) => void;
  onSkillSwap: (index: number, newPhrase: string) => void;
}) {
  const [editing, setEditing] = useState<{ si: number; bi: number } | null>(null);
  const [editText, setEditText] = useState("");
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  // Per-section "Compare" drawers (internal design notes (not in this public copy),
  // Section 9 follow-up, 2026-08-13) — Joe found the standalone Scoring
  // Details panel unusable for actually dragging: on a long resume/JD you
  // scroll so far down to reach it that you lose the resume itself and
  // can't scroll back up mid-drag. These drawers put real drag sources
  // directly under the section they'd swap into, so nothing needs to leave
  // the viewport. The standalone panel (ScoringPanel) stays as-is for
  // browsing everything at once — this is a second, purpose-built entry
  // point for the drag workflow specifically, not a replacement.
  const [expandedSections, setExpandedSections] = useState<Set<number>>(new Set());
  const [skillsDrawerOpen, setSkillsDrawerOpen] = useState(false);
  const [drawerSkills, setDrawerSkills] = useState<SkillStatus[] | null>(null);
  const [drawerSkillScores, setDrawerSkillScores] = useState<SkillScore[] | null>(null);

  useEffect(() => {
    if (!skillsDrawerOpen) return;
    if (drawerSkills === null) {
      api.get<{ skills: SkillStatus[] }>("/profile/skills/status")
        .then((r) => setDrawerSkills(r.skills))
        .catch(() => setDrawerSkills([]));
    }
    if (drawerSkillScores === null) {
      api.get<{ skills: SkillScore[] }>(`/pipeline/${appId}/skills-scoring`)
        .then((r) => setDrawerSkillScores(r.skills))
        .catch(() => setDrawerSkillScores([]));
    }
  }, [skillsDrawerOpen, drawerSkills, drawerSkillScores, appId]);

  function toggleSection(si: number) {
    setExpandedSections((prev) => {
      const next = new Set(prev);
      if (next.has(si)) next.delete(si); else next.add(si);
      return next;
    });
  }

  function startEdit(si: number, bi: number, current: string) {
    setEditing({ si, bi });
    setEditText(current);
  }

  async function saveEdit() {
    if (!editing) return;
    await api.patch(`/pipeline/${appId}/draft/bullet`, {
      section_index: editing.si,
      bullet_index: editing.bi,
      full_bullet: editText,
    });
    onBulletEdit(editing.si, editing.bi, editText);
    setEditing(null);
  }

  async function handleBulletDrop(si: number, bi: number, e: React.DragEvent) {
    e.preventDefault();
    setDropTarget(null);
    const blockId = e.dataTransfer.getData(BULLET_DRAG_TYPE);
    if (!blockId) return;
    const result = await api.patch<{ ok: boolean; bullet: Bullet }>(
      `/pipeline/${appId}/draft/bullet/swap`,
      { section_index: si, bullet_index: bi, source_block_id: blockId }
    );
    onBulletSwap(si, bi, result.bullet);
  }

  async function handleSkillDrop(index: number, e: React.DragEvent) {
    e.preventDefault();
    setDropTarget(null);
    const newPhrase = e.dataTransfer.getData(SKILL_DRAG_TYPE);
    if (!newPhrase) return;
    await api.patch(`/pipeline/${appId}/draft/skill/swap`, {
      skill_index: index,
      new_display_phrase: newPhrase,
    });
    onSkillSwap(index, newPhrase);
  }

  return (
    <div className={styles.resumePreview}>
      {content.profile && (
        <div className={styles.resumeSection}>
          <div className={styles.resumeSectionLabel}>Profile</div>
          <p className={styles.profileText}>{content.profile}</p>
        </div>
      )}

      {content.experience_sections.map((sec, si) => {
        const nearMisses = (retrieval?.near_misses ?? []).filter((b) => b.section === sec.section_id);
        const alternates = (retrieval?.alternate_blocks ?? []).filter((b) => b.section === sec.section_id);
        const candidateCount = nearMisses.length + alternates.length;
        const isExpanded = expandedSections.has(si);
        return (
          <div key={si} className={styles.resumeSection}>
            <div className={styles.roleHeader}>
              <span className={styles.roleTitle}>{sec.role_title}</span>
              <span className={styles.roleHeaderRight}>
                <span className={styles.roleDates}>{sec.date_range}</span>
                {candidateCount > 0 && (
                  <button
                    className={styles.compareToggle}
                    onClick={() => toggleSection(si)}
                    title="See other real, scored candidates for this section and drag one onto a bullet to swap it in — this only changes what's shown on this draft, your saved facts and bullets are never touched."
                  >
                    {isExpanded ? "Hide" : "Compare"} ({candidateCount})
                  </button>
                )}
              </span>
            </div>
            {sec.bullets.map((b, bi) => (
              <div key={bi} className={styles.bulletRow}>
                {editing?.si === si && editing?.bi === bi ? (
                  <div className={styles.bulletEditWrap}>
                    <textarea
                      className={styles.bulletEditArea}
                      value={editText}
                      onChange={(e) => setEditText(e.target.value)}
                      rows={3}
                      autoFocus
                    />
                    <div className={styles.bulletEditActions}>
                      <button className={styles.btnSave} onClick={saveEdit}>Save</button>
                      <button className={styles.btnCancel} onClick={() => setEditing(null)}>Cancel</button>
                    </div>
                  </div>
                ) : (
                  <div
                    className={`${styles.bullet} ${b.over_budget ? styles.bulletOver : ""} ${
                      dropTarget === `bullet-${si}-${bi}` ? styles.dropTargetActive : ""
                    }`}
                    onClick={() => startEdit(si, bi, b.full_bullet)}
                    onDragOver={(e) => {
                      if (e.dataTransfer.types.includes(BULLET_DRAG_TYPE)) {
                        e.preventDefault();
                        setDropTarget(`bullet-${si}-${bi}`);
                      }
                    }}
                    onDragLeave={() => setDropTarget(null)}
                    onDrop={(e) => handleBulletDrop(si, bi, e)}
                    title="Click to edit, or drag a bullet from the Compare list below to swap it in — this only changes this draft, your saved bullets aren't touched."
                  >
                    <span className={styles.bulletLabel}>{b.label}:</span>{" "}
                    {b.text}
                  </div>
                )}
              </div>
            ))}
            {isExpanded && (
              <div className={styles.compareDrawer}>
                <p className={styles.compareDrawerNote}>
                  Other real, scored candidates for this section. Drag one onto a bullet above to
                  swap it in for this draft only — your saved facts and bullets aren&apos;t
                  changed, and you can always drag a different one back or regenerate.
                </p>
                {nearMisses.length > 0 && (
                  <>
                    <p className={styles.scoringGroupLabel}>Near misses ({nearMisses.length})</p>
                    {nearMisses.map((b) => (
                      <CompareBulletRow key={b.block_id} block={b} variant="nearMiss" />
                    ))}
                  </>
                )}
                {alternates.length > 0 && (
                  <>
                    <p className={styles.scoringGroupLabel}>Other options ({alternates.length})</p>
                    {alternates.map((b) => (
                      <CompareBulletRow key={b.block_id} block={b} variant="alternate" />
                    ))}
                  </>
                )}
              </div>
            )}
          </div>
        );
      })}

      {content.skills.length > 0 && (
        <div className={styles.resumeSection}>
          <div className={styles.resumeSectionLabel}>Skills</div>
          <button
            className={`${styles.compareToggle} ${styles.compareToggleBlock}`}
            onClick={() => setSkillsDrawerOpen((v) => !v)}
            title="See other skills scored for this JD and drag one onto a skill to swap it in — this only changes what's shown on this draft, your saved skill inventory is never touched."
          >
            {skillsDrawerOpen ? "Hide" : "Compare"}
          </button>
          <div className={styles.skillsGrid}>
            {content.skills.map((s, i) => (
              <span
                key={i}
                className={`${styles.skill} ${
                  dropTarget === `skill-${i}` ? styles.dropTargetActive : ""
                }`}
                onDragOver={(e) => {
                  if (e.dataTransfer.types.includes(SKILL_DRAG_TYPE)) {
                    e.preventDefault();
                    setDropTarget(`skill-${i}`);
                  }
                }}
                onDragLeave={() => setDropTarget(null)}
                onDrop={(e) => handleSkillDrop(i, e)}
                title="Drag a skill from the Compare list below to swap it in — this only changes this draft, your saved skills aren't touched."
              >
                {s}
              </span>
            ))}
          </div>
          {skillsDrawerOpen && (
            <div className={styles.compareDrawer}>
              <p className={styles.compareDrawerNote}>
                Other skills scored for this JD but not in the top 8, plus ones
                still developing. Drag one onto a skill above to swap it in for this draft only —
                your skill inventory itself isn&apos;t touched.
              </p>
              {drawerSkills === null || drawerSkillScores === null ? (
                <p className={styles.noGaps}>Loading…</p>
              ) : (() => {
                const { notSelected, unscored, scoreByPhrase } = groupSkillsByJdFit(drawerSkills, drawerSkillScores);
                if (notSelected.length === 0 && unscored.length === 0) {
                  return <p className={styles.noGaps}>No other scored skills to compare.</p>;
                }
                return (
                  <>
                    {notSelected.length > 0 && (
                      <>
                        <p className={styles.scoringGroupLabel}>
                          Scored, didn&apos;t make the top 8 ({notSelected.length})
                        </p>
                        {notSelected.map((s) => renderSkillRow(s, scoreByPhrase))}
                      </>
                    )}
                    {unscored.length > 0 && (
                      <>
                        <p className={styles.scoringGroupLabel}>Developing / not resume-eligible ({unscored.length})</p>
                        {unscored.map((s) => renderSkillRow(s, scoreByPhrase))}
                      </>
                    )}
                  </>
                );
              })()}
            </div>
          )}
        </div>
      )}

      {content.education && (
        <div className={styles.resumeSection}>
          <div className={styles.resumeSectionLabel}>Education</div>
          <p className={styles.profileText}>{content.education}</p>
        </div>
      )}
    </div>
  );
}

function GapResponseForm({
  requirement,
  questionForUser,
  appId,
  onDismissed,
  onRegenerate,
}: {
  requirement: string;
  questionForUser?: string;
  appId: number;
  onDismissed: (requirement: string) => void;
  onRegenerate: () => void;
}) {
  // 2A-gap-seeded (2026-08-04): every gap answer drafts as a fact first —
  // outcome_tier routes the destination (tier <= 3: offer to also make a
  // bullet; tier >= 4: recommend a skill instead) rather than a manual
  // Skill/Fact toggle. Nothing is ever forced: the fact (or skill) is
  // saved regardless of whether a follow-up offer is taken.
  //
  // Explicit route choice (internal design notes (not in this public copy), Section 3E,
  // 2026-08-12) — added on top of the above for users who already know what
  // they want. "Not sure" preserves the original auto-routing behavior
  // unchanged; "skill"/"bullet" pre-commit the target shape but do not
  // bypass the grounding requirement — an explicit "bullet" pick with a
  // thin (tier >= 4) draft still has to clear the coaching bar before
  // synthesis proceeds, same bar the auto path enforces via F.
  type Step =
    | "choose_route" | "input" | "drafting_fact" | "reviewing_fact"
    | "recommend_skill" | "drafting_skill" | "reviewing_skill"
    | "offer_bullet" | "needs_result_for_bullet" | "drafting_bullet" | "reviewing_bullet"
    | "done";
  type ExplicitRoute = "skill" | "bullet" | "auto";

  const [open, setOpen] = useState(false);
  const [chapters, setChapters] = useState<ChapterOption[]>([]);
  const [chapterFactPool, setChapterFactPool] = useState("");
  const [chapterBulletPool, setChapterBulletPool] = useState("");
  const [rawInput, setRawInput] = useState("");
  const [step, setStep] = useState<Step>("choose_route");
  const [explicitRoute, setExplicitRoute] = useState<ExplicitRoute>("auto");
  const [factDraft, setFactDraft] = useState<FactDraft | null>(null);
  const [acceptedFactId, setAcceptedFactId] = useState<string | null>(null);
  const [skillDraft, setSkillDraft] = useState<SkillDraft | null>(null);
  const [bulletDraft, setBulletDraft] = useState<BulletDraft | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [doneMessage, setDoneMessage] = useState("");

  // question_for_user (missing requirements only, gap_analyzer.py's own
  // per-user question_templates) is a more targeted seed than the bare
  // requirement text — folded into gap_context alongside it, not instead
  // of it, so drafting keeps the literal requirement wording too.
  const gapContext = questionForUser ? `${questionForUser}\n\nJD requirement: ${requirement}` : requirement;

  useEffect(() => {
    if (open && chapters.length === 0) {
      api.get<{ chapters: ChapterOption[] }>("/profile/chapters")
        .then((r) => {
          setChapters(r.chapters);
          if (r.chapters.length > 0) setChapterFactPool(r.chapters[0].fact_pool);
        })
        .catch(() => {});
    }
  }, [open]);

  async function handleDraftFact() {
    setErrorMsg(null);
    setStep("drafting_fact");
    try {
      const d = await api.post<FactDraft>("/profile/facts/draft", {
        raw_input: rawInput,
        chapter_fact_pool: chapterFactPool,
        gap_context: gapContext,
      });
      setFactDraft(d);

      // Explicit route choice (Section 3E) branches here, on top of the
      // original tier-based routing which stays exactly as it was for
      // explicitRoute === "auto".
      if (explicitRoute === "skill") {
        // Pre-committed — skip the recommend_skill prompt (no need to ask
        // again what the user already told us) and go straight to drafting.
        await handleSaveAsSkill();
        return;
      }
      if (explicitRoute === "bullet") {
        // Explicit intent sets the target shape, but doesn't bypass the
        // grounding bar: a thin draft still has to add a result before
        // bullet synthesis proceeds — no skill escape hatch on this path,
        // the user asked for a bullet specifically.
        setStep(d.outcome_tier <= 3 ? "reviewing_fact" : "needs_result_for_bullet");
        return;
      }
      setStep(d.outcome_tier <= 3 ? "reviewing_fact" : "recommend_skill");
    } catch {
      setErrorMsg("Couldn't draft this — try rephrasing or adding more detail.");
      setStep("input");
    }
  }

  async function draftFactAgain(newRawInput: string, chapterFactPoolArg: string): Promise<FactDraft> {
    return api.post<FactDraft>("/profile/facts/draft", {
      raw_input: newRawInput,
      chapter_fact_pool: chapterFactPoolArg,
      gap_context: gapContext,
    });
  }

  async function acceptFact(draft: FactDraft, chapterFactPoolArg: string, force: boolean): Promise<FactCorrectionResponse> {
    return api.post<FactCorrectionResponse>("/profile/facts", {
      ...draft,
      chapter_fact_pool: chapterFactPoolArg,
      force,
      gap_context: gapContext,
    });
  }

  function handleFactAccepted(result: FactCorrectionResponse) {
    setAcceptedFactId(result.id ?? null);
    setStep("offer_bullet");
  }

  async function handleTakeBulletOffer() {
    if (!acceptedFactId) {
      setDoneMessage("Added. Facts alone don't always change your gap status — check after regenerating.");
      setStep("done");
      return;
    }
    setStep("drafting_bullet");
    const bulletPool = chapters.find((c) => c.fact_pool === chapterFactPool)?.bullet_pool ?? "";
    setChapterBulletPool(bulletPool);
    try {
      const d = await api.post<BulletDraft>("/profile/bullets/draft", {
        fact_ids: [acceptedFactId],
        chapter_bullet_pool: bulletPool,
      });
      setBulletDraft(d);
      setStep("reviewing_bullet");
    } catch {
      setDoneMessage("Added. Facts alone don't always change your gap status — check after regenerating.");
      setStep("done");
    }
  }

  async function draftBulletAgain(factIds: string[], chapterBulletPoolArg: string): Promise<BulletDraft> {
    return api.post<BulletDraft>("/profile/bullets/draft", { fact_ids: factIds, chapter_bullet_pool: chapterBulletPoolArg });
  }

  async function acceptBullet(draft: BulletDraft, factIds: string[], chapterBulletPoolArg: string, force: boolean): Promise<FactCorrectionResponse> {
    return api.post<FactCorrectionResponse>("/profile/bullets", {
      title: draft.title,
      bullet: draft.bullet,
      fact_ids: factIds,
      themes: draft.themes ?? [],
      theme_rationale: draft.theme_rationale,
      metrics: draft.metrics ?? [],
      chapter_bullet_pool: chapterBulletPoolArg,
      force,
    });
  }

  async function handleSaveAsSkill() {
    setErrorMsg(null);
    setStep("drafting_skill");
    try {
      const d = await api.post<SkillDraft>("/profile/skills/draft", { raw_input: rawInput, gap_context: gapContext });
      setSkillDraft(d);
      setStep("reviewing_skill");
    } catch {
      setErrorMsg("Couldn't draft this as a skill — try again, or keep it as a fact.");
      setStep("recommend_skill");
    }
  }

  async function draftSkillAgain(newRawInput: string): Promise<SkillDraft> {
    return api.post<SkillDraft>("/profile/skills/draft", { raw_input: newRawInput, gap_context: gapContext });
  }

  async function acceptSkill(draft: SkillDraft, force: boolean): Promise<FactCorrectionResponse> {
    return api.post<FactCorrectionResponse>("/profile/skills", {
      display_phrase: draft.display_phrase,
      skill_type: draft.skill_type,
      tags: draft.tags,
      evidence_level: draft.evidence_level,
      justification: draft.justification,
      force,
      gap_context: gapContext,
    });
  }

  async function dismiss() {
    try {
      await api.post(`/pipeline/${appId}/gaps/dismiss`, { requirement });
      onDismissed(requirement);
    } catch {
      setErrorMsg("Could not dismiss this gap.");
    }
  }

  function resetAll() {
    setOpen(false);
    setStep("choose_route");
    setExplicitRoute("auto");
    setRawInput("");
    setFactDraft(null);
    setAcceptedFactId(null);
    setSkillDraft(null);
    setBulletDraft(null);
    setErrorMsg(null);
  }

  if (!open) {
    return (
      <div className={styles.gapActions}>
        <button className={styles.gapActionBtn} onClick={() => setOpen(true)}>Add evidence</button>
        <button className={styles.gapActionBtn} onClick={dismiss}>Not applicable</button>
      </div>
    );
  }

  if (step === "choose_route") {
    return (
      <div className={styles.gapResponseForm}>
        <div className={styles.gapActions}>
          <button
            className={styles.gapActionBtn}
            onClick={() => { setExplicitRoute("skill"); setStep("input"); }}
          >
            Add as a Skill
          </button>
          <button
            className={styles.gapActionBtn}
            onClick={() => { setExplicitRoute("bullet"); setStep("input"); }}
          >
            Add as a Bullet
          </button>
          <button
            className={styles.gapActionBtn}
            onClick={() => { setExplicitRoute("auto"); setStep("input"); }}
          >
            Not sure — help me decide
          </button>
          <button className={styles.gapActionBtn} onClick={resetAll}>Cancel</button>
        </div>
      </div>
    );
  }

  if (step === "needs_result_for_bullet") {
    return (
      <div className={styles.gapResponseForm}>
        <p className={styles.gapIssueText}>
          A bullet needs a stated result, not just a description of what you did — add
          what changed to build this into one.
        </p>
        {errorMsg && <p className={styles.errorMsg}>{errorMsg}</p>}
        <div className={styles.gapActions}>
          <button className={styles.gapActionBtn} onClick={() => setStep("reviewing_fact")}>Add a result</button>
          <button className={styles.gapActionBtn} onClick={resetAll}>Cancel</button>
        </div>
      </div>
    );
  }

  if (step === "done") {
    return (
      <div className={styles.gapResponseSuccess}>
        <p>{doneMessage}</p>
        <button className={styles.gapActionBtn} onClick={onRegenerate}>Regenerate now</button>
      </div>
    );
  }

  if (step === "input" || step === "drafting_fact") {
    return (
      <div className={styles.gapResponseForm}>
        <select
          className={styles.gapFormSelect}
          value={chapterFactPool}
          onChange={(e) => setChapterFactPool(e.target.value)}
        >
          {chapters.map((c) => (
            <option key={c.fact_pool} value={c.fact_pool}>{c.label}</option>
          ))}
        </select>
        <textarea
          className={styles.gapFormTextarea}
          placeholder={questionForUser || "Describe a real example, or name a skill — in your own words."}
          value={rawInput}
          onChange={(e) => setRawInput(e.target.value)}
          rows={3}
        />
        {errorMsg && <p className={styles.errorMsg}>{errorMsg}</p>}
        <div className={styles.gapActions}>
          <button
            className={styles.gapActionBtn}
            onClick={handleDraftFact}
            disabled={step === "drafting_fact" || !rawInput.trim()}
          >
            {step === "drafting_fact" ? "Drafting…" : "Draft with AI"}
          </button>
          <button className={styles.gapActionBtn} onClick={resetAll}>Cancel</button>
        </div>
      </div>
    );
  }

  if (step === "reviewing_fact" && factDraft) {
    return (
      <AddFactViaAI
        chapters={chapters}
        onDraft={draftFactAgain}
        onAccept={acceptFact}
        initialDraft={factDraft}
        initialRawInput={rawInput}
        initialChapterFactPool={chapterFactPool}
        onAccepted={handleFactAccepted}
        onCancel={resetAll}
      />
    );
  }

  if (step === "recommend_skill") {
    // F: reactive nudge (internal design notes (not in this public copy), Section 3F) —
    // only when outcome_tier >= 4 AND bullet_potential is true does this
    // branch to the sharper "add a result" copy. A genuinely thin answer
    // (bullet_potential false) gets the plain, unchanged generic prompt —
    // no reason to nag an answer that has nothing left to develop.
    if (factDraft?.bullet_potential) {
      return (
        <div className={styles.gapResponseForm}>
          <p className={styles.gapIssueText}>
            This has real detail — with a stated result, it could become a bullet that
            actually counts toward closing this gap.
          </p>
          {errorMsg && <p className={styles.errorMsg}>{errorMsg}</p>}
          <div className={styles.gapActions}>
            <button className={styles.gapActionBtn} onClick={() => setStep("reviewing_fact")}>Add a result</button>
            <button className={styles.gapActionBtn} onClick={handleSaveAsSkill}>Keep as a Skill</button>
            <button className={styles.gapActionBtn} onClick={resetAll}>Cancel</button>
          </div>
        </div>
      );
    }
    return (
      <div className={styles.gapResponseForm}>
        <p className={styles.gapIssueText}>
          This reads more like a general skill than a specific story — save it as a skill instead, or keep it as a fact?
        </p>
        {errorMsg && <p className={styles.errorMsg}>{errorMsg}</p>}
        <div className={styles.gapActions}>
          <button className={styles.gapActionBtn} onClick={handleSaveAsSkill}>Save as a skill</button>
          <button className={styles.gapActionBtn} onClick={() => setStep("reviewing_fact")}>Keep as a fact</button>
          <button className={styles.gapActionBtn} onClick={resetAll}>Cancel</button>
        </div>
      </div>
    );
  }

  if (step === "drafting_skill") {
    return <div className={styles.gapResponseForm}><p>Drafting…</p></div>;
  }

  if (step === "reviewing_skill" && skillDraft) {
    return (
      <AddSkillViaAI
        factSections={[]}
        onDraft={(newRawInput) => draftSkillAgain(newRawInput)}
        onAccept={acceptSkill}
        initialDraft={skillDraft}
        initialRawInput={rawInput}
        onAccepted={async () => {
          // Fact-write parity (internal design notes (not in this public copy), Section 3E) —
          // the skill-only path historically saved only a skill, leaving this
          // content invisible to the facts-based weak-coverage fallback that
          // every other gap answer gets. factDraft already exists (handleDraftFact
          // always runs first, regardless of route) and was implicitly reviewed by
          // the time the user reached this step — no new model call, no new UI,
          // just completing the write that was always supposed to happen alongside
          // the skill. Best-effort: a real content flag on the fact shouldn't
          // block the skill (already saved) from completing.
          let factAlsoAdded = false;
          if (factDraft) {
            try {
              await acceptFact(factDraft, chapterFactPool, false);
              factAlsoAdded = true;
            } catch {
              // Skill save already succeeded — proceed either way.
            }
          }
          setDoneMessage(
            factAlsoAdded
              ? "Added as a skill and a fact. Together these can move this gap to ‘weak’ coverage, but a bullet is what fully closes it — regenerate to check, or build this into a bullet from the Profile tab."
              : "Added as a skill. This strengthens your profile, but skills alone don't close a specific gap — check your gap report after regenerating."
          );
          setStep("done");
        }}
        onCancel={() => setStep("recommend_skill")}
      />
    );
  }

  if (step === "offer_bullet") {
    return (
      <div className={styles.gapResponseForm}>
        <p>Added. Turn this into a resume bullet now?</p>
        <div className={styles.gapActions}>
          <button className={styles.gapActionBtn} onClick={handleTakeBulletOffer}>Turn into a bullet</button>
          <button
            className={styles.gapActionBtn}
            onClick={() => {
              setDoneMessage("Added as a fact. Facts alone don't always change your gap status — you can build this into a bullet anytime from the Profile tab.");
              setStep("done");
            }}
          >
            Not now
          </button>
        </div>
      </div>
    );
  }

  if (step === "drafting_bullet") {
    return <div className={styles.gapResponseForm}><p>Drafting…</p></div>;
  }

  if (step === "reviewing_bullet" && bulletDraft) {
    return (
      <AddBulletViaAI
        chapters={chapters}
        factSections={[]}
        onDraft={draftBulletAgain}
        onAccept={acceptBullet}
        initialDraft={bulletDraft}
        initialFactIds={acceptedFactId ? [acceptedFactId] : []}
        initialChapterBulletPool={chapterBulletPool}
        onAccepted={() => {
          setDoneMessage("Added, with a new resume bullet. Regenerate to check — new bullets aren't guaranteed to be selected for every draft.");
          setStep("done");
        }}
        onCancel={() => {
          setDoneMessage("Added as a fact. Facts alone don't always change your gap status — you can build this into a bullet anytime from the Profile tab.");
          setStep("done");
        }}
      />
    );
  }

  return null;
}

function RelatedBulletsHint({ bullets }: { bullets?: RelatedBullet[] }) {
  if (!bullets || bullets.length === 0) return null;
  return (
    <p className={styles.gapRelatedBullets}>
      Your current lowest-priority bullets in this area:{" "}
      {bullets.map((b, i) => (
        <span key={i}>
          {i > 0 && ", "}
          {b.title} ({b.chapter_label})
        </span>
      ))}
    </p>
  );
}

// Visibility panel (internal design notes (not in this public copy), Section 3H) — "the scoring
// section" GapPanel's disclaimer points to. Bullets come from the already-persisted
// retrieval package on the current draft (no new backend computation); skills are a
// separate live fetch since they reflect current profile state, not a draft snapshot.
function ScoringPanel({ appId, retrieval }: { appId: number; retrieval?: RetrievalPackage }) {
  const [tab, setTab] = useState<"bullets" | "skills">("bullets");
  const [skills, setSkills] = useState<SkillStatus[] | null>(null);
  // Real per-JD scoring (score_skill_relevance) — a separate fetch from
  // skills/status above since it's scoped to this specific application's
  // latest draft, not general profile state. Merged with `skills` by
  // display_phrase for rendering.
  const [skillScores, setSkillScores] = useState<SkillScore[] | null>(null);
  // Near-miss -> skill-variant (internal design notes (not in this public copy), Section 3G) —
  // explicit trigger only, per Section 5's resolved decision: nothing here runs
  // automatically for every near-miss, only on a click.
  const [variantTarget, setVariantTarget] = useState<SelectedBlock | null>(null);
  const [variantDraft, setVariantDraft] = useState<SkillDraft | null>(null);
  const [variantLoading, setVariantLoading] = useState(false);

  useEffect(() => {
    if (tab === "skills" && skills === null) {
      api.get<{ skills: SkillStatus[] }>("/profile/skills/status")
        .then((r) => setSkills(r.skills))
        .catch(() => setSkills([]));
    }
    if (tab === "skills" && skillScores === null) {
      api.get<{ skills: SkillScore[] }>(`/pipeline/${appId}/skills-scoring`)
        .then((r) => setSkillScores(r.skills))
        .catch(() => setSkillScores([]));
    }
  }, [tab, skills, skillScores, appId]);

  async function draftVariant(block: SelectedBlock): Promise<SkillDraft> {
    return api.post<SkillDraft>("/profile/skills/from-bullet", {
      title: block.title,
      bullet: block.bullet,
      source_facts: block.source_facts,
    });
  }

  async function handleGenerateVariant(block: SelectedBlock) {
    setVariantTarget(block);
    setVariantLoading(true);
    try {
      const d = await draftVariant(block);
      setVariantDraft(d);
    } catch {
      setVariantTarget(null);
    } finally {
      setVariantLoading(false);
    }
  }

  const included = retrieval?.selected_resume_blocks ?? [];
  // Near-misses are the space-constrained exclusions (scored well, just didn't fit) —
  // shown separately from other alternates per Section 3G's distinction between a
  // space-constrained near-miss and a genuine quality exclusion (low score/dedup).
  const nearMisses = retrieval?.near_misses ?? [];
  const otherExcluded = retrieval?.alternate_blocks ?? [];

  return (
    <div className={styles.gapPanel}>
      <div className={styles.scoringTabs}>
        <button
          className={tab === "bullets" ? styles.scoringTabActive : styles.scoringTab}
          onClick={() => setTab("bullets")}
        >
          Bullets
        </button>
        <button
          className={tab === "skills" ? styles.scoringTabActive : styles.scoringTab}
          onClick={() => setTab("skills")}
        >
          Skills
        </button>
      </div>

      {tab === "bullets" && (
        <>
          {included.length === 0 && nearMisses.length === 0 && otherExcluded.length === 0 && (
            <p className={styles.noGaps}>No scoring data for this draft yet — regenerate to see it.</p>
          )}
          {included.length > 0 && (
            <>
              <p className={styles.scoringGroupLabel}>Included ({included.length})</p>
              {included.map((b) => (
                <div key={b.block_id} className={`${styles.scoringBlock} ${styles.scoringBlockIncluded}`}>
                  <strong>{b.title}</strong>{" "}
                  <span className={styles.scoringScore}>score {b.adjusted_score} · {b.chapter_label}</span>
                </div>
              ))}
            </>
          )}
          {nearMisses.length > 0 && (
            <>
              <p className={styles.scoringGroupLabel}>Near misses — didn&apos;t fit, but scored well ({nearMisses.length})</p>
              {nearMisses.map((b) => (
                <div
                  key={b.block_id}
                  className={`${styles.scoringBlock} ${styles.scoringBlockNearMiss} ${styles.dragHandleRow}`}
                  draggable
                  onDragStart={(e) => e.dataTransfer.setData(BULLET_DRAG_TYPE, b.block_id)}
                  title="Drag onto a bullet in the resume above to swap it in"
                >
                  <strong>{b.title}</strong>{" "}
                  <span className={styles.scoringScore}>score {b.adjusted_score} · {b.chapter_label}</span>
                  <p className={styles.scoringReason}>{b.relevance_reason}</p>
                  {variantTarget?.block_id === b.block_id ? (
                    variantLoading ? (
                      <p className={styles.scoringReason}>Drafting…</p>
                    ) : variantDraft ? (
                      <AddSkillViaAI
                        factSections={[]}
                        onDraft={() => draftVariant(b)}
                        onAccept={(draft, force) =>
                          api.post<FactCorrectionResponse>("/profile/skills", {
                            display_phrase: draft.display_phrase,
                            skill_type: draft.skill_type,
                            tags: draft.tags,
                            evidence_level: draft.evidence_level,
                            justification: draft.justification,
                            force,
                          })
                        }
                        initialDraft={variantDraft}
                        onAccepted={() => { setVariantTarget(null); setVariantDraft(null); setSkills(null); setSkillScores(null); }}
                        onCancel={() => { setVariantTarget(null); setVariantDraft(null); }}
                      />
                    ) : null
                  ) : (
                    <button className={styles.gapActionBtn} onClick={() => handleGenerateVariant(b)}>
                      Generate skill variant
                    </button>
                  )}
                </div>
              ))}
            </>
          )}
          {otherExcluded.length > 0 && (
            <>
              <p className={styles.scoringGroupLabel}>Not selected ({otherExcluded.length})</p>
              {otherExcluded.map((b) => (
                <CompareBulletRow key={b.block_id} block={b} variant="alternate" />
              ))}
            </>
          )}
        </>
      )}

      {tab === "skills" && (() => {
        const loading = skills === null || skillScores === null;
        if (loading) return <p className={styles.noGaps}>Loading…</p>;
        if (skills.length === 0) return <p className={styles.noGaps}>No skills on file yet.</p>;

        // Scored candidates (active + resume_safe) split by whether they made
        // this specific JD's top 8 — the real, per-application answer to "why
        // is this skill on my resume." Skills not in skillScores at all (e.g.
        // Developing bucket, never entered scoring) render in their own group.
        const { included, notSelected, unscored, scoreByPhrase } = groupSkillsByJdFit(skills, skillScores);

        return (
          <>
            {included.length > 0 && (
              <>
                <p className={styles.scoringGroupLabel}>On this resume ({included.length})</p>
                {included.map((s) => renderSkillRow(s, scoreByPhrase))}
              </>
            )}
            {notSelected.length > 0 && (
              <>
                <p className={styles.scoringGroupLabel}>
                  Scored, didn&apos;t make this JD&apos;s top 8 ({notSelected.length})
                </p>
                {notSelected.map((s) => renderSkillRow(s, scoreByPhrase))}
              </>
            )}
            {unscored.length > 0 && (
              <>
                <p className={styles.scoringGroupLabel}>Developing / not resume-eligible ({unscored.length})</p>
                {unscored.map((s) => renderSkillRow(s, scoreByPhrase))}
              </>
            )}
          </>
        );
      })()}
    </div>
  );
}

function GapPanel({ gaps, appId, dismissedRequirements, onDismiss, onRegenerate }: {
  gaps: GapReport;
  appId: number;
  dismissedRequirements: string[];
  onDismiss: (requirement: string) => void;
  onRegenerate: () => void;
}) {
  const missing = (gaps.missing_requirements ?? []).filter(
    (g) => !dismissedRequirements.includes(g.jd_requirement)
  );
  const weak = (gaps.weak_requirements ?? []).filter(
    (g) => !dismissedRequirements.includes(g.jd_requirement)
  );
  if (!missing.length && !weak.length) return (
    <p className={styles.noGaps}>No significant gaps identified.</p>
  );
  return (
    <div className={styles.gapPanel}>
      {/* Disclaimer (internal design notes (not in this public copy), Section 3H) — pure copy,
          no new mechanism. Points to the visibility panel for the actual "why". */}
      <p className={styles.gapDisclaimer}>
        This reflects what is and isn&apos;t included in the resume, not necessarily
        what&apos;s absent from your competencies. Fitting a resume to one page requires
        tradeoffs. See the scoring section below for more detail.
      </p>
      {missing.length > 0 && (
        <div>
          <p className={styles.gapHeading + " " + styles.gapMissing}>Missing ({missing.length})</p>
          {missing.map((g, i) => (
            <div key={i} className={styles.gapItem}>
              {g.jd_requirement}
              <RelatedBulletsHint bullets={g.related_bullets} />
              <GapResponseForm
                requirement={g.jd_requirement}
                questionForUser={g.question_for_user}
                appId={appId}
                onDismissed={onDismiss}
                onRegenerate={onRegenerate}
              />
            </div>
          ))}
        </div>
      )}
      {weak.length > 0 && (
        <div>
          <p className={styles.gapHeading + " " + styles.gapWeak}>Weak coverage ({weak.length})</p>
          {weak.map((g, i) => (
            <div key={i} className={styles.gapItem}>
              {g.jd_requirement}
              <RelatedBulletsHint bullets={g.related_bullets} />
              <GapResponseForm
                requirement={g.jd_requirement}
                appId={appId}
                onDismissed={onDismiss}
                onRegenerate={onRegenerate}
              />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function AppOverview({
  draft,
  app,
}: {
  draft: DraftPayload;
  app: { company_name: string; job_title: string; salary_min?: number | null; salary_max?: number | null; salary_source?: string | null };
}) {
  const fitScore = draft.fit_scores?.fit_score;
  const fitCategory = draft.fit_scores?.fit_category ?? "";
  const covered = draft.gap_report?.covered_requirements ?? [];
  const weak = draft.gap_report?.weak_requirements ?? [];
  const missing = draft.gap_report?.missing_requirements ?? [];
  const weaknesses = [...weak, ...missing];
  const jobSummary = draft.parsed_jd?.job_summary ?? "";

  const fitColor =
    fitScore == null ? "#64748b"
    : fitScore >= 75 ? "#4ade80"
    : fitScore >= 50 ? "#facc15"
    : "#f87171";

  const fmt = (n: number) => `$${(n / 1000).toFixed(0)}k`;
  const salaryPart =
    app.salary_min && app.salary_max ? `${fmt(app.salary_min)}–${fmt(app.salary_max)}`
    : app.salary_min ? fmt(app.salary_min)
    : app.salary_max ? fmt(app.salary_max)
    : null;

  return (
    <div className={styles.appOverview}>
      <div className={styles.overviewSummaryRow}>
        <span className={styles.overviewSummaryText}>
          {app.job_title} at {app.company_name}
          {salaryPart && <span className={styles.overviewSalarySep}> · {salaryPart}{app.salary_source === "estimated" ? " est." : ""}</span>}
        </span>
        {fitScore != null && (
          <span className={styles.overviewFitBadge} style={{ color: fitColor, borderColor: fitColor }}>
            {Math.round(fitScore)}% fit — {fitCategory}
          </span>
        )}
      </div>

      {jobSummary && (
        <p className={styles.overviewJobSummary}>{jobSummary}</p>
      )}

      {fitScore != null && (
        <div className={styles.overviewFitBar}>
          <div className={styles.overviewFitFill} style={{ width: `${Math.round(fitScore)}%`, background: fitColor }} />
        </div>
      )}

      <div className={styles.overviewColumns}>
        <div className={styles.overviewCol}>
          <p className={styles.overviewColLabel}>Strengths ({covered.length})</p>
          {covered.length === 0 ? (
            <p className={styles.overviewColEmpty}>None identified</p>
          ) : (
            <ul className={styles.overviewList}>
              {covered.map((r, i) => (
                <li key={i} className={styles.overviewListItem + " " + styles.overviewStrength}>
                  {r.jd_requirement}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className={styles.overviewCol}>
          <p className={styles.overviewColLabel}>Weaknesses ({weaknesses.length})</p>
          {weaknesses.length === 0 ? (
            <p className={styles.overviewColEmpty}>None identified</p>
          ) : (
            <ul className={styles.overviewList}>
              {weaknesses.map((r, i) => (
                <li key={i} className={styles.overviewListItem + " " + styles.overviewWeakness}>
                  {"jd_requirement" in r ? r.jd_requirement : ""}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}

function CQItem({
  item,
  onRemove,
  onSaveAnswer,
}: {
  item: { question: string; answer: string };
  onRemove: () => void;
  onSaveAnswer: (ans: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(item.answer);

  useEffect(() => { setText(item.answer); }, [item.answer]);

  return (
    <div className={styles.cqCard}>
      <div className={styles.cqQuestion}>
        <span>{item.question}</span>
        <button className={styles.cqRemove} onClick={onRemove} title="Remove">✕</button>
      </div>
      {item.answer && !editing ? (
        <div className={styles.cqAnswer}>
          <p className={styles.cqAnswerText}>{item.answer}</p>
          <button className={styles.btnCancel} onClick={() => setEditing(true)}>Edit</button>
        </div>
      ) : editing ? (
        <div className={styles.cqEditWrap}>
          <textarea
            className={styles.clEditArea}
            rows={5}
            value={text}
            onChange={(e) => setText(e.target.value)}
            autoFocus
          />
          <div className={styles.bulletEditActions}>
            <button className={styles.btnSave} onClick={() => { onSaveAnswer(text); setEditing(false); }}>Save</button>
            <button className={styles.btnCancel} onClick={() => setEditing(false)}>Cancel</button>
          </div>
        </div>
      ) : (
        <p className={styles.cqNoAnswer}>No answer yet — hit Generate Answers above.</p>
      )}
    </div>
  );
}

// ── Main component ───────────────────────────────────────────────────────────

const FUNNEL_LABEL: Record<string, string> = {
  applied: "Applied",
  screening: "Screening",
  interview: "Interview",
  offer: "Offer",
  rejected: "Rejected",
  stagnant: "Stagnant",
  archived: "Archived",
};

const SUBMITTED_STATUSES = new Set(["submitted"]);

function sortApps(apps: Application[]): Application[] {
  const active = apps.filter((a) => !SUBMITTED_STATUSES.has(a.status));
  const done = apps.filter((a) => SUBMITTED_STATUSES.has(a.status));
  const byUpdated = (a: Application, b: Application) =>
    new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime();
  return [...active.sort(byUpdated), ...done.sort(byUpdated)];
}

export default function Applications() {
  const location = useLocation();
  const [apps, setApps] = useState<Application[]>([]);
  const [trackerMap, setTrackerMap] = useState<Map<number, string>>(new Map());
  const [selected, setSelected] = useState<Application | null>(null);
  const [pdfs, setPdfs] = useState<PdfFile[]>([]);
  const [resumePdfExporting, setResumePdfExporting] = useState(false);
  const [clPdfExporting, setCLPdfExporting] = useState(false);
  const [pipelineStatus, setPipelineStatus] = useState<PipelineStatus>({
    step: null, status: "idle", error: null, draft: null,
  });
  const [clStatus, setCLStatus] = useState<CLStatus>({
    step: null, status: "idle", error: null, warning: null, draft: null,
  });
  const [clForm, setCLForm] = useState({
    cover_letter_type: "standard",
    branch_override: "auto",
  });
  const [personaGroups, setPersonaGroups] = useState<PersonaGroupOption[]>([]);
  // Document format (fonts/colors/layout — pipeline/resume_styles.py), shared
  // by both the resume and cover letter, since they render as one visual
  // identity. "auto" resolves to this user's own saved default, then the
  // global default (see docx_renderer.py's activate_style()).
  const [formatPreset, setFormatPreset] = useState("auto");
  const [clLetterText, setCLLetterText] = useState("");
  const [clSalutation, setCLSalutation] = useState("Dear Hiring Team,");
  const [clSalutationReview, setCLSalutationReview] = useState(false);
  const [clEditing, setCLEditing] = useState(false);

  // Custom questions state
  const [cqItems, setCQItems] = useState<Array<{ question: string; answer: string }>>([]);
  const [cqNewText, setCQNewText] = useState("");
  const [cqStatus, setCQStatus] = useState<"idle" | "running" | "complete" | "error">("idle");
  const [cqError, setCQError] = useState("");

  const [submitState, setSubmitState] = useState<"idle" | "saving" | "done">("idle");

  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const clPollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const cqPollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    Promise.all([
      api.get<Application[]>("/applications/"),
      api.get<TrackerCard[]>("/tracker/"),
    ]).then(([appList, cards]) => {
      setApps(appList);
      const map = new Map<number, string>();
      for (const c of cards) {
        if (c.application_id != null) map.set(c.application_id, c.funnel_status);
      }
      setTrackerMap(map);
      // Auto-select if navigated from Overview
      const selectId = (location.state as { selectId?: number } | null)?.selectId;
      if (selectId) {
        const target = appList.find((a) => a.id === selectId);
        if (target) selectApp(target);
      }
    }).catch(() => {});
  }, []);

  // Cover-letter Branch dropdown must offer this user's own real persona
  // groups (role_families.yaml), not a hardcoded list that only ever
  // matched one person — same fix/endpoint as StartSchematicBuilder.tsx.
  useEffect(() => {
    api.get<{ persona_groups: PersonaGroupOption[] }>("/profile/persona-groups")
      .then((r) => setPersonaGroups(r.persona_groups))
      .catch(() => {});
  }, []);

  useEffect(() => {
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      if (clPollRef.current) clearInterval(clPollRef.current);
      if (cqPollRef.current) clearInterval(cqPollRef.current);
    };
  }, []);

  async function selectApp(a: Application) {
    if (pollRef.current) clearInterval(pollRef.current);
    setSubmitState("idle");
    setPdfs([]);
    const full = await api.get<Application>(`/applications/${a.id}`);
    api.get<PdfFile[]>(`/applications/${a.id}/pdfs`).then(setPdfs).catch(() => {});
    setSelected(full);

    // Check if there's already a draft or a run in progress
    const status = await api.get<PipelineStatus>(`/pipeline/${a.id}/status`).catch(
      () => ({ step: null, status: "idle" as const, error: null, draft: null })
    );
    setPipelineStatus(status);

    if (status.status === "running") {
      startPolling(a.id);
    }

    // Also check CL status
    const clStat = await api.get<CLStatus>(`/pipeline/${a.id}/cover-letter/status`).catch(
      () => ({ step: null, status: "idle" as const, error: null, warning: null, draft: null })
    );
    setCLStatus(clStat);
    if (clStat.draft?.letter_text) setCLLetterText(clStat.draft.letter_text);
    if (clStat.draft?.salutation) { setCLSalutation(clStat.draft.salutation); setCLSalutationReview(clStat.draft.salutation_requires_review ?? false); }
    if (clStat.status === "running") startCLPolling(a.id);

    // Load custom questions
    const cqData = await api.get<{ questions: Array<{ question: string; answer: string } | string> }>(
      `/pipeline/${a.id}/questions`
    ).catch(() => ({ questions: [] }));
    const normalized = cqData.questions.map((q) =>
      typeof q === "string" ? { question: q, answer: "" } : q
    );
    setCQItems(normalized);
    setCQStatus("idle");
    setCQError("");
  }

  function startPolling(appId: number) {
    if (pollRef.current) clearInterval(pollRef.current);
    pollRef.current = setInterval(async () => {
      const status = await api.get<PipelineStatus>(`/pipeline/${appId}/status`);
      setPipelineStatus(status);
      if (status.status !== "running") {
        clearInterval(pollRef.current!);
        pollRef.current = null;
        if (status.status === "complete") {
          api.get<Application[]>("/applications/").then(setApps);
        }
      }
    }, 2000);
  }

  function startCLPolling(appId: number) {
    if (clPollRef.current) clearInterval(clPollRef.current);
    clPollRef.current = setInterval(async () => {
      const status = await api.get<CLStatus>(`/pipeline/${appId}/cover-letter/status`);
      setCLStatus(status);
      if (status.draft?.letter_text) setCLLetterText(status.draft.letter_text);
      if (status.draft?.salutation) { setCLSalutation(status.draft.salutation); setCLSalutationReview(status.draft.salutation_requires_review ?? false); }
      if (status.status !== "running") {
        clearInterval(clPollRef.current!);
        clPollRef.current = null;
      }
    }, 2000);
  }

  async function handleRunCL(e: React.FormEvent) {
    e.preventDefault();
    if (!selected) return;
    setCLStatus({ step: "route_branch", status: "running", error: null, draft: null, warning: null });
    setCLLetterText("");
    setCLSalutation("Dear Hiring Team,");
    setCLSalutationReview(false);
    setCLEditing(false);
    await api.post(`/pipeline/${selected.id}/cover-letter/run`, clForm);
    startCLPolling(selected.id);
  }

  async function handleSaveSalutation() {
    if (!selected) return;
    await api.patch(`/pipeline/${selected.id}/cover-letter/edit`, { letter_text: clLetterText, salutation: clSalutation });
  }

  async function handleSaveCLEdit() {
    if (!selected) return;
    await api.patch(`/pipeline/${selected.id}/cover-letter/edit`, { letter_text: clLetterText, salutation: clSalutation });
    setCLEditing(false);
  }

  async function handleAddQuestion() {
    if (!selected || !cqNewText.trim()) return;
    const updated = [...cqItems, { question: cqNewText.trim(), answer: "" }];
    setCQItems(updated);
    setCQNewText("");
    await api.put(`/pipeline/${selected.id}/questions`, {
      questions: updated.map((q) => q.question),
    });
  }

  async function handleRemoveQuestion(i: number) {
    if (!selected) return;
    const updated = cqItems.filter((_, idx) => idx !== i);
    setCQItems(updated);
    await api.put(`/pipeline/${selected.id}/questions`, {
      questions: updated.map((q) => q.question),
    });
  }

  async function handleGenerateAnswers() {
    if (!selected) return;
    setCQStatus("running");
    setCQError("");
    await api.post(`/pipeline/${selected.id}/questions/generate`);
    cqPollRef.current = setInterval(async () => {
      const s = await api.get<{
        status: string; error: string | null;
        items: Array<{ question: string; answer: string }>;
      }>(`/pipeline/${selected.id}/questions/status`);
      if (s.status !== "running") {
        clearInterval(cqPollRef.current!);
        cqPollRef.current = null;
        if (s.status === "complete") {
          setCQItems(s.items);
          setCQStatus("complete");
        } else {
          setCQStatus("error");
          setCQError(s.error ?? "Unknown error");
        }
      }
    }, 2000);
  }

  async function handleSaveCQAnswer(i: number, answer: string) {
    if (!selected) return;
    const updated = cqItems.map((q, idx) => idx === i ? { ...q, answer } : q);
    setCQItems(updated);
    await api.put(`/pipeline/${selected.id}/questions`, { questions: updated });
  }

  async function handleRoleFamilyChange(e: React.ChangeEvent<HTMLSelectElement>) {
    if (!selected) return;
    const value = e.target.value;
    await api.patch(`/applications/${selected.id}/role-family`, { role_family: value });
    setSelected({ ...selected, role_family: value });
  }

  async function handleRunPipeline() {
    if (!selected) return;
    setPipelineStatus({ step: "parse_jd", status: "running", error: null, draft: null });
    await api.post(`/pipeline/${selected.id}/run?format_preset_override=${encodeURIComponent(formatPreset)}`);
    startPolling(selected.id);
  }

  function handleBulletEdit(si: number, bi: number, text: string) {
    setPipelineStatus((prev) => {
      if (!prev.draft) return prev;
      const draft = JSON.parse(JSON.stringify(prev.draft)) as DraftPayload;
      const sections = draft.draft3.draft2_content.draft1_content.experience_sections;
      if (sections[si]?.bullets[bi]) {
        sections[si].bullets[bi].full_bullet = text;
        const parts = text.split(":");
        sections[si].bullets[bi].label = parts[0]?.trim() ?? "";
        sections[si].bullets[bi].text = parts.slice(1).join(":").trim();
      }
      return { ...prev, draft };
    });
  }

  // Drag-and-drop swap handlers (internal design notes (not in this public copy), Section
  // J follow-up) — the API call itself happens inside ResumePreview (matching
  // the existing edit-in-place pattern), these just sync local state with the
  // server response afterward.
  function handleBulletSwap(si: number, bi: number, bullet: Bullet) {
    setPipelineStatus((prev) => {
      if (!prev.draft) return prev;
      const draft = JSON.parse(JSON.stringify(prev.draft)) as DraftPayload;
      const sections = draft.draft3.draft2_content.draft1_content.experience_sections;
      if (sections[si]?.bullets[bi]) {
        sections[si].bullets[bi] = bullet;
      }
      return { ...prev, draft };
    });
  }

  function handleSkillSwap(index: number, newPhrase: string) {
    setPipelineStatus((prev) => {
      if (!prev.draft) return prev;
      const draft = JSON.parse(JSON.stringify(prev.draft)) as DraftPayload;
      const skills = draft.draft3.draft2_content.draft1_content.skills;
      if (index < skills.length) {
        skills[index] = newPhrase;
      }
      return { ...prev, draft };
    });
  }

  async function handleExportPDF() {
    if (!selected) return;
    setResumePdfExporting(true);
    try {
      const res = await fetch(
        `/api/pipeline/${selected.id}/export/pdf?format_preset_override=${encodeURIComponent(formatPreset)}`,
        { method: "POST", headers: { Authorization: `Bearer ${localStorage.getItem("token")}` } }
      );
      if (!res.ok) { alert("PDF export failed"); return; }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${selected.company_name} - ${selected.job_title} - Resume.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } finally {
      setResumePdfExporting(false);
    }
  }

  async function handleExportCLPDF() {
    if (!selected) return;
    setCLPdfExporting(true);
    try {
      const res = await fetch(
        `/api/pipeline/${selected.id}/cover-letter/export/pdf?format_preset_override=${encodeURIComponent(formatPreset)}`,
        { method: "POST", headers: { Authorization: `Bearer ${localStorage.getItem("token")}` } }
      );
      if (!res.ok) { alert("PDF export failed"); return; }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${selected.company_name} - ${selected.job_title} - Cover Letter.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } finally {
      setCLPdfExporting(false);
    }
  }

  const draft1Content = pipelineStatus.draft?.draft3?.draft2_content?.draft1_content ?? null;
  const fitScore = pipelineStatus.draft?.fit_scores?.fit_score;
  const fitCategory = pipelineStatus.draft?.fit_scores?.fit_category;

  return (
    <div className={styles.layout}>
      {/* ── Left list pane ── */}
      <div className={styles.listPane}>
        <h1 className={styles.heading}>Applications</h1>
        {apps.length === 0 && <p className={styles.empty}>No applications yet.</p>}
        {(() => {
          const sorted = sortApps(apps);
          const firstSubmittedIdx = sorted.findIndex((a) => SUBMITTED_STATUSES.has(a.status));
          return sorted.map((a, idx) => (
            <Fragment key={a.id}>
              {idx === firstSubmittedIdx && firstSubmittedIdx > 0 && (
                <div className={styles.listDivider}>Submitted</div>
              )}
              <button
                className={`${styles.listItem} ${selected?.id === a.id ? styles.listItemActive : ""} ${SUBMITTED_STATUSES.has(a.status) ? styles.listItemMuted : ""}`}
                onClick={() => selectApp(a)}
              >
                <div className={styles.listItemRow}>
                  <span className={styles.listTitle}>{a.company_name}</span>
                  {trackerMap.has(a.id) ? (
                    <span className={`${styles.funnelBadge} ${styles["funnel_" + trackerMap.get(a.id)]}`}>
                      {FUNNEL_LABEL[trackerMap.get(a.id)!] ?? trackerMap.get(a.id)}
                    </span>
                  ) : !SUBMITTED_STATUSES.has(a.status) && (
                    <span className={`${styles.fitPill} ${styles["fit_" + (a.fit_category ?? "tbd")]}`}>
                      {{"core":"Core","stretch":"Stretch","step":"Step","skip":"Skip","flag":"Flag"}[a.fit_category ?? ""] ?? "TBD"}
                    </span>
                  )}
                </div>
                <span className={styles.listSub}>{a.job_title}</span>
                {formatSalary(a) && <span className={styles.listMeta}>{formatSalary(a)}</span>}
              </button>
            </Fragment>
          ));
        })()}
      </div>

      {/* ── Right detail pane ── */}
      <div className={styles.detailPane}>
        {!selected ? (
          <p className={styles.placeholder}>Select an application to begin.</p>
        ) : (
          <>
            {/* Application overview */}
            <div className={styles.overview}>
              <div className={styles.overviewMain}>
                <h2 className={styles.detailTitle}>{selected.company_name}</h2>
                <p className={styles.detailRole}>{selected.job_title}</p>
              </div>
              <div className={styles.overviewMeta}>
                {formatSalary(selected) && (
                  <span className={styles.metaChip}>{formatSalary(selected)}</span>
                )}
                <select
                  className={styles.roleFamilySelect}
                  value={selected.role_family ?? ""}
                  onChange={handleRoleFamilyChange}
                >
                  <option value="" disabled>Role family</option>
                  {personaGroups.flatMap((pg) => pg.role_families).map((rf) => (
                    <option key={rf} value={rf}>{rf}</option>
                  ))}
                </select>
                {fitScore !== undefined && (
                  <span className={`${styles.metaChip} ${styles.fitChip}`}>
                    {Math.round(fitScore)}% fit — {fitCategory}
                  </span>
                )}
                {selected.cover_letter_required && (
                  <span className={styles.metaChipWarn}>Cover letter required</span>
                )}
              </div>
            </div>

            {/* ── Application overview ── */}
            {pipelineStatus.draft && (
              <AppOverview draft={pipelineStatus.draft} app={selected} />
            )}

            {/* ── Resume section ── */}
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h3 className={styles.sectionTitle}>Resume — Draft 1</h3>
                <div className={styles.sectionActions}>
                  <select
                    className={styles.clSelect}
                    value={formatPreset}
                    onChange={(e) => setFormatPreset(e.target.value)}
                    title="Document format — applies to both resume and cover letter"
                  >
                    <option value="auto">Format: My default</option>
                    <option value="presentation_spec_v1">Format: Classic</option>
                    <option value="clinical_clean_v1">Format: Clean</option>
                  </select>
                  {pipelineStatus.status !== "running" && (
                    <button className={styles.btnPrimary} onClick={handleRunPipeline}>
                      {pipelineStatus.status === "complete" ? "Regenerate" : "Generate Resume"}
                    </button>
                  )}
                  {pipelineStatus.status === "complete" && (
                    <>
                      <button
                        className={styles.btnSecondary}
                        onClick={handleExportPDF}
                        disabled={resumePdfExporting}
                      >
                        {resumePdfExporting ? "Exporting…" : "Export PDF"}
                      </button>
                    </>
                  )}
                </div>
              </div>

              {pipelineStatus.status === "running" && (
                <ProgressBar step={pipelineStatus.step} status={pipelineStatus.status} />
              )}
              {pipelineStatus.status === "error" && (
                <p className={styles.errorMsg}>{pipelineStatus.error}</p>
              )}
              {/* Regression protection (internal design notes (not in this public copy), Section 3A) —
                  warn but allow, never blocks the regeneration. A persistent row per requirement
                  will also land in the visibility panel (Section 3H, not yet built) — this is
                  the "immediately after regeneration" half of the two-surface design. */}
              {pipelineStatus.status === "complete" &&
                (pipelineStatus.draft?.regression_warnings?.length ?? 0) > 0 && (
                  <div className={styles.warningMsg}>
                    {pipelineStatus.draft!.regression_warnings!.map((w) => (
                      <p key={w.jd_requirement}>
                        Heads up — regenerating changed &lsquo;{w.jd_requirement}&rsquo; from
                        covered to {w.new_status}. The bullet that covered it isn&apos;t in this
                        draft.
                      </p>
                    ))}
                  </div>
                )}

              {draft1Content && (
                <>
                  <p className={styles.editHint}>
                    Click any bullet to edit it inline. Click Compare next to any section (or
                    Skills) to see other real, scored candidates and drag one in — this only
                    changes what&apos;s shown on this draft; your saved facts, skills, and
                    bullets are never touched.
                  </p>
                  <ResumePreview
                    content={draft1Content}
                    appId={selected.id}
                    retrieval={pipelineStatus.draft?.retrieval}
                    onBulletEdit={handleBulletEdit}
                    onBulletSwap={handleBulletSwap}
                    onSkillSwap={handleSkillSwap}
                  />
                </>
              )}
            </section>

            {/* ── Gaps section ── */}
            {pipelineStatus.draft && (
              <section className={styles.section}>
                <h3 className={styles.sectionTitle}>Identified Gaps</h3>
                <GapPanel
                  gaps={pipelineStatus.draft.gap_report}
                  appId={selected.id}
                  dismissedRequirements={
                    selected.dismissed_gap_requirements
                      ? JSON.parse(selected.dismissed_gap_requirements)
                      : []
                  }
                  onDismiss={(requirement) => {
                    setSelected((s) => {
                      if (!s) return s;
                      const current = s.dismissed_gap_requirements
                        ? JSON.parse(s.dismissed_gap_requirements)
                        : [];
                      return {
                        ...s,
                        dismissed_gap_requirements: JSON.stringify([...current, requirement]),
                      };
                    });
                  }}
                  onRegenerate={handleRunPipeline}
                />
              </section>
            )}

            {/* ── Scoring / visibility panel (internal design notes (not in this public copy), Section 3H) ── */}
            {pipelineStatus.draft && (
              <section className={styles.section}>
                <h3 className={styles.sectionTitle}>Scoring Details</h3>
                <ScoringPanel appId={selected.id} retrieval={pipelineStatus.draft.retrieval} />
              </section>
            )}

            {/* ── Cover letter ── */}
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h3 className={styles.sectionTitle}>Cover Letter — Draft 1</h3>
                <div className={styles.sectionActions}>
                  {clStatus.status === "complete" && (
                    <>
                      <button
                        className={styles.btnSecondary}
                        onClick={handleExportCLPDF}
                        disabled={clPdfExporting}
                      >
                        {clPdfExporting ? "Exporting…" : "Export PDF"}
                      </button>
                    </>
                  )}
                </div>
              </div>

              {/* Setup form — shown when idle or to regenerate */}
              {clStatus.status !== "running" && (
                <form onSubmit={handleRunCL} className={styles.clForm}>
                  <div className={styles.clFormRow}>
                    <label className={styles.clLabel}>
                      Letter type
                      <select
                        className={styles.clSelect}
                        value={clForm.cover_letter_type}
                        onChange={(e) => setCLForm((p) => ({ ...p, cover_letter_type: e.target.value }))}
                      >
                        <option value="standard">Standard</option>
                        <option value="short">Short</option>
                        <option value="high_priority">High priority</option>
                      </select>
                    </label>
                    <label className={styles.clLabel}>
                      Branch
                      <select
                        className={styles.clSelect}
                        value={clForm.branch_override}
                        onChange={(e) => setCLForm((p) => ({ ...p, branch_override: e.target.value }))}
                      >
                        <option value="auto">Auto (recommended)</option>
                        {personaGroups.map((pg) => (
                          <option key={pg.persona_group} value={pg.persona_group}>
                            {pg.persona_group}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <button className={styles.btnPrimary} type="submit">
                    {clStatus.status === "complete" ? "Regenerate" : "Generate Cover Letter"}
                  </button>
                </form>
              )}

              {clStatus.status === "running" && (
                <ProgressBar step={clStatus.step} status={clStatus.status} />
              )}
              {clStatus.status === "error" && (
                <p className={styles.errorMsg}>{clStatus.error}</p>
              )}
              {clStatus.warning && (
                <p className={styles.warningMsg}>{clStatus.warning}</p>
              )}

              {clStatus.status === "complete" && clLetterText && (
                <div className={styles.clPreview}>
                  {/* Salutation row */}
                  <div className={styles.clSalutationRow}>
                    <input
                      className={styles.clSalutationInput}
                      value={clSalutation}
                      onChange={(e) => setCLSalutation(e.target.value)}
                    />
                    <button className={styles.btnSalutationSave} onClick={handleSaveSalutation}>Save</button>
                    {clSalutationReview && (
                      <span className={styles.clSalutationReview} title="Verify this salutation before sending">Review</span>
                    )}
                  </div>
                  {clEditing ? (
                    <div className={styles.clEditWrap}>
                      <textarea
                        className={styles.clEditArea}
                        rows={20}
                        value={clLetterText}
                        onChange={(e) => setCLLetterText(e.target.value)}
                        autoFocus
                        spellCheck={true}
                      />
                      <div className={styles.clEditActions}>
                        <button className={styles.btnSave} onClick={handleSaveCLEdit}>Save</button>
                        <button className={styles.btnCancel} onClick={() => setCLEditing(false)}>Cancel</button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className={styles.clText}>{clLetterText}</div>
                      <button
                        className={styles.btnSecondary}
                        style={{ marginTop: "0.75rem" }}
                        onClick={() => setCLEditing(true)}
                      >
                        Edit
                      </button>
                    </>
                  )}
                </div>
              )}
            </section>

            {/* ── Custom questions ── */}
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h3 className={styles.sectionTitle}>Custom Questions</h3>
                {cqItems.some((q) => q.question) && cqStatus !== "running" && (
                  <button className={styles.btnPrimary} onClick={handleGenerateAnswers}>
                    {cqStatus === "complete" ? "Regenerate Answers" : "Generate Answers"}
                  </button>
                )}
              </div>
              <p className={styles.editHint}>
                Type each application question below. Generate Answers drafts a response for each using your background and the JD.
              </p>

              {cqItems.map((item, i) => (
                <CQItem
                  key={i}
                  item={item}
                  onRemove={() => handleRemoveQuestion(i)}
                  onSaveAnswer={(ans) => handleSaveCQAnswer(i, ans)}
                />
              ))}

              {cqStatus === "running" && (
                <p className={styles.editHint} style={{ color: "#6366f1" }}>Generating answers…</p>
              )}
              {cqStatus === "error" && (
                <p className={styles.errorMsg}>{cqError}</p>
              )}

              <div className={styles.cqAddRow}>
                <input
                  className={styles.cqInput}
                  placeholder="Add a question from the application form…"
                  value={cqNewText}
                  onChange={(e) => setCQNewText(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleAddQuestion()}
                />
                <button
                  className={styles.btnPrimary}
                  onClick={handleAddQuestion}
                  disabled={!cqNewText.trim()}
                >
                  Add
                </button>
              </div>
            </section>

            {/* ── PDFs ── */}
            {pdfs.length > 0 && (
              <section className={styles.section}>
                <h3 className={styles.sectionTitle}>Final PDFs</h3>
                <div className={styles.pdfList}>
                  {pdfs.map((f) => (
                    <a
                      key={f.name}
                      className={styles.pdfLink}
                      href={`/api/applications/${selected!.id}/pdfs/${encodeURIComponent(f.name)}`}
                      target="_blank"
                      rel="noreferrer"
                      download={f.name}
                    >
                      <span className={styles.pdfIcon}>📄</span>
                      {f.name}
                    </a>
                  ))}
                </div>
              </section>
            )}

            {/* ── Submit ── */}
            <section className={styles.section}>
              {submitState === "done" || selected.status === "submitted" ? (
                <p className={styles.submittedMsg}>
                  Submitted — this application is now in your Tracker.
                </p>
              ) : (
                <button
                  className={styles.btnSubmit}
                  disabled={submitState === "saving"}
                  onClick={async () => {
                    setSubmitState("saving");
                    try {
                      await api.patch(`/applications/${selected.id}/status`, { status: "submitted" });
                      setSelected((s) => s ? { ...s, status: "submitted" } : s);
                      setApps((prev) =>
                        prev.map((a) =>
                          a.id === selected.id ? { ...a, status: "submitted" } : a
                        )
                      );
                      setSubmitState("done");
                    } catch {
                      setSubmitState("idle");
                    }
                  }}
                >
                  {submitState === "saving" ? "Submitting…" : "Mark as Submitted"}
                </button>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}
