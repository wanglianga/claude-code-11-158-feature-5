export type Role = "producer" | "reporter" | "host" | "director";

export interface User {
  id: string;
  name: string;
  role: Role;
  title: string;
  token: string;
}

export interface ReadinessReason {
  code: string;
  message: string;
  detail?: string;
}

export interface Readiness {
  ready: boolean;
  blocked: boolean;
  reasons: ReadinessReason[];
}

export interface OutlinePoint {
  key: string;
  label: string;
  sec: number;
}

export interface OutlineChange {
  key: string;
  label: string;
  old_sec: number;
  new_sec: number;
  removed: boolean;
  delta_sec: number;
}

export interface Segment {
  id: string;
  seq: number;
  title: string;
  kind: string;
  owner_id: string;
  host_id: string;
  expected_sec: number;
  duration_sec: number;
  min_sec: number;
  can_withdraw: boolean;
  must_play: boolean;
  compressible: boolean;
  baseline_start_sec: number;
  baseline_end_sec: number;
  status: "planned" | "airing" | "aired" | "withdrawn";
  script_status: "draft" | "submitted" | "returned";
  script_text: string;
  script_version: number;
  script_submitted_sec: number | null;
  script_late: boolean;
  audio_ready: boolean;
  outline_status: "pending" | "confirmed" | "needs_reconfirm";
  outline_text: string;
  outline_points: OutlinePoint[];
  outline_diff: OutlineChange[];
  outline_version: number;
  outline_note: string | null;
  outline_confirmed_by: string | null;
  withdrawal_reason: string | null;
  disposition: string | null;
  unplayed_reason: string | null;
  note: string | null;
  director_id?: string | null;
  plan_start_sec?: number;
  plan_end_sec?: number;
  readiness: Readiness;
  outline_duration_sec: number;
  actual_start_sec?: number;
}

export interface Fact {
  id: number;
  segment_id: string;
  title: string;
  kind: string;
  seq: number;
  owner_name: string | null;
  plan_start_sec: number;
  plan_end_sec: number;
  actual_start_sec: number | null;
  actual_end_sec: number | null;
  script_snapshot: string;
  script_version: number;
  outline_snapshot: string;
  outline_version: number;
  started_by: string | null;
  stopped_by: string | null;
  note: string | null;
}

export interface EventItem {
  id: number;
  at_sec: number;
  actor_name: string | null;
  type: string;
  segment_id: string | null;
  message: string;
  detail?: unknown;
}

export interface Todo {
  id: number;
  text: string;
  segment_id: string | null;
  segment_title: string | null;
  created_by: string | null;
  creator_name: string | null;
  created_at_sec: number;
  status: "open" | "done";
  auto: number;
}

export interface Approval {
  id: number;
  mode: "compress" | "withdraw" | "manual" | "override";
  approved_by: string;
  at_sec: number;
  available_sec: number;
  summary: Record<string, unknown>;
  items: any[];
  note: string | null;
}

export interface ProposalItem {
  id: string;
  title: string;
  from_sec: number;
  to_sec: number;
  cut_sec: number;
  changes: OutlineChange[];
  outline_change_count: number;
  points_sum_before: number;
  points_sum_after: number;
  leftover_sec: number;
  preserved_full?: boolean;
  must_play?: boolean;
  plan_start_sec?: number;
  plan_end_sec?: number;
}

export interface Proposal {
  mode: "compress";
  feasible: boolean;
  reason: string | null;
  needed_sec?: number;
  remaining_sec?: number;
  total_after_sec?: number;
  gap_after_sec?: number;
  items: ProposalItem[];
  outline_change_count: number;
  present_count: number;
  withdrawn_count: number;
  summary?: string;
  schedule?: { id: string; title: string; duration_sec: number; plan_start_sec: number; plan_end_sec: number }[];
}

export interface Recovery {
  now_sec: number;
  remaining_sec: number;
  hardpoint_sec: number;
  total_sec: number;
  gap_sec: number;
  must_min_sec: number;
  unrecoverable: boolean;
  unrecoverable_reason: string | null;
  withdraw_candidates: {
    id: string; title: string; duration_sec: number; can_withdraw: boolean; must_play: boolean;
  }[];
  compressible_candidates: {
    id: string; title: string; duration_sec: number; min_sec: number; expected_sec: number; slack_sec: number;
  }[];
  proposal: Proposal;
  mode_note: string;
}

export interface Program {
  id: string;
  title: string;
  subtitle: string;
  air_date: string;
  hardpoint_label: string;
  hardpoint_sec: number;
  clock_sec: number;
  clock_running: boolean;
  clock_real_ms: number;
  now_sec: number;
  plan_anchor_sec: number;
  remaining_sec: number;
  state_version: number;
  override_requested: number;
  override_reason: string | null;
  override_by: string | null;
  override_at_sec: number | null;
}

export type HandoverStatus = "staged" | "completed" | "revoked" | "emergency";
export type ItemStatus = "pending" | "accepted" | "rejected" | "pending_answer";
export type ResponsibilityMode = "normal" | "staged" | "completed" | "revoked" | "emergency";

export interface HandoverItem {
  id: number;
  handover_id: number;
  code: string;
  kind: "current" | "material" | "outline" | "hardpoint" | "question" | "link" | string;
  segment_id: string | null;
  title: string;
  summary: string;
  owner_hint: string | null;
  status: ItemStatus;
  is_new: number;
  reject_reason: string | null;
  question_text: string | null;
  detail: Record<string, unknown>;
  created_at_sec: number;
  updated_at_sec: number;
}

export interface HandoverMessage {
  id: number;
  handover_id: number;
  item_id: number | null;
  author_id: string | null;
  author_name: string;
  author_side: "outgoing" | "incoming" | "supervisor" | "system";
  kind: "question" | "answer" | "note" | "notice";
  text: string;
  at_sec: number;
}

export interface HandoverEvent {
  id: number;
  handover_id: number;
  at_sec: number;
  actor_id: string | null;
  actor_name: string;
  type: string;
  message: string;
  detail_json?: string | null;
}

export interface HandoverUser {
  id: string;
  name: string;
  role: Role;
  title: string;
}

export interface Handover {
  id: number;
  program_id: string;
  status: HandoverStatus;
  protocol: string;
  outgoing_id: string;
  incoming_id: string;
  supervisor_id: string;
  planned_at_sec: number | null;
  initiated_at_sec: number;
  completed_at_sec: number | null;
  revoked_at_sec: number | null;
  revoked_by: string | null;
  revoke_reason: string | null;
  emergency_at_sec: number | null;
  emergency_reason: string | null;
  note: string | null;
  new_since_issue: number;
  unresolved: Array<Record<string, unknown>>;
  detail: Record<string, unknown>;
  outgoing: HandoverUser;
  incoming: HandoverUser;
  supervisor: HandoverUser;
  items: HandoverItem[];
  messages: HandoverMessage[];
  timeline: HandoverEvent[];
  counts: Record<string, number>;
}

export interface Responsibility {
  mode: ResponsibilityMode;
  current_air: HandoverUser | null;
  future: HandoverUser | null;
  segments: Record<string, {
    director_id: string | null;
    director_name: string | null;
    scope: string;
  }>;
}

export interface SegmentExtension {
  id: number;
  segment_id: string;
  fact_id: number;
  requested_by: string;
  requested_at_sec: number;
  planned_end_sec: number;
  extend_to_sec: number;
  delta_sec: number;
  reason: string;
  handover_id: number | null;
}

export interface AppState {
  program: Program;
  user: User;
  role_label: string;
  segments: Segment[];
  schedule: Segment[];
  current: Segment | null;
  next: Segment | null;
  facts: Fact[];
  events: EventItem[];
  todos: Todo[];
  approvals: Approval[];
  recovery: Recovery;
  elapsed_live_sec: number | null;
  responsibility: Responsibility;
  active_handover: Handover | null;
  handovers: Handover[];
  extensions: SegmentExtension[];
}
