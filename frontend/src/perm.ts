import type { AppState } from "./types";

export type Scope = "current_air" | "future";

export interface Perm {
  allow: boolean;
  reason: string;
}

/** 当前用户能否操作某责任域（仅用于导播类按钮的前端置灰，服务端仍会二次拦截）。 */
export function scopePerm(state: AppState, scope: Scope, action: string): Perm {
  const { user, responsibility: r } = state;
  if (user.role !== "director") {
    // 制片人的本职业务（退稿/调序/恢复方案）不随导播交接转移
    if (user.role === "producer") return { allow: true, reason: "" };
    return { allow: false, reason: "该操作仅导播可执行" };
  }
  const owner = r[scope];
  if (!owner) return { allow: true, reason: "" };
  if (owner.id === user.id) return { allow: true, reason: "" };
  const label = scope === "current_air" ? "现场控制" : "后文办理";
  return {
    allow: false,
    reason: `${action}属于${label}责任域，当前由导播 ${owner.name} 负责，你无权操作（服务端会拦截）`,
  };
}

/** 应急接管后制片人能否操作现场播控。 */
export function airPerm(state: AppState, action: string): Perm {
  const { user, responsibility: r } = state;
  if (user.role === "producer") {
    if (r.mode === "emergency") return { allow: true, reason: "" };
    return { allow: false, reason: `制片人仅在实名应急接管后才能${action}` };
  }
  return scopePerm(state, "current_air", action);
}

export function segmentOwnerName(state: AppState, segmentId: string): string | null {
  return state.responsibility.segments[segmentId]?.director_name ?? null;
}

export const MODE_LABEL: Record<string, string> = {
  normal: "常规班次",
  staged: "分段交接过渡期",
  completed: "交接已完成",
  revoked: "交接已撤回",
  emergency: "主管应急接管中",
};

export const ITEM_STATUS_LABEL: Record<string, string> = {
  pending: "待确认",
  accepted: "已接下",
  rejected: "已拒收",
  pending_answer: "待旧岗答复",
};

export const ITEM_KIND_LABEL: Record<string, string> = {
  current: "当前段位置",
  material: "记者欠料",
  outline: "主持提纲",
  hardpoint: "下一硬点",
  question: "人工判断",
  link: "衔接问题",
};
