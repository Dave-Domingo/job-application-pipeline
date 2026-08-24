import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { AgenticChatSession, AgenticChatTurn } from "../types";
import styles from "./Page.module.css";
import acStyles from "./AgenticChat.module.css";

function parseContent(raw: unknown): Record<string, unknown> | null {
  if (typeof raw !== "string") return null;
  try {
    const parsed = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null ? parsed as Record<string, unknown> : null;
  } catch {
    return null;
  }
}

function asString(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function asStringArray(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
}

// Latest confirmed text for a schematic target_section, from turns
// strictly before turnIndex — used to render a propose turn revising an
// already-confirmed section as a diff against what it's replacing,
// rather than fresh text (internal design notes (not in this public copy)
// §4.1's two-track confirm design: this is the "should this become the
// standing rule" track, made visible as an actual diff, not a summary).
function priorConfirmedSectionText(
  turns: AgenticChatTurn[],
  turnIndex: number,
  targetSection: string
): string | null {
  let found: string | null = null;
  for (const t of turns) {
    if (t.turn_index >= turnIndex) continue;
    if (t.turn_type !== "propose") continue;
    if (typeof t.payload?.target_section !== "string" || t.payload.target_section !== targetSection) continue;
    if (!t.response) continue;
    const action = t.response.action;
    if (action !== "confirm" && action !== "edit") continue;
    const text = action === "edit" ? asString(t.response.edited_content) : asString(t.payload?.proposed_content);
    if (text) found = text;
  }
  return found;
}

// Human-readable rendering of a proposed candidate — never raw JSON. If a
// candidate_type isn't recognized (schema drift, or a future type), falls
// back to a plain key: value listing rather than breaking.
function renderCandidate(candidateType: string | null, content: Record<string, unknown> | null) {
  if (!content) return null;

  switch (candidateType) {
    case "chapter": {
      const roleTitle = content.role_title as Record<string, unknown> | undefined;
      return (
        <>
          <div className={acStyles.candidateLabel}>Experience: {asString(content.label)}</div>
          <div className={acStyles.candidateDetail}>{asString(roleTitle?.default)}</div>
        </>
      );
    }
    case "fact":
      return (
        <>
          <div className={acStyles.candidateLabel}>{asString(content.title)}</div>
          <div className={acStyles.candidateDetail}>{asString(content.mechanism_arc)}</div>
          {asStringArray(content.verified_facts).length > 0 && (
            <ul className={acStyles.candidateList}>
              {asStringArray(content.verified_facts).map((f, i) => <li key={i}>{f}</li>)}
            </ul>
          )}
        </>
      );
    case "bullet":
      return (
        <>
          <div className={acStyles.candidateLabel}>{asString(content.title)}</div>
          <div className={acStyles.candidateDetail}>{asString(content.bullet)}</div>
        </>
      );
    case "role_family": {
      const familyData = content.family_data as Record<string, unknown> | undefined;
      return (
        <>
          <div className={acStyles.candidateLabel}>{asString(content.family_key).replace(/_/g, " ")}</div>
          <div className={acStyles.candidateDetail}>
            Anchor terms: {asStringArray(familyData?.anchor_keywords).join(", ") || "—"}
          </div>
          <div className={acStyles.candidateDetail}>{asString(familyData?.positioning)}</div>
        </>
      );
    }
    case "skill":
      return (
        <div className={acStyles.candidateLabel}>
          {asString(content.display_phrase)}
          <span className={acStyles.candidateMeta}> · {asString(content.category)} · {asString(content.claim_status)}</span>
        </div>
      );
    case "claim_boundary": {
      const boundaryType = asString(content.claim_boundary_type);
      if (boundaryType === "approved_rewrites") {
        return (
          <div className={acStyles.candidateDetail}>
            "{asString(content.risky_claim)}" → "{asString(content.safe_alternative)}"
          </div>
        );
      }
      const key = boundaryType === "claimable_fundamentals" ? "tool" : "claim";
      return <div className={acStyles.candidateDetail}>{asString(content[key])}</div>;
    }
    default:
      return (
        <ul className={acStyles.candidateList}>
          {Object.entries(content).map(([k, v]) => (
            <li key={k}>{k}: {typeof v === "object" ? JSON.stringify(v) : String(v)}</li>
          ))}
        </ul>
      );
  }
}

function ResponseControls({
  turn,
  onRespond,
  submitting,
}: {
  turn: AgenticChatTurn;
  onRespond: (response: Record<string, unknown>) => void;
  submitting: boolean;
}) {
  const [asking, setAsking] = useState(false);
  const [text, setText] = useState("");

  if (turn.turn_type === "propose") {
    const conflict = turn.payload?.conflict as { existing_entry_summary?: string } | undefined;
    if (conflict && !asking) {
      // Category 3 real conflicts (internal design notes (not in this public copy)
      // §4.2) — a choice among three concrete outcomes, not an
      // open-ended correction, so real buttons instead of collapsing
      // into the free-text "ask for changes" flow. That fallback is
      // still available underneath for the case none of the three fit.
      return (
        <div className={acStyles.turnActions} style={{ flexWrap: "wrap" }}>
          <button className={styles.btn} disabled={submitting} onClick={() => onRespond({ action: "replace" })}>
            {submitting ? "…" : "Replace the old one"}
          </button>
          <button className={acStyles.secondaryBtn} disabled={submitting} onClick={() => onRespond({ action: "keep_both" })}>
            Keep both
          </button>
          <button className={acStyles.secondaryBtn} disabled={submitting} onClick={() => onRespond({ action: "discard_proposed" })}>
            Discard this one
          </button>
          <button className={acStyles.secondaryBtn} disabled={submitting} onClick={() => setAsking(true)}>
            Something else
          </button>
        </div>
      );
    }
    if (asking) {
      return (
        <div className={acStyles.askBox}>
          <textarea
            className={acStyles.askInput}
            rows={3}
            placeholder="What should be different?"
            value={text}
            onChange={(e) => setText(e.target.value)}
            autoFocus
          />
          <div className={acStyles.turnActions}>
            <button
              className={styles.btn}
              disabled={submitting || !text.trim()}
              onClick={() => onRespond({ action: "reject", reject_reason: text })}
            >
              {submitting ? "Sending…" : "Send"}
            </button>
            <button className={acStyles.secondaryBtn} onClick={() => setAsking(false)} disabled={submitting}>
              Cancel
            </button>
          </div>
        </div>
      );
    }
    return (
      <div className={acStyles.turnActions}>
        <button className={styles.btn} disabled={submitting} onClick={() => onRespond({ action: "confirm" })}>
          {submitting ? "…" : "Looks good"}
        </button>
        <button className={acStyles.secondaryBtn} disabled={submitting} onClick={() => setAsking(true)}>
          Ask for changes
        </button>
      </div>
    );
  }

  if (turn.turn_type === "clarify") {
    return (
      <div className={acStyles.askBox}>
        <textarea
          className={acStyles.askInput}
          rows={2}
          placeholder="Your answer…"
          value={text}
          onChange={(e) => setText(e.target.value)}
          autoFocus
        />
        <div className={acStyles.turnActions}>
          <button
            className={styles.btn}
            disabled={submitting || !text.trim()}
            onClick={() => onRespond({ answer: text })}
          >
            {submitting ? "Sending…" : "Send"}
          </button>
        </div>
      </div>
    );
  }

  if (turn.turn_type === "final_review") {
    if (asking) {
      return (
        <div className={acStyles.askBox}>
          <textarea
            className={acStyles.askInput}
            rows={3}
            placeholder="What should be different?"
            value={text}
            onChange={(e) => setText(e.target.value)}
            autoFocus
          />
          <div className={acStyles.turnActions}>
            <button
              className={styles.btn}
              disabled={submitting || !text.trim()}
              onClick={() => onRespond({ action: "reject", notes: text })}
            >
              {submitting ? "Sending…" : "Send"}
            </button>
            <button className={acStyles.secondaryBtn} onClick={() => setAsking(false)} disabled={submitting}>
              Cancel
            </button>
          </div>
        </div>
      );
    }
    return (
      <div className={acStyles.turnActions}>
        <button
          className={styles.btn}
          disabled={submitting}
          onClick={() => onRespond({ action: "approve", notes: null })}
        >
          {submitting ? "…" : "Approve"}
        </button>
        <button className={acStyles.secondaryBtn} disabled={submitting} onClick={() => setAsking(true)}>
          Ask for changes
        </button>
      </div>
    );
  }

  return null;
}

function TurnCard({
  turn,
  allTurns,
  isPending,
  isStuck,
  onRespond,
  onRetry,
  onAbandon,
  submitting,
  recovering,
}: {
  turn: AgenticChatTurn;
  allTurns: AgenticChatTurn[];
  isPending: boolean;
  isStuck: boolean;
  onRespond: (response: Record<string, unknown>) => void;
  onRetry: () => void;
  onAbandon: () => void;
  submitting: boolean;
  recovering: boolean;
}) {
  const candidateType = typeof turn.payload?.candidate_type === "string" ? turn.payload.candidate_type : null;
  const content = turn.turn_type === "propose" && candidateType
    ? parseContent(turn.payload?.proposed_content)
    : null;

  // schematic_builder's propose turns carry plain prose in
  // proposed_content, not a JSON-encoded candidate (target_section, not
  // candidate_type — pipeline/agentic_chat_driver.py's schema). If this
  // section was already confirmed earlier in the session, show it as a
  // diff against that prior text rather than fresh content.
  const targetSection = typeof turn.payload?.target_section === "string" ? turn.payload.target_section : null;
  const proseContent = turn.turn_type === "propose" && targetSection ? asString(turn.payload?.proposed_content) : "";
  const priorSectionText = targetSection
    ? priorConfirmedSectionText(allTurns, turn.turn_index, targetSection)
    : null;

  const compiledContent = turn.turn_type === "final_review" ? asString(turn.payload?.compiled_content) : "";

  // sample_generation is never model-authored (pipeline/agentic_chat_driver.py) —
  // the backend fills it in via a background thread after the turn is
  // already persisted (internal design notes (not in this public copy) §4.1).
  // Still null with requires_response false and no response yet means
  // it's in flight.
  const sampleGeneration = turn.turn_type === "final_review"
    ? (turn.payload?.sample_generation as
        { jd_used?: string; generated_letter?: string; error?: string } | null | undefined)
    : undefined;
  const isGeneratingSample = turn.turn_type === "final_review"
    && !turn.requires_response && !turn.response && !sampleGeneration;

  const responseSummary = (() => {
    if (!turn.response) return null;
    const r = turn.response;
    if (typeof r.action === "string") {
      if (r.action === "confirm") return "Confirmed";
      if (r.action === "reject") return `Asked for changes: "${asString(r.reject_reason ?? r.notes)}"`;
      if (r.action === "approve") {
        const summary = r.promotion_summary as {
          promoted?: number; skipped_duplicates?: number; needs_decision?: boolean;
          failed?: { candidate_type?: string; error?: unknown }[];
        } | undefined;
        if (!summary) return "Approved";
        const parts = [`${summary.promoted ?? 0} saved`];
        if (summary.skipped_duplicates) parts.push(`${summary.skipped_duplicates} already had this`);
        if (summary.needs_decision) parts.push("one needs your input above");
        if (summary.failed && summary.failed.length > 0) parts.push(`${summary.failed.length} couldn't be saved — flagged for Joe`);
        return `Approved — ${parts.join(", ")}.`;
      }
      if (r.action === "replace") return "Replaced the existing entry with this one";
      if (r.action === "keep_both") return "Kept both — asked for a distinguishing id";
      if (r.action === "discard_proposed") return "Discarded — kept the existing entry";
      return `${r.action}`;
    }
    if (typeof r.answer === "string") return `Answered: "${r.answer}"`;
    return null;
  })();

  return (
    <div
      className={`${acStyles.turnCard} ${turn.turn_type === "error" ? acStyles.turnCardError : ""} ${!isPending && turn.response ? acStyles.turnCardResolved : ""}`}
    >
      <div className={acStyles.narration}>{turn.narration}</div>

      {content && (
        <div className={acStyles.candidateBox}>{renderCandidate(candidateType, content)}</div>
      )}

      {proseContent && (
        <div className={acStyles.candidateBox}>
          <div className={acStyles.sectionLabel}>{targetSection?.replace(/_/g, " ")}</div>
          {priorSectionText ? (
            <>
              <div className={acStyles.diffTag}>Previously</div>
              <div className={acStyles.diffPrior}>{priorSectionText}</div>
              <div className={acStyles.diffTag}>Now proposing</div>
              <div className={acStyles.diffNew}>{proseContent}</div>
            </>
          ) : (
            <div className={acStyles.proseContent}>{proseContent}</div>
          )}
        </div>
      )}

      {compiledContent && <pre className={acStyles.compiledContent}>{compiledContent}</pre>}

      {turn.turn_type === "final_review" && isGeneratingSample && (
        <div className={acStyles.generatingNote}>Generating a sample letter against this schematic — this can take a minute…</div>
      )}
      {turn.turn_type === "final_review" && sampleGeneration?.error && (
        <div className={acStyles.sampleError}>Couldn't generate a sample: {sampleGeneration.error}</div>
      )}
      {turn.turn_type === "final_review" && sampleGeneration?.generated_letter && (
        <>
          {sampleGeneration.jd_used && <div className={acStyles.sampleMeta}>Generated against: {sampleGeneration.jd_used}</div>}
          <pre className={acStyles.sampleLetterBox}>{sampleGeneration.generated_letter}</pre>
        </>
      )}

      {isPending ? (
        <ResponseControls turn={turn} onRespond={onRespond} submitting={submitting} />
      ) : isStuck ? (
        <div className={acStyles.turnActions}>
          <button className={styles.btn} disabled={recovering} onClick={onRetry}>
            {recovering ? "…" : "Retry"}
          </button>
          <button className={acStyles.secondaryBtn} disabled={recovering} onClick={onAbandon}>
            Start over
          </button>
        </div>
      ) : (
        responseSummary && <div className={acStyles.responseSummary}>{responseSummary}</div>
      )}
    </div>
  );
}

export default function AgenticChat() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const navigate = useNavigate();
  const [session, setSession] = useState<AgenticChatSession | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [recovering, setRecovering] = useState(false);

  useEffect(() => {
    if (!sessionId) return;
    api.get<AgenticChatSession>(`/api/agentic-chat/sessions/${sessionId}`)
      .then(setSession)
      .catch((err) => setLoadError(err instanceof Error ? err.message : "Couldn't load this session."));
  }, [sessionId]);

  // A final_review turn's sample_generation runs in a background thread
  // (internal design notes (not in this public copy) §4.1) — poll the session
  // the same way it's already fetched on load, no new endpoint, until
  // that turn stops being "still generating."
  useEffect(() => {
    if (!sessionId || !session) return;
    const lastTurn = session.turns[session.turns.length - 1];
    const stillGenerating = lastTurn
      && lastTurn.turn_type === "final_review"
      && !lastTurn.requires_response
      && !lastTurn.response
      && !lastTurn.payload?.sample_generation;
    if (!stillGenerating) return;
    const interval = setInterval(() => {
      api.get<AgenticChatSession>(`/api/agentic-chat/sessions/${sessionId}`).then(setSession).catch(() => {});
    }, 4000);
    return () => clearInterval(interval);
  }, [sessionId, session]);

  async function handleRespond(response: Record<string, unknown>) {
    if (!sessionId) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const updated = await api.post<AgenticChatSession>(
        `/api/agentic-chat/sessions/${sessionId}/respond`,
        { response }
      );
      setSession(updated);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "The agent didn't respond. Try again.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleRetry() {
    if (!sessionId) return;
    setRecovering(true);
    setSubmitError(null);
    try {
      const updated = await api.post<AgenticChatSession>(`/api/agentic-chat/sessions/${sessionId}/retry`);
      setSession(updated);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "Retry failed. Try again, or start over.");
    } finally {
      setRecovering(false);
    }
  }

  async function handleAbandon() {
    if (!sessionId) return;
    setRecovering(true);
    setSubmitError(null);
    try {
      await api.post(`/api/agentic-chat/sessions/${sessionId}/abandon`);
      navigate("/onboarding/start");
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "Couldn't start over. Try again.");
      setRecovering(false);
    }
  }

  const heading = session?.session_type === "schematic_builder" ? "Building your voice" : "Onboarding chat";

  if (loadError) {
    return (
      <div className={styles.page}>
        <h1 className={styles.heading}>{heading}</h1>
        <p className={styles.error}>{loadError}</p>
      </div>
    );
  }

  if (!session) {
    return (
      <div className={styles.page}>
        <h1 className={styles.heading}>{heading}</h1>
        <p className={styles.empty}>Loading…</p>
      </div>
    );
  }

  const lastTurn = session.turns[session.turns.length - 1];
  const pendingTurnId = lastTurn && lastTurn.requires_response && !lastTurn.response ? lastTurn.turn_id : null;
  // Stuck: the conversation can't proceed on its own — the last turn is a
  // real turn-generation failure, not a promotion-side issue (those never
  // block the conversation at all, internal design notes (not in this public copy) §6.3).
  const stuckTurnId = lastTurn && lastTurn.turn_type === "error" ? lastTurn.turn_id : null;
  const completeMessage = session.session_type === "schematic_builder"
    ? "Your personal schematic is saved — future letters for this role family will use it."
    : "Onboarding complete — everything confirmed here has been saved to your profile.";

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>{heading}</h1>
      {session.status === "completed" && (
        <p className={acStyles.completeBanner}>{completeMessage}</p>
      )}

      <div className={acStyles.thread}>
        {session.turns.map((turn) => (
          <TurnCard
            key={turn.turn_id}
            turn={turn}
            allTurns={session.turns}
            isPending={turn.turn_id === pendingTurnId}
            isStuck={turn.turn_id === stuckTurnId}
            onRespond={handleRespond}
            onRetry={handleRetry}
            onAbandon={handleAbandon}
            submitting={submitting && turn.turn_id === pendingTurnId}
            recovering={recovering && turn.turn_id === stuckTurnId}
          />
        ))}
      </div>

      {submitError && <p className={styles.error}>{submitError}</p>}
    </div>
  );
}
