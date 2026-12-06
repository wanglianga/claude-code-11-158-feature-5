import { useState } from "react";
import type { AppState } from "../types";
import { fmt, fromTimeInput, mmss, toTimeInput } from "../format";
import { airPerm, scopePerm } from "../perm";

type Run = <T = any>(path: string, body?: unknown, method?: string) => Promise<T | null>;

function AudioProbe({ sid }: { sid: string }) {
  const [src, setSrc] = useState<string | null>(null);
  return (
    <>
      <button className="btn btn-ghost" onClick={() => setSrc(`/api/audio/${sid}/tone.wav`)}>
        试听 {sid} 本地音源
      </button>
      {src && <audio src={src} controls autoPlay style={{ height: 32 }} />}
    </>
  );
}

export default function DirectorDesk({ state, run }: { state: AppState; run: Run }) {
  const cur = state.current;
  const nxt = state.next;
  const [confirmStop, setConfirmStop] = useState(false);
  const [overrideReason, setOverrideReason] = useState("");
  const [target, setTarget] = useState(toTimeInput(state.program.now_sec + 60));

  const planned = state.schedule;
  const readiness = nxt?.readiness;
  const air = airPerm(state, "现场播控");
  const future = scopePerm(state, "future", "后文办理");
  const handoverActive = !!state.active_handover;
  const startBlockReason = handoverActive
    ? "轮班交接进行中，新岗完成接班前不能开始下一条"
    : future.reason;

  return (
    <div className="director">
      <section className="dir-panels">
        <div className={`card now ${cur ? "airing" : ""}`}>
          <div className="card-head">
            <h2>当前播出</h2>
            {cur ? <span className="pill live">在播</span> : <span className="pill muted">无在播段</span>}
          </div>
          {cur ? (
            <>
              <div className="big-title">
                <b>{cur.id}</b> {cur.title}
              </div>
              <div className="kv">
                <span>实际开始</span>
                <b>{fmt(cur.actual_start_sec)}</b>
              </div>
              <div className="kv">
                <span>已播时长</span>
                <b className={state.elapsed_live_sec !== null && state.elapsed_live_sec > (cur.duration_sec) ? "bad" : ""}>
                  {mmss(state.elapsed_live_sec)}
                </b>
              </div>
              <div className="kv">
                <span>计划</span>
                <span>{(cur.plan_start_sec ? fmt(cur.plan_start_sec) : "--")} – {fmt(cur.plan_end_sec)}</span>
              </div>
              <div className="kv">
                <span>采用稿件</span>
                <span>v{cur.script_version} 快照已锁定</span>
              </div>
              <div className="row gap">
                {!confirmStop ? (
                  <>
                    <button className="btn btn-danger" disabled={!air.allow}
                            title={air.reason}
                            onClick={() => setConfirmStop(true)}>
                      结束本段
                    </button>
                    {!air.allow && <span className="mini warn">{air.reason}</span>}
                  </>
                ) : (
                  <>
                    <button
                      className="btn btn-danger"
                      onClick={async () => {
                        const r = await run("/api/director/stop", {});
                        setConfirmStop(false);
                        if (r) {
                          const over = (r as any).overrun_sec as number;
                          alert(over > 0
                            ? `本段超时 ${mmss(over)}，差额已变化，请到「制片编排」查看恢复建议。`
                            : "已记录实际播出。");
                        }
                      }}
                    >
                      确认结束（记录实际时间）
                    </button>
                    <button className="btn btn-ghost" onClick={() => setConfirmStop(false)}>
                      取消
                    </button>
                  </>
                )}
              </div>
            </>
          ) : (
            <div className="empty">从「下一条」开始播出，节目时钟随开始自动恢复走动。</div>
          )}
        </div>

        <div className="card next">
          <div className="card-head">
            <h2>下一条</h2>
            {readiness && <span className={`pill ${readiness.ready ? "ok" : "danger"}`}>{readiness.ready ? "可开播" : "未就绪"}</span>}
          </div>
          {nxt ? (
            <>
              <div className="big-title">
                <b>{nxt.id}</b> {nxt.title}
                {nxt.must_play && <span className="tag hard">必播</span>}
              </div>
              <div className="kv">
                <span>计划开始</span>
                <b>{fmt(nxt.plan_start_sec)}</b>
              </div>
              <div className="kv">
                <span>时长</span>
                <span>{mmss(nxt.duration_sec)}（最短 {mmss(nxt.min_sec)}）</span>
              </div>
              <div className="kv">
                <span>稿件</span>
                <span>{nxt.script_status === "submitted" ? `已交稿 v${nxt.script_version}` : "未交稿"}</span>
              </div>
              <div className="kv">
                <span>音源</span>
                <span>{nxt.audio_ready ? "已就绪（本地模拟）" : "未就绪"}</span>
              </div>
              {!readiness?.ready && (
                <div className="block-list">
                  {readiness?.reasons.map((r) => (
                    <div key={r.code} className="block-item">
                      ✕ {r.message}
                      {r.detail && <span className="mini muted"> · {r.detail}</span>}
                    </div>
                  ))}
                </div>
              )}
              {readiness?.ready && (
                <>
                  <button
                    className="btn btn-primary big"
                    disabled={handoverActive || !future.allow}
                    title={handoverActive ? startBlockReason : future.reason}
                    onClick={async () => run("/api/director/start", { segment_id: nxt.id })}
                  >
                    开始播出 {nxt.id}
                  </button>
                  {(handoverActive || !future.allow) && (
                    <div className="mini warn">{startBlockReason}</div>
                  )}
                </>
              )}
              {state.recovery.gap_sec < 0 && (
                <div className="info-box">
                  当前计划合计比硬点前剩余少 {mmss(-state.recovery.gap_sec)}：
                  可在制片编排把可压缩段加长，或补入内容，不能靠静音填缺口。
                </div>
              )}
            </>
          ) : (
            <div className="empty">没有待播计划段。</div>
          )}
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <h2>节目时钟</h2>
          <span className={`pill ${state.program.clock_running ? "ok" : "warn"}`}>
            {state.program.clock_running ? "走动中" : "已暂停"}
          </span>
        </div>
        <div className="kv">
          <span>当前</span>
          <b>{fmt(state.program.now_sec)}</b>
        </div>
        <div className="kv">
          <span>距硬点</span>
          <b>{mmss(state.program.remaining_sec)} / {state.program.hardpoint_label}</b>
        </div>
        <div className="row gap">
          <button
            className="btn"
            disabled={!state.program.clock_running || !air.allow}
            title={air.reason}
            onClick={() => run("/api/clock/pause", { note: "导播暂停" })}
          >
            暂停时钟
          </button>
          <button
            className="btn"
            disabled={state.program.clock_running || !air.allow}
            title={air.reason}
            onClick={() => run("/api/clock/resume", { note: "导播恢复" })}
          >
            恢复时钟
          </button>
          <span className="muted small">
            暂停期间时钟冻结，开始/结束记录按暂停时刻计算；重新打开应用后继续当前段。
          </span>
        </div>
        <div className="demo-advance">
          <span className="muted small">
            演示采访拖时：无在播段且时钟暂停时，可把节目时钟向前推进以演练「前段拖时」场景。
          </span>
          <div className="row gap">
            {[60, 120, 180].map((s) => (
              <button
                key={s}
                className="btn"
                disabled={state.program.clock_running || !!cur || !air.allow}
                title={air.reason}
                onClick={() => run("/api/clock/advance", { seconds: s, note: `演示推进 ${s}s` })}
              >
                +{s} 秒
              </button>
            ))}
            <input
              className="input"
              type="time"
              step="1"
              value={target}
              disabled={state.program.clock_running || !!cur || !air.allow}
              onChange={(e) => setTarget(e.target.value)}
              title="把暂停的节目时钟调到指定时刻"
            />
            <button
              className="btn"
              disabled={state.program.clock_running || !!cur || !air.allow}
              title={air.reason}
              onClick={() => {
                const targetSec = fromTimeInput(target);
                if (targetSec === null) return;
                const delta = targetSec - Math.floor(state.program.now_sec);
                if (delta > 0) run("/api/clock/advance", { seconds: delta, note: `调到 ${target}` });
              }}
            >
              调到该时刻
            </button>
          </div>
          <span className="mini muted">
            当前 {fmt(state.program.now_sec)}；仅演示用，正式播出请勿改写节目时钟。
          </span>
        </div>
        {nxt && (
          <div className="demo-audio">
            <span className="muted small">本地音源模拟（不连电台设备）：</span>
            <AudioProbe sid={nxt.id} />
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-head">
          <h2>接下来的计划（按当前时钟推算）</h2>
          {state.recovery.gap_sec > 0 && (
            <span className="pill warn">截止差额 {mmss(state.recovery.gap_sec)}</span>
          )}
        </div>
        {state.recovery.unrecoverable && (
          <div className="override-box">
            <b>无法恢复：</b> {state.recovery.unrecoverable_reason}
            {state.program.override_requested === 1 ? (
              <div className="muted">已提交临时处置申请，等待制片人受理：{state.program.override_reason}</div>
            ) : (
              <div className="override-form">
                <input
                  className="input"
                  placeholder="填写申请理由，例如：必播台号时间不足，需临时处置"
                  value={overrideReason}
                  onChange={(e) => setOverrideReason(e.target.value)}
                />
                <button
                  className="btn btn-danger"
                  disabled={overrideReason.trim().length === 0}
                  onClick={async () => {
                    await run("/api/override/request", { reason: overrideReason });
                    setOverrideReason("");
                  }}
                >
                  申请临时处置
                </button>
              </div>
            )}
          </div>
        )}
        <table className="table compact">
          <thead>
            <tr>
              <th>#</th>
              <th>栏目</th>
              <th>开始</th>
              <th>结束</th>
              <th>时长</th>
              <th>就绪</th>
            </tr>
          </thead>
          <tbody>
            {planned.map((s, i) => (
              <tr key={s.id} className={i === 0 ? "row-next" : ""}>
                <td>{i + 1}</td>
                <td>
                  <b>{s.id}</b> {s.title}
                  {s.must_play && <span className="tag hard">必播</span>}
                </td>
                <td>{fmt(s.plan_start_sec)}</td>
                <td className={(s.plan_end_sec ?? 0) > state.program.hardpoint_sec ? "bad" : ""}>
                  {fmt(s.plan_end_sec)}
                  {(s.plan_end_sec ?? 0) > state.program.hardpoint_sec && <span className="late-tag">越硬点</span>}
                </td>
                <td>{mmss(s.duration_sec)}</td>
                <td>
                  <span className={s.readiness.ready ? "ok" : "bad"}>{s.readiness.ready ? "就绪" : "缺项"}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <div className="card-head">
          <h2>恢复建议（导播批准）</h2>
          <span className={`pill ${state.recovery.unrecoverable ? "danger" : state.recovery.gap_sec > 0 ? "warn" : "ok"}`}>
            {state.recovery.unrecoverable
              ? "无法恢复"
              : state.recovery.gap_sec > 0
                ? `差额 ${mmss(state.recovery.gap_sec)}`
                : state.recovery.gap_sec < 0
                  ? `空档 ${mmss(-state.recovery.gap_sec)}`
                  : "已对准硬点"}
          </span>
        </div>
        {state.recovery.unrecoverable ? (
          <div className="warn-box">
            剩余必播最短合计 {mmss(state.recovery.must_min_sec)} 已超过距硬点剩余
            {" "}{mmss(state.recovery.remaining_sec)}，没有合法恢复方案；请在上方提交临时处置申请。
          </div>
        ) : state.recovery.gap_sec > 0 ? (
          <>
            <div className="rec-numbers">
              <div><span>剩余计划</span><b>{mmss(state.recovery.total_sec)}</b></div>
              <div><span>距硬点</span><b>{mmss(state.recovery.remaining_sec)}</b></div>
              <div><span>提纲需改</span><b>{state.recovery.proposal.outline_change_count} 处</b></div>
            </div>
            <p className="muted small">{state.recovery.proposal.summary}</p>
            <div className="row gap">
              <button
                className="btn btn-primary"
                disabled={!state.recovery.proposal.feasible || !future.allow}
                title={future.reason}
                onClick={() => run("/api/recovery/approve", { mode: "compress", note: "导播批准压缩" })}
              >
                批准自动压缩建议
              </button>
              {!future.allow && <span className="mini warn">{future.reason}</span>}
              <span className="muted small">
                也可到「制片编排」选择整段撤出或手工组合；所有方案须守恒硬点、保住必播与最短。
              </span>
            </div>
          </>
        ) : (
          <div className="muted small">
            当前计划合计 {mmss(state.recovery.total_sec)} 与距硬点剩余 {mmss(state.recovery.remaining_sec)}
            {" "}的差为 {mmss(state.recovery.gap_sec)}；不合法组合会被拒绝，不会假装准点。
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-head">
          <h2>后文办理（未开始内容的稿件退回 / 调序）</h2>
          <span className={`pill ${future.allow ? "ok" : "danger"}`}>
            {future.allow ? "你持有后文办理权" : (state.responsibility.future?.name ?? "无") + " 持有后文办理权"}
          </span>
        </div>
        <p className="muted small">
          分段交接后，未开始内容的办理权归新岗，旧岗无权改已交出的段；服务端会按真实责任拦截。
        </p>
        <table className="table compact">
          <thead>
            <tr><th>栏目</th><th>稿件</th><th>负责导播</th><th>退稿意见</th><th>操作</th></tr>
          </thead>
          <tbody>
            {state.schedule.map((s) => (
              <FutureRow key={s.id} seg={s} state={state} run={run} futureAllow={future.allow}
                         futureReason={future.reason} />
            ))}
          </tbody>
        </table>
        {!future.allow && <div className="mini warn">{future.reason}</div>}
      </section>

      <section className="card">
        <h2>现场快照</h2>
        <div className="muted small">
          两导播同时点开始时只有一个成功；本段开播后，已播事实与过去实际时长不可回写。
        </div>
      </section>
    </div>
  );
}

function FutureRow({ seg, state, run, futureAllow, futureReason }: {
  seg: AppState["schedule"][number]; state: AppState; run: Run;
  futureAllow: boolean; futureReason: string;
}) {
  const [note, setNote] = useState("");
  const owner = state.responsibility.segments[seg.id]?.director_name;
  const canReturn = seg.script_status === "submitted";
  return (
    <tr>
      <td><b>{seg.id}</b> {seg.title}</td>
      <td className="mini">{seg.script_status === "submitted" ? `已交稿 v${seg.script_version}` : seg.script_status}</td>
      <td className="mini">{owner ?? "当班导播"}</td>
      <td>
        <input className="input" placeholder="退稿原因，如：事实错误须补稿" value={note}
               disabled={!futureAllow} onChange={(e) => setNote(e.target.value)} />
      </td>
      <td>
        <button
          className="btn btn-ghost"
          disabled={!futureAllow || !canReturn}
          title={!futureAllow ? futureReason : canReturn ? "" : "尚未交稿，无需退回"}
          onClick={() => run(`/api/segments/${seg.id}/script/return`,
            { note: note || "导播退回，请核对后重交" })}
        >
          退回稿件
        </button>
      </td>
    </tr>
  );
}
