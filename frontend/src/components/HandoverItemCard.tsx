import { useState } from "react";
import type { AppState, Handover, HandoverItem } from "../types";
import { fmt } from "../format";
import { ITEM_KIND_LABEL, ITEM_STATUS_LABEL } from "../perm";

type Run = <T = any>(path: string, body?: unknown, method?: string) => Promise<T | null>;

const KIND_CLASS: Record<string, string> = {
  current: "ho-kind-current",
  material: "ho-kind-material",
  outline: "ho-kind-outline",
  hardpoint: "ho-kind-hard",
  question: "ho-kind-question",
  link: "ho-kind-link",
};

export default function HandoverItemCard({
  state, ho, item, run,
}: { state: AppState; ho: Handover; item: HandoverItem; run: Run }) {
  const [askText, setAskText] = useState("");
  const [rejectText, setRejectText] = useState("");
  const [answerText, setAnswerText] = useState("");
  const [noteText, setNoteText] = useState("");
  const [mode, setMode] = useState<"none" | "ask" | "reject">("none");
  const me = state.user;
  const isIncoming = me.id === ho.incoming_id;
  const isOutgoing = me.id === ho.outgoing_id;
  const staged = ho.status === "staged";
  const thread = ho.messages.filter((m) => m.item_id === item.id);
  const base = `/api/handovers/${ho.id}/items/${item.id}`;

  return (
    <div className={`ho-item ho-status-${item.status}`}>
      <div className="ho-item-head">
        <div className="ho-item-titles">
          <span className={`ho-kind ${KIND_CLASS[item.kind] ?? ""}`}>
            {ITEM_KIND_LABEL[item.kind] ?? item.kind}
          </span>
          <b>{item.title}</b>
          {item.is_new === 1 && <span className="tag ho-new">发起后新增·须单独确认</span>}
        </div>
        <span className={`ho-item-status st-${item.status}`}>
          {ITEM_STATUS_LABEL[item.status]}
        </span>
      </div>
      <div className="ho-item-summary">{item.summary}</div>
      {item.owner_hint && <div className="mini muted">找谁办：{item.owner_hint}</div>}
      {item.question_text && (
        <div className="ho-q">新岗追问：{item.question_text}</div>
      )}
      {item.reject_reason && (
        <div className="ho-reject">拒收理由：{item.reject_reason}</div>
      )}

      {thread.length > 0 && (
        <div className="ho-thread">
          {thread.map((m) => (
            <div key={m.id} className={`ho-msg ho-side-${m.author_side}`}>
              <span className="ho-msg-head">
                {m.author_name} · {sideLabel(m.author_side)} · {fmt(m.at_sec)}
              </span>
              <span className="ho-msg-text">{m.text}</span>
            </div>
          ))}
        </div>
      )}

      {staged && (
        <div className="ho-item-sides">
          <div className="ho-side ho-side-out">
            <div className="mini muted">旧岗 {ho.outgoing.name} 侧</div>
            {item.status === "pending_answer" && isOutgoing && (
              <div className="row gap wrap">
                <input
                  className="input grow"
                  placeholder="答复新岗的追问"
                  value={answerText}
                  onChange={(e) => setAnswerText(e.target.value)}
                />
                <button
                  className="btn btn-primary"
                  disabled={answerText.trim().length === 0}
                  onClick={async () => {
                    await run(`${base}/answer`, { text: answerText });
                    setAnswerText("");
                  }}
                >
                  提交答复
                </button>
              </div>
            )}
            {item.status === "pending_answer" && !isOutgoing && (
              <div className="mini warn">等待旧岗 {ho.outgoing.name} 答复</div>
            )}
            {isOutgoing && item.status !== "pending_answer" && (
              <div className="mini muted">现场控制仍在你；本项如有补充可写说明。</div>
            )}
          </div>

          <div className="ho-side ho-side-in">
            <div className="mini muted">新岗 {ho.incoming.name} 侧</div>
            {isIncoming && (
              <>
                <div className="row gap wrap">
                  {item.status !== "accepted" && (
                    <button className="btn btn-primary" onClick={() => run(`${base}/accept`, {})}>
                      确认接下
                    </button>
                  )}
                  {item.status === "accepted" && (
                    <button className="btn btn-ghost" onClick={() => run(`${base}/reset`, {})}>
                      撤回接下结论
                    </button>
                  )}
                  {item.status !== "rejected" && (
                    <button className="btn btn-danger" onClick={() => setMode(mode === "reject" ? "none" : "reject")}>
                      拒收
                    </button>
                  )}
                  {item.status === "rejected" && (
                    <button className="btn btn-ghost" onClick={() => run(`${base}/reset`, {})}>
                      撤回拒收
                    </button>
                  )}
                  <button className="btn" onClick={() => setMode(mode === "ask" ? "none" : "ask")}>
                    追问
                  </button>
                </div>
                {mode === "ask" && (
                  <div className="row gap wrap ho-inline-form">
                    <input
                      className="input grow"
                      placeholder="向旧岗追问，提交后本项保持未接"
                      value={askText}
                      onChange={(e) => setAskText(e.target.value)}
                    />
                    <button
                      className="btn btn-dark"
                      disabled={askText.trim().length === 0}
                      onClick={async () => {
                        await run(`${base}/ask`, { text: askText });
                        setAskText("");
                        setMode("none");
                      }}
                    >
                      发送追问
                    </button>
                  </div>
                )}
                {mode === "reject" && (
                  <div className="row gap wrap ho-inline-form">
                    <input
                      className="input grow"
                      placeholder="拒收原因（缺关键说明将保持未接）"
                      value={rejectText}
                      onChange={(e) => setRejectText(e.target.value)}
                    />
                    <button
                      className="btn btn-danger"
                      disabled={rejectText.trim().length === 0}
                      onClick={async () => {
                        await run(`${base}/reject`, { reason: rejectText });
                        setRejectText("");
                        setMode("none");
                      }}
                    >
                      确认拒收
                    </button>
                  </div>
                )}
              </>
            )}
            {!isIncoming && (
              <div className="mini muted">
                逐项确认仅新岗 {ho.incoming.name} 本人可操作；打开页面或到点都不构成接班。
              </div>
            )}
          </div>
        </div>
      )}

      {staged && (isIncoming || isOutgoing || me.id === ho.supervisor_id) && (
        <div className="row gap wrap ho-note-row">
          <input
            className="input grow"
            placeholder="写一条交接说明（不改确认状态，不覆盖双方正在输入的内容）"
            value={noteText}
            onChange={(e) => setNoteText(e.target.value)}
          />
          <button
            className="btn btn-ghost"
            disabled={noteText.trim().length === 0}
            onClick={async () => {
              await run(`/api/handovers/${ho.id}/note`, { text: noteText, item_id: item.id });
              setNoteText("");
            }}
          >
            留说明
          </button>
        </div>
      )}
    </div>
  );
}

function sideLabel(side: string) {
  return side === "outgoing" ? "旧岗" : side === "incoming" ? "新岗" : side === "supervisor" ? "主管" : "系统";
}
