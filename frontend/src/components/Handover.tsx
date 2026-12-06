import { useEffect, useState } from "react";
import { api } from "../api";
import type { AppState, Handover, User } from "../types";
import { fmt, fromTimeInput, toTimeInput } from "../format";
import HandoverItemCard from "./HandoverItemCard";
import { ITEM_STATUS_LABEL } from "../perm";

type Run = <T = any>(path: string, body?: unknown, method?: string) => Promise<T | null>;

export default function Handover({ state, run }: { state: AppState; run: Run }) {
  const active = state.active_handover;
  return (
    <div className="handover">
      {active ? (
        <ActiveWorkbench state={state} ho={active} run={run} />
      ) : (
        <ScheduleDesk state={state} run={run} />
      )}
      <HistoryReview state={state} run={run} />
    </div>
  );
}

/* ----------------------------------------------------------- 主管班次安排 */
function ScheduleDesk({ state, run }: { state: AppState; run: Run }) {
  const [users, setUsers] = useState<User[]>([]);
  const [outgoing, setOutgoing] = useState("dir-1");
  const [incoming, setIncoming] = useState("dir-2");
  const [planned, setPlanned] = useState(toTimeInput(state.program.now_sec + 120));
  const [note, setNote] = useState("");
  const directors = users.filter((u) => u.role === "director");

  useEffect(() => {
    api<{ users: User[] }>("/api/users").then((r) => setUsers(r.users)).catch(() => undefined);
  }, []);

  return (
    <section className="card">
      <div className="card-head">
        <h2>主管班次安排</h2>
        <span className="pill muted">当前无进行中的交接</span>
      </div>
      {state.user.role !== "producer" ? (
        <div className="muted">
          轮班交接由班次主管（制片人）指定旧岗、新岗与计划交接时刻发起；发起后清单从真实在办状态生成。
        </div>
      ) : (
        <>
          <p className="muted small">
            分段交接协议：发起后未开始内容与准备办理权立即交新岗，在播段与节目时钟仍归旧岗，
            当前段安全结束且新岗逐项确认后完成最后接管。打开页面、到点、旧岗发送都不算接班。
          </p>
          <div className="schedule-grid">
            <label>
              <span>旧岗（交出方）</span>
              <select className="input" value={outgoing} onChange={(e) => setOutgoing(e.target.value)}>
                {directors.map((u) => <option key={u.id} value={u.id}>{u.name}（{u.title}）</option>)}
              </select>
            </label>
            <label>
              <span>新岗（接班人）</span>
              <select className="input" value={incoming} onChange={(e) => setIncoming(e.target.value)}>
                {directors.map((u) => <option key={u.id} value={u.id}>{u.name}（{u.title}）</option>)}
              </select>
            </label>
            <label>
              <span>计划交接时刻</span>
              <input className="input" type="time" step="1" value={planned}
                     onChange={(e) => setPlanned(e.target.value)} />
            </label>
            <label className="grow">
              <span>安排说明（可选）</span>
              <input className="input" value={note} onChange={(e) => setNote(e.target.value)}
                     placeholder="例如：午间档轮班，12:12 硬点前完成" />
            </label>
          </div>
          <div>
            <button
              className="btn btn-primary big"
              onClick={async () => {
                const plannedAt = fromTimeInput(planned);
                const r = await run("/api/handovers", {
                  outgoing_id: outgoing,
                  incoming_id: incoming,
                  planned_at_sec: plannedAt,
                  note: note || null,
                });
                if (r) setNote("");
              }}
            >
              发起轮班交接（生成真实清单）
            </button>
          </div>
        </>
      )}
    </section>
  );
}

/* ----------------------------------------------------------- 进行中：两岗并排 */
function ActiveWorkbench({ state, ho, run }: { state: AppState; ho: Handover; run: Run }) {
  const [revokeReason, setRevokeReason] = useState("");
  const [reassignTo, setReassignTo] = useState("");
  const [reassignReason, setReassignReason] = useState("");
  const [emergencyReason, setEmergencyReason] = useState("");
  const [users, setUsers] = useState<User[]>([]);
  const me = state.user;
  const isIncoming = me.id === ho.incoming_id;
  const isOutgoing = me.id === ho.outgoing_id;
  const isSupervisor = me.id === ho.supervisor_id;
  const airing = !!state.current;
  const c = ho.counts;
  const openItems = ho.items.filter((i) => i.status !== "accepted");
  const canComplete = isIncoming && !airing && openItems.length === 0;

  useEffect(() => {
    api<{ users: User[] }>("/api/users").then((r) => setUsers(r.users)).catch(() => undefined);
  }, []);
  const otherDirectors = users.filter((u) => u.role === "director" && u.id !== ho.incoming_id
    && u.id !== ho.outgoing_id);

  return (
    <>
      <section className="card ho-head-card">
        <div className="card-head">
          <h2>轮班交接进行中 · 分段协议</h2>
          <span className="pill warn">计划交接 {ho.planned_at_sec ? fmt(ho.planned_at_sec) : "未指定"}</span>
        </div>
        <div className="ho-desks">
          <div className="ho-desk ho-desk-out">
            <div className="ho-desk-role">旧岗 · 现场控制</div>
            <b>{ho.outgoing.name}</b>
            <span className="mini muted">{ho.outgoing.title}</span>
            <span className="mini">负责：在播段、节目时钟，直到当前段安全结束</span>
          </div>
          <div className="ho-arrow">→</div>
          <div className="ho-desk ho-desk-in">
            <div className="ho-desk-role">新岗 · 后文办理</div>
            <b>{ho.incoming.name}</b>
            <span className="mini muted">{ho.incoming.title}</span>
            <span className="mini">负责：未开始内容、退稿/调序/恢复等准备办理，逐项确认后接班</span>
          </div>
        </div>
        <div className="ho-counts">
          <span className="pill ok">已接下 {c.accepted ?? 0}</span>
          <span className="pill warn">待确认 {c.pending ?? 0}</span>
          <span className="pill danger">拒收 {c.rejected ?? 0}</span>
          <span className="pill danger">待答复 {c.pending_answer ?? 0}</span>
          {(c.new ?? 0) > 0 && <span className="pill danger">发起后新增 {c.new} 项（不覆盖旧确认）</span>}
        </div>
        {ho.new_since_issue === 1 && (
          <div className="warn-box">
            清单发出后出现了新的退稿/硬点风险/拖时衔接问题，已作为<strong>新增事项</strong>追加，
            新岗此前的确认不自动覆盖新事项；已正式交出的无关事项不会因此全数收回。
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-head">
          <h2>待问答与未接清单</h2>
          <span className="mini muted">缺关键说明则保持未接，不能以到点或打开页面接班</span>
        </div>
        {openItems.length === 0 ? (
          <div className="empty">
            清单已全部接下{airing ? "；当前段仍在播，等其安全结束后由新岗完成最后接管。" : "；可由新岗完成接班。"}
          </div>
        ) : (
          <div className="ho-open-list">
            {openItems.map((it) => (
              <div key={it.id} className="ho-open-row">
                <span className={`ho-item-status st-${it.status}`}>{ITEM_STATUS_LABEL[it.status]}</span>
                <b className="grow">{it.title}</b>
                <span className="mini muted">{it.segment_id ?? "本期"}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-head">
          <h2>交接清单（从真实在办状态产生，逐项确认）</h2>
        </div>
        <div className="ho-items">
          {ho.items.map((it) => (
            <HandoverItemCard key={it.id} state={state} ho={ho} item={it} run={run} />
          ))}
        </div>
      </section>

      <section className="card ho-actions">
        <div className="card-head"><h2>交接动作</h2></div>
        {isIncoming && (
          <div className="row gap wrap">
            <button
              className="btn btn-primary big"
              disabled={!canComplete}
              title={canComplete ? "" : airing ? "当前段仍在播出，安全结束后才能接管现场" : "仍有未接/拒收/待答项"}
              onClick={() => run(`/api/handovers/${ho.id}/complete`, {})}
            >
              新岗完成接班（现场+后文统一接管）
            </button>
            <span className="mini muted">
              {airing ? "当前段在播，完成按钮保持禁用。" : openItems.length > 0 ? `还有 ${openItems.length} 项未接。` : "责任将自此刻起统一归你。"}
            </span>
          </div>
        )}
        {(isIncoming || isOutgoing) && (
          <div className="row gap wrap">
            <input className="input grow" placeholder="撤回原因（双方均可撤回，撤回后责任全部回旧岗）"
                   value={revokeReason} onChange={(e) => setRevokeReason(e.target.value)} />
            <button className="btn btn-danger" disabled={revokeReason.trim().length === 0}
                    onClick={async () => {
                      await run(`/api/handovers/${ho.id}/revoke`, { reason: revokeReason });
                      setRevokeReason("");
                    }}>
              撤回本次交接
            </button>
          </div>
        )}
        {isSupervisor && (
          <div className="ho-supervisor">
            <div className="row gap wrap">
              <select className="input" value={reassignTo} onChange={(e) => setReassignTo(e.target.value)}>
                <option value="">选择替补新岗…</option>
                {otherDirectors.map((u) => <option key={u.id} value={u.id}>{u.name}（{u.title}）</option>)}
              </select>
              <input className="input grow" placeholder="更换接班人原因（原确认全部作废，替补重新确认）"
                     value={reassignReason} onChange={(e) => setReassignReason(e.target.value)} />
              <button className="btn btn-dark"
                      disabled={!reassignTo || reassignReason.trim().length === 0}
                      onClick={async () => {
                        await run(`/api/handovers/${ho.id}/reassign`,
                          { new_incoming_id: reassignTo, reason: reassignReason });
                        setReassignTo(""); setReassignReason("");
                      }}>
                主管更换接班人
              </button>
            </div>
            <div className="row gap wrap">
              <input className="input grow"
                     placeholder="应急接管理由（实名记录，未接清单原样保留，不伪造新岗同意）"
                     value={emergencyReason} onChange={(e) => setEmergencyReason(e.target.value)} />
              <button className="btn btn-danger" disabled={emergencyReason.trim().length === 0}
                      onClick={async () => {
                        const ok = window.confirm("确认由主管实名应急接管？未接清单将原样留档。");
                        if (!ok) return;
                        await run(`/api/handovers/${ho.id}/emergency`, { reason: emergencyReason });
                        setEmergencyReason("");
                      }}>
                主管应急接管
              </button>
            </div>
          </div>
        )}
      </section>
    </>
  );
}

/* ----------------------------------------------------------- 完整交接回看 */
function HistoryReview({ state, run }: { state: AppState; run: Run }) {
  const list = [...state.handovers].reverse();
  return (
    <section className="card">
      <div className="card-head">
        <h2>完整交接回看</h2>
        <span className="mini muted">发起、逐项确认、追问答复、新增事项、撤回/换人/应急、完成全程可追溯</span>
      </div>
      {list.length === 0 ? (
        <div className="empty">本期尚无交接记录。</div>
      ) : (
        <div className="ho-history">
          {list.map((ho) => (
            <details key={ho.id} className="ho-history-item" open={state.active_handover?.id === ho.id}>
              <summary>
                <span className={`pill st-${ho.status}`}>{statusLabel(ho.status)}</span>
                <b>#{ho.id} {ho.outgoing.name} → {ho.incoming.name}</b>
                <span className="mini muted">发起 {fmt(ho.initiated_at_sec)}</span>
                {ho.completed_at_sec && <span className="mini ok">完成 {fmt(ho.completed_at_sec)}</span>}
              </summary>
              <div className="ho-review-body">
                <div className="ho-counts">
                  <span className="pill ok">已接下 {ho.counts.accepted ?? 0}</span>
                  <span className="pill warn">待确认 {ho.counts.pending ?? 0}</span>
                  <span className="pill danger">拒收 {ho.counts.rejected ?? 0}</span>
                  <span className="pill danger">待答复 {ho.counts.pending_answer ?? 0}</span>
                </div>
                {ho.revoke_reason && <div className="warn-box">撤回原因：{ho.revoke_reason}</div>}
                {ho.emergency_reason && (
                  <div className="warn-box">应急接管：{ho.emergency_reason}；未接 {ho.unresolved.length} 项原样留档。</div>
                )}
                <div className="ho-review-items">
                  {ho.items.map((it) => (
                    <div key={it.id} className="ho-review-item">
                      <span className={`ho-item-status st-${it.status}`}>{ITEM_STATUS_LABEL[it.status]}</span>
                      <span className="grow">{it.title}</span>
                      {it.is_new === 1 && <span className="tag ho-new">新增</span>}
                    </div>
                  ))}
                </div>
                <div className="ho-timeline">
                  {ho.timeline.map((e) => (
                    <div key={e.id} className="ho-tl-row">
                      <span className="ho-tl-time">{fmt(e.at_sec)}</span>
                      <span className="ho-tl-actor">{e.actor_name}</span>
                      <span className="grow">{e.message}</span>
                    </div>
                  ))}
                </div>
                {ho.messages.length > 0 && (
                  <div className="ho-thread">
                    {ho.messages.map((m) => (
                      <div key={m.id} className={`ho-msg ho-side-${m.author_side}`}>
                        <span className="ho-msg-head">{m.author_name} · {fmt(m.at_sec)}</span>
                        <span className="ho-msg-text">{m.text}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </details>
          ))}
        </div>
      )}
    </section>
  );
}

function statusLabel(s: string) {
  return s === "staged" ? "进行中" : s === "completed" ? "已完成" : s === "revoked" ? "已撤回" : "应急接管";
}
