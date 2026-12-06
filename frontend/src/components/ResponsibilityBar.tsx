import type { AppState } from "../types";
import { MODE_LABEL } from "../perm";

/** 实时办理责任提示：任何页面都能看到当前现场/后文各归谁。 */
export default function ResponsibilityBar({ state }: { state: AppState }) {
  const r = state.responsibility;
  const air = r.current_air;
  const future = r.future;
  return (
    <div className={`resp-bar resp-${r.mode}`}>
      <span className="resp-mode">{MODE_LABEL[r.mode] ?? r.mode}</span>
      <span className="resp-cell">
        <em className="resp-tag tag-air">现场控制</em>
        {air ? <b>{air.name}（{air.title}）</b> : <b>当班导播</b>}
      </span>
      <span className="resp-cell">
        <em className="resp-tag tag-future">后文办理</em>
        {future ? <b>{future.name}（{future.title}）</b> : <b>当班导播</b>}
      </span>
      {r.mode === "staged" && (
        <span className="mini muted">
          过渡期间：在播段与时钟归旧岗，未开始内容与准备办理归新岗；任一在播段始终只有一名负责导播。
        </span>
      )}
      {r.mode === "completed" && (
        <span className="mini muted">交班已完成，旧岗的播控/退稿/调序请求会被服务端按责任阻止。</span>
      )}
      {r.mode === "revoked" && (
        <span className="mini muted">交接已撤回，现场与后文责任全部回到旧岗。</span>
      )}
      {r.mode === "emergency" && (
        <span className="mini warn">主管已实名应急接管，未接清单原样留档，未伪造新岗同意。</span>
      )}
    </div>
  );
}
