import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Application, TrackerCard } from "../types";
import styles from "./Page.module.css";
import ovStyles from "./Overview.module.css";

const PIPELINE_LABEL: Record<string, string> = {
  intake_complete:          "Intake done",
  parsed_jd_complete:       "JD parsed",
  fit_scored:               "Fit scored",
  source_retrieval_complete:"Content selected",
  draft1_complete:          "Draft 1 ready",
  gap_analysis_complete:    "Gaps analyzed",
  resume_rendered:          "Resume ready",
  cover_letter_complete:    "Cover letter done",
  cover_letter_rendered:    "Cover letter ready",
  review_package_complete:  "Review package done",
  submitted:                "Submitted",
};

function friendlyStatus(s: string) {
  return PIPELINE_LABEL[s] ?? s.replace(/_/g, " ");
}

function formatSalary(min: number | null, max: number | null, source: string | null) {
  if (!min && !max) return null;
  const fmt = (n: number) => `$${(n / 1000).toFixed(0)}k`;
  const range = min && max ? `${fmt(min)}–${fmt(max)}` : min ? fmt(min) : fmt(max!);
  return source === "estimated" ? `~${range} (est)` : range;
}

export default function Overview() {
  const navigate = useNavigate();
  const [apps, setApps] = useState<Application[]>([]);
  const [cards, setCards] = useState<TrackerCard[]>([]);
  const [onboardingComplete, setOnboardingComplete] = useState(true);

  useEffect(() => {
    api.get<Application[]>("/applications/").then(setApps).catch(() => {});
    api.get<TrackerCard[]>("/tracker/").then(setCards).catch(() => {});
    api.get<{ onboarding_complete: boolean }>("/profile/")
      .then((p) => setOnboardingComplete(p.onboarding_complete))
      .catch(() => {});
  }, []);

  const statusCounts = cards.reduce<Record<string, number>>((acc, c) => {
    acc[c.funnel_status] = (acc[c.funnel_status] ?? 0) + 1;
    return acc;
  }, {});

  const activeApps = apps
    .filter((a) => a.status !== "submitted")
    .sort((a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime());

  const stagnantCount = statusCounts.stagnant ?? 0;

  const stats = [
    { label: "Active", value: activeApps.length, highlight: true },
    { label: "Applied", value: statusCounts.applied ?? 0 },
    { label: "Screening", value: statusCounts.screening ?? 0 },
    { label: "Interviews", value: statusCounts.interview ?? 0 },
    { label: "Offers", value: statusCounts.offer ?? 0 },
    { label: "Rejected", value: statusCounts.rejected ?? 0 },
    ...(stagnantCount > 0 ? [{ label: "Stagnant", value: stagnantCount, warn: true }] : []),
  ];

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>Overview</h1>

      {!onboardingComplete && (
        <div className={styles.banner}>
          Your profile isn't fully set up yet.{" "}
          <Link to="/onboarding/start" style={{ color: "inherit", fontWeight: 500 }}>
            Start inventory intake
          </Link>{" "}
          to build it from your resume and materials.
        </div>
      )}

      <div className={styles.banner}>
        Want your cover letters to sound like you specifically?{" "}
        <Link to="/onboarding/schematic/start" style={{ color: "inherit", fontWeight: 500 }}>
          Build your personal voice
        </Link>
        .
      </div>

      <div className={styles.statRow}>
        {stats.map(({ label, value, highlight, warn }) => (
          <div
            key={label}
            className={`${styles.stat} ${warn ? ovStyles.statWarn : ""}`}
          >
            <span
              className={styles.statValue}
              style={warn ? { color: "#fbbf24" } : highlight ? undefined : { color: "#cbd5e1" }}
            >
              {value}
            </span>
            <span className={styles.statLabel}>{label}</span>
          </div>
        ))}
      </div>

      <h2 className={styles.subheading}>In Progress</h2>
      {activeApps.length === 0 ? (
        <p className={styles.empty}>No active applications. Use Intake to add one.</p>
      ) : (
        <div className={ovStyles.cardGrid}>
          {activeApps.map((a) => (
            <div
              key={a.id}
              className={ovStyles.appCard}
              onClick={() => navigate("/applications", { state: { selectId: a.id } })}
            >
              <div className={ovStyles.cardTop}>
                <span className={ovStyles.cardCompany}>{a.company_name}</span>
                {a.role_family && (
                  <span className={ovStyles.roleChip}>{a.role_family}</span>
                )}
              </div>
              <span className={ovStyles.cardRole}>{a.job_title}</span>
              <div className={ovStyles.cardBottom}>
                <span className={ovStyles.pipelineStatus}>{friendlyStatus(a.status)}</span>
                {formatSalary(a.salary_min, a.salary_max, a.salary_source) && (
                  <span className={ovStyles.salary}>
                    {formatSalary(a.salary_min, a.salary_max, a.salary_source)}
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
