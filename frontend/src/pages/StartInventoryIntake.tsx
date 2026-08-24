import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { AgenticChatSession, RawMaterial } from "../types";
import styles from "./Page.module.css";
import siStyles from "./StartInventoryIntake.module.css";

const MATERIAL_TYPES: { value: string; label: string }[] = [
  { value: "resume_excerpt", label: "Resume excerpt" },
  { value: "role_family_hint", label: "Target role / industry" },
  { value: "writing_sample", label: "Writing sample (cover letter, etc.)" },
];

interface IdentityForm {
  name: string;
  email: string;
  phone: string;
  location: string;
  linkedin: string;
}

export default function StartInventoryIntake() {
  const navigate = useNavigate();
  const [identity, setIdentity] = useState<IdentityForm>({
    name: "", email: "", phone: "", location: "", linkedin: "",
  });
  const [materials, setMaterials] = useState<RawMaterial[]>([
    { type: "resume_excerpt", content: "" },
    { type: "role_family_hint", content: "" },
  ]);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [checkingExisting, setCheckingExisting] = useState(true);

  useEffect(() => {
    // Check for an in-progress session before showing the form at all —
    // session creation is idempotent per (user, session_type), not per
    // input, so re-submitting against an existing session would silently
    // discard whatever's typed here (internal design notes (not in this public copy) §6.3,
    // item #2). Redirecting straight into the chat avoids that entirely;
    // if that session is stuck, the chat page itself now offers real
    // Retry/Start-over actions (§6.3, item #3) — not this page's job.
    api.get<{ session: AgenticChatSession | null }>("/api/agentic-chat/sessions/active?session_type=inventory_intake")
      .then((r) => {
        if (r.session) {
          navigate(`/onboarding/chat/${r.session.id}`, { replace: true });
        } else {
          setCheckingExisting(false);
        }
      })
      .catch(() => setCheckingExisting(false));
  }, [navigate]);

  function updateMaterial(index: number, field: keyof RawMaterial, value: string) {
    setMaterials((prev) => prev.map((m, i) => (i === index ? { ...m, [field]: value } : m)));
  }

  function addMaterial() {
    setMaterials((prev) => [...prev, { type: "resume_excerpt", content: "" }]);
  }

  function removeMaterial(index: number) {
    setMaterials((prev) => prev.filter((_, i) => i !== index));
  }

  async function handleStart(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setStarting(true);
    try {
      const session = await api.post<AgenticChatSession>("/api/agentic-chat/sessions", {
        session_type: "inventory_intake",
        target_context: {
          identity,
          raw_materials: materials.filter((m) => m.content.trim().length > 0),
        },
      });
      navigate(`/onboarding/chat/${session.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't start the session.");
    } finally {
      setStarting(false);
    }
  }

  const hasContent = materials.some((m) => m.content.trim().length > 0);
  const hasRequiredIdentity = identity.name.trim().length > 0 && identity.email.trim().length > 0;

  if (checkingExisting) {
    return (
      <div className={styles.page}>
        <h1 className={styles.heading}>Start inventory intake</h1>
        <p className={styles.empty}>Checking for an in-progress session…</p>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>Start inventory intake</h1>
      <p className={styles.hint}>
        Share what you have — a resume, the kind of role you're targeting, anything you've
        written before. An agent walks you through turning it into your real profile,
        one piece at a time. You'll confirm or ask for changes on everything before it's saved.
      </p>

      <form onSubmit={handleStart} className={siStyles.form}>
        <section className={siStyles.section}>
          <h2 className={styles.subheading}>Your info</h2>
          <div className={siStyles.identityGrid}>
            {(["name", "email", "phone", "location", "linkedin"] as const).map((key) => (
              <label key={key} className={styles.label}>
                {key === "linkedin" ? "LinkedIn URL" : key.charAt(0).toUpperCase() + key.slice(1)}
                {(key === "name" || key === "email") && <span className={siStyles.required}> *</span>}
                <input
                  className={styles.input}
                  type={key === "email" ? "email" : "text"}
                  value={identity[key]}
                  onChange={(e) => setIdentity((f) => ({ ...f, [key]: e.target.value }))}
                  required={key === "name" || key === "email"}
                />
              </label>
            ))}
          </div>
        </section>

        <section className={siStyles.section}>
          <h2 className={styles.subheading}>Raw materials</h2>
          <p className={styles.hint}>Paste what you have. You don't need to organize it — that's the agent's job.</p>
          {materials.map((m, i) => (
            <div key={i} className={siStyles.materialBlock}>
              <div className={siStyles.materialHeader}>
                <select
                  className={siStyles.materialType}
                  value={m.type}
                  onChange={(e) => updateMaterial(i, "type", e.target.value)}
                >
                  {MATERIAL_TYPES.map((t) => (
                    <option key={t.value} value={t.value}>{t.label}</option>
                  ))}
                </select>
                {materials.length > 1 && (
                  <button
                    type="button"
                    className={siStyles.removeBtn}
                    onClick={() => removeMaterial(i)}
                  >
                    Remove
                  </button>
                )}
              </div>
              <textarea
                className={siStyles.materialContent}
                rows={4}
                value={m.content}
                onChange={(e) => updateMaterial(i, "content", e.target.value)}
                placeholder="Paste text here…"
              />
            </div>
          ))}
          <button type="button" className={siStyles.addBtn} onClick={addMaterial}>
            + Add another
          </button>
        </section>

        {error && <p className={styles.error}>{error}</p>}

        <button className={styles.btn} type="submit" disabled={starting || !hasContent || !hasRequiredIdentity}>
          {starting ? "Starting…" : "Start"}
        </button>
      </form>
    </div>
  );
}
