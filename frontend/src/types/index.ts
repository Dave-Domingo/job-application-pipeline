export interface User {
  user_id: number;
  username: string;
  email: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  username: string;
  user_id: number;
}

export interface Application {
  id: number;
  company_name: string;
  job_title: string;
  role_family: string | null;
  salary_min: number | null;
  salary_max: number | null;
  salary_source: string | null;
  status: string;
  next_step: string;
  cover_letter_required: boolean;
  output_folder: string | null;
  fit_category: string | null;
  created_at: string;
  updated_at: string;
  job_description?: string;
  notes?: string | null;
  dismissed_gap_requirements?: string | null;
}

export interface PdfFile {
  name: string;
  size: number;
}

export interface TrackerNote {
  id: number;
  body: string;
  created_at: string;
}

export type FunnelStatus = "applied" | "screening" | "interview" | "offer" | "rejected" | "stagnant" | "archived";

export interface TrackerCard {
  id: number;
  application_id: number | null;
  company_name: string;
  job_title: string;
  salary_min: number | null;
  salary_max: number | null;
  salary_source: string | null;
  funnel_status: FunnelStatus;
  applied_date: string | null;
  updated_at: string;
  notes: TrackerNote[];
}

export type AgenticTurnType = "propose" | "clarify" | "flag_rule" | "final_review" | "error";

export interface AgenticChatTurn {
  turn_id: number;
  turn_index: number;
  turn_type: AgenticTurnType;
  narration: string | null;
  payload: Record<string, unknown> | null;
  requires_response: boolean;
  response: Record<string, unknown> | null;
  created_at: string;
  responded_at: string | null;
}

export interface AgenticChatSession {
  id: number;
  session_type: string;
  status: string;
  target_context: Record<string, unknown> | null;
  created_at: string;
  turns: AgenticChatTurn[];
}

export interface RawMaterial {
  type: string;
  content: string;
}

export interface BulkIntakeResult {
  succeeded: Array<{
    filename: string;
    id: number;
    company_name: string;
    job_title: string;
    salary_min: number | null;
    salary_max: number | null;
    salary_source: string | null;
    duplicate?: boolean;
  }>;
  needs_review: Array<{
    filename: string;
    text: string;
    company_name: string | null;
    job_title: string | null;
  }>;
  failed: Array<{ filename: string; error: string }>;
}
