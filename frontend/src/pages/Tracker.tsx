import { useEffect, useRef, useState } from "react";
import {
  DndContext,
  PointerSensor,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import type { DragEndEvent } from "@dnd-kit/core";
import { useDroppable } from "@dnd-kit/core";
import { useDraggable } from "@dnd-kit/core";
import { api } from "../api/client";
import type { FunnelStatus, PdfFile, TrackerCard, TrackerNote } from "../types";
import styles from "./Tracker.module.css";

const API_BASE = "/api";

const COLUMNS: { key: FunnelStatus; label: string; muted?: boolean }[] = [
  { key: "applied", label: "Applied" },
  { key: "screening", label: "Screening" },
  { key: "interview", label: "Interview" },
  { key: "offer", label: "Offer" },
  { key: "rejected", label: "Rejected" },
  { key: "stagnant", label: "Stagnant", muted: true },
  { key: "archived", label: "Archived", muted: true },
];

function KanbanCard({
  card,
  onNotesChange,
}: {
  card: TrackerCard;
  onNotesChange: (cardId: number, notes: TrackerNote[]) => void;
}) {
  const { attributes, listeners, setNodeRef, transform, isDragging } =
    useDraggable({ id: card.id });

  const [expanded, setExpanded] = useState(false);
  const [noteText, setNoteText] = useState("");
  const [saving, setSaving] = useState(false);
  const [pdfs, setPdfs] = useState<PdfFile[]>([]);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (card.application_id == null) return;
    api.get<PdfFile[]>(`/applications/${card.application_id}/pdfs`)
      .then(setPdfs)
      .catch(() => {});
  }, [card.application_id]);

  const style = transform
    ? { transform: `translate3d(${transform.x}px,${transform.y}px,0)` }
    : undefined;

  function handleCardClick(_e: React.MouseEvent) {
    if (isDragging) return;
    setExpanded((v) => !v);
  }

  async function handleAddNote(e: React.FormEvent) {
    e.preventDefault();
    const text = noteText.trim();
    if (!text) return;
    setSaving(true);
    try {
      const note = await api.post<TrackerNote>(`/tracker/${card.id}/notes`, { body: text });
      onNotesChange(card.id, [...card.notes, note]);
      setNoteText("");
    } catch {
      // silent
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={`${styles.card} ${isDragging ? styles.dragging : ""} ${expanded ? styles.cardExpanded : ""}`}
    >
      {/* Drag handle + header */}
      <div
        className={styles.cardHeader}
        {...listeners}
        {...attributes}
        onClick={handleCardClick}
      >
        <div>
          <div className={styles.cardCompany}>{card.company_name}</div>
          <div className={styles.cardRole}>{card.job_title}</div>
          {card.salary_min && (
            <div className={styles.cardSalary}>
              ${(card.salary_min / 1000).toFixed(0)}k–$
              {((card.salary_max ?? card.salary_min) / 1000).toFixed(0)}k
              {card.salary_source === "estimated" ? " (est)" : ""}
            </div>
          )}
        </div>
        <span className={styles.expandIcon}>{expanded ? "▲" : "▼"}</span>
      </div>

      {/* Notes panel — not draggable */}
      {expanded && (
        <div className={styles.notesPanel} onClick={(e) => e.stopPropagation()}>
          {pdfs.length > 0 && (
            <div className={styles.pdfLinks}>
              {pdfs.map((f) => (
                <a
                  key={f.name}
                  className={styles.pdfLink}
                  href={`${API_BASE}/applications/${card.application_id}/pdfs/${encodeURIComponent(f.name)}`}
                  target="_blank"
                  rel="noreferrer"
                  download={f.name}
                >
                  📄 {f.name.replace(/\.pdf$/i, "")}
                </a>
              ))}
            </div>
          )}
          {card.notes.length === 0 ? (
            <p className={styles.noNotes}>No notes yet.</p>
          ) : (
            <ul className={styles.noteList}>
              {card.notes.map((n) => (
                <li key={n.id} className={styles.noteItem}>
                  <span className={styles.noteBody}>{n.body}</span>
                  <span className={styles.noteDate}>
                    {new Date(n.created_at).toLocaleDateString()}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <form className={styles.noteForm} onSubmit={handleAddNote}>
            <textarea
              ref={inputRef}
              className={styles.noteInput}
              placeholder="Add a note…"
              value={noteText}
              onChange={(e) => setNoteText(e.target.value)}
              rows={2}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleAddNote(e as unknown as React.FormEvent);
                }
              }}
            />
            <button
              type="submit"
              className={styles.noteBtn}
              disabled={saving || !noteText.trim()}
            >
              {saving ? "…" : "Add"}
            </button>
          </form>
        </div>
      )}
    </div>
  );
}

function Column({
  status,
  label,
  cards,
  onNotesChange,
  muted,
}: {
  status: FunnelStatus;
  label: string;
  cards: TrackerCard[];
  onNotesChange: (cardId: number, notes: TrackerNote[]) => void;
  muted?: boolean;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: status });
  const [collapsed, setCollapsed] = useState(muted && cards.length === 0);

  // Auto-expand when cards land here
  useEffect(() => {
    if (cards.length > 0 && collapsed && muted) setCollapsed(false);
  }, [cards.length]);

  return (
    <div
      ref={setNodeRef}
      className={`${styles.column} ${isOver ? styles.columnOver : ""} ${muted ? styles.columnMuted : ""}`}
    >
      <div
        className={styles.columnHeader}
        onClick={muted ? () => setCollapsed((v) => !v) : undefined}
        style={muted ? { cursor: "pointer" } : undefined}
      >
        <span className={muted ? styles.columnLabelMuted : undefined}>{label}</span>
        <span className={styles.count}>{cards.length}</span>
        {muted && <span className={styles.collapseIcon}>{collapsed ? "▶" : "▼"}</span>}
      </div>
      {!collapsed && (
        <div className={styles.cards}>
          {cards.length === 0 && muted && (
            <p className={styles.emptyMuted}>Drop cards here to archive</p>
          )}
          {cards.map((c) => (
            <KanbanCard key={c.id} card={c} onNotesChange={onNotesChange} />
          ))}
        </div>
      )}
    </div>
  );
}

export default function Tracker() {
  const [cards, setCards] = useState<TrackerCard[]>([]);

  useEffect(() => {
    api.get<TrackerCard[]>("/tracker/").then(setCards).catch(() => {});
  }, []);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } })
  );

  function handleNotesChange(cardId: number, notes: TrackerNote[]) {
    setCards((prev) =>
      prev.map((c) => (c.id === cardId ? { ...c, notes } : c))
    );
  }

  async function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    if (!over) return;
    const cardId = active.id as number;
    const newStatus = over.id as FunnelStatus;
    const card = cards.find((c) => c.id === cardId);
    if (!card || card.funnel_status === newStatus) return;

    setCards((prev) =>
      prev.map((c) =>
        c.id === cardId ? { ...c, funnel_status: newStatus } : c
      )
    );
    try {
      await api.patch(`/tracker/${cardId}/status`, { funnel_status: newStatus });
    } catch {
      setCards((prev) =>
        prev.map((c) =>
          c.id === cardId ? { ...c, funnel_status: card.funnel_status } : c
        )
      );
    }
  }

  const byStatus = (status: FunnelStatus) =>
    cards.filter((c) => c.funnel_status === status);

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>Tracker</h1>
      <DndContext sensors={sensors} onDragEnd={handleDragEnd}>
        <div className={styles.board}>
          {COLUMNS.map(({ key, label, muted }) => (
            <Column
              key={key}
              status={key}
              label={label}
              muted={muted}
              cards={byStatus(key)}
              onNotesChange={handleNotesChange}
            />
          ))}
        </div>
      </DndContext>
    </div>
  );
}
