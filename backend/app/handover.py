"""直播轮班交接领域：分段交接协议、真实清单、责任域与生命周期。

协议（实现者选定：分段交接 staged）
- 发起：班次主管（制片人）指定旧岗 outgoing、新岗 incoming 与计划交接时刻。
  清单从**真实在办状态**生成（在播位置、记者欠料、主持未确认提纲、下一硬点、
  待人工判断问题），不是复制的静态文本。
- 过渡：未开始内容（future 责任域）的办理权立即交给新岗；在播段与节目时钟
  （current_air 责任域）仍归旧岗，直到当前段安全结束。
- 完成：只能由新岗逐项确认（全部 accepted）且当前无在播段后显式完成；
  拒收项、待答问题、未确认项都会拦住完成动作。打开页面、到点、旧岗发送均不接班。
- 撤回：任一方可撤回，责任全部回到旧岗；主管可换接班人（原确认全部作废重认）、
  或在新岗缺席时实名应急接管（未接清单原样保留，不伪造新岗同意）。
"""

from __future__ import annotations

import json
import sqlite3

from fastapi import HTTPException

from .db import HARD_POINT_SEC, PROGRAM_ID, clock_now, log_event
from .recovery import fmt, fmt_mmss
from .serialize import current_airing, load_segments, planned_segments, readiness

TERMINAL_STATUSES = ("completed", "revoked", "emergency")
ITEM_STATUSES = ("pending", "accepted", "rejected", "pending_answer")

HANDOVER_SCHEMA = """
CREATE TABLE IF NOT EXISTS handovers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  program_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('staged','completed','revoked','emergency')),
  protocol TEXT NOT NULL DEFAULT 'staged',
  outgoing_id TEXT NOT NULL,
  incoming_id TEXT NOT NULL,
  supervisor_id TEXT NOT NULL,
  planned_at_sec REAL,
  initiated_at_sec REAL NOT NULL,
  completed_at_sec REAL,
  revoked_at_sec REAL,
  revoked_by TEXT,
  revoke_reason TEXT,
  emergency_at_sec REAL,
  emergency_reason TEXT,
  note TEXT,
  new_since_issue INTEGER NOT NULL DEFAULT 0,
  unresolved_json TEXT NOT NULL DEFAULT '[]',
  detail_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS handover_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  handover_id INTEGER NOT NULL REFERENCES handovers(id),
  code TEXT NOT NULL,
  kind TEXT NOT NULL,
  segment_id TEXT,
  title TEXT NOT NULL,
  summary TEXT NOT NULL,
  owner_hint TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','accepted','rejected','pending_answer')),
  is_new INTEGER NOT NULL DEFAULT 0,
  reject_reason TEXT,
  question_text TEXT,
  detail_json TEXT NOT NULL DEFAULT '{}',
  created_at_sec REAL NOT NULL,
  updated_at_sec REAL NOT NULL,
  UNIQUE (handover_id, code)
);

CREATE TABLE IF NOT EXISTS handover_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  handover_id INTEGER NOT NULL REFERENCES handovers(id),
  item_id INTEGER,
  author_id TEXT,
  author_name TEXT NOT NULL,
  author_side TEXT NOT NULL CHECK (author_side IN ('outgoing','incoming','supervisor','system')),
  kind TEXT NOT NULL CHECK (kind IN ('question','answer','note','notice')),
  text TEXT NOT NULL,
  at_sec REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS handover_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  handover_id INTEGER NOT NULL REFERENCES handovers(id),
  at_sec REAL NOT NULL,
  actor_id TEXT,
  actor_name TEXT NOT NULL,
  type TEXT NOT NULL,
  message TEXT NOT NULL,
  detail_json TEXT
);

CREATE TABLE IF NOT EXISTS segment_extensions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  segment_id TEXT NOT NULL,
  fact_id INTEGER,
  requested_by TEXT NOT NULL,
  requested_at_sec REAL NOT NULL,
  planned_end_sec REAL NOT NULL,
  extend_to_sec REAL NOT NULL,
  delta_sec INTEGER NOT NULL,
  reason TEXT NOT NULL,
  handover_id INTEGER
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(HANDOVER_SCHEMA)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(segments)").fetchall()}
    if "director_id" not in cols:
        conn.execute("ALTER TABLE segments ADD COLUMN director_id TEXT")


# --------------------------------------------------------------------------- users
def user_brief(conn: sqlite3.Connection, uid: str | None) -> dict | None:
    if not uid:
        return None
    row = conn.execute("SELECT id,name,role,title FROM users WHERE id=?", (uid,)).fetchone()
    return dict(row) if row else None


def _director_or_404(conn: sqlite3.Connection, uid: str) -> dict:
    row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not row or row["role"] != "director":
        raise HTTPException(409, f"{uid} 不是导播岗位，交接只能在导播班次之间安排")
    return dict(row)


# --------------------------------------------------------------------------- responsibility
def active_handover(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        "SELECT * FROM handovers WHERE program_id=? AND status='staged' ORDER BY id DESC LIMIT 1",
        (PROGRAM_ID,),
    ).fetchone()
    return dict(row) if row else None


def handover_get(conn: sqlite3.Connection, hid: int) -> dict:
    row = conn.execute("SELECT * FROM handovers WHERE id=?", (hid,)).fetchone()
    if not row:
        raise HTTPException(404, "交接单不存在")
    return dict(row)


def scope_of(conn: sqlite3.Connection) -> dict:
    """两个责任域的当前负责人。

    staged：现场=旧岗、后文=新岗（分段交接过渡期）；
    completed：两域统一=新岗（交班后旧岗的操作按真实责任被阻止）；
    revoked：两域统一=旧岗（撤回恢复原责任）；
    emergency：两域统一=主管（导播均不可操作，由实名接管的制片人播控）；
    从未发起过交接：None 表示沿用基线（当班导播均可操作）。
    """
    h = active_handover(conn)
    if h:
        return {"mode": "staged", "current_air": h["outgoing_id"],
                "future": h["incoming_id"], "handover": h}
    last = latest_handover(conn)
    if last:
        if last["status"] == "completed":
            owner = last["incoming_id"]
        elif last["status"] == "revoked":
            owner = last["outgoing_id"]
        else:  # emergency
            owner = last["supervisor_id"]
        return {"mode": last["status"], "current_air": owner,
                "future": owner, "handover": last}
    return {"mode": "normal", "current_air": None, "future": None, "handover": None}


def _owner_name(conn: sqlite3.Connection, uid: str | None) -> str:
    if not uid:
        return "当班导播"
    u = user_brief(conn, uid)
    return u["name"] if u else uid


def require_scope(conn: sqlite3.Connection, user: dict, scope: str, action: str) -> dict:
    """导播写操作的服务端责任护栏。交接只转移导播责任，制片/记者/主持的本职操作不在此限。"""
    if user.get("role") != "director":
        return scope_of(conn)
    sc = scope_of(conn)
    owner = sc[scope]
    if owner is None:
        return sc
    if user["id"] == owner:
        return sc
    name = _owner_name(conn, owner)
    raise HTTPException(
        403,
        f"「{action}」属于{('现场控制' if scope == 'current_air' else '后文办理')}责任域，"
        f"当前由导播 {name} 负责；服务端按真实交接责任阻止本操作，刷新页面查看责任人。",
    )


def latest_handover(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        "SELECT * FROM handovers WHERE program_id=? ORDER BY id DESC LIMIT 1", (PROGRAM_ID,)
    ).fetchone()
    return dict(row) if row else None


def require_air_control(conn: sqlite3.Connection, user: dict, action: str) -> None:
    """现场播控：导播按 current_air 责任域放行；制片人仅在实名应急接管后可操作。"""
    if user.get("role") == "producer":
        last = latest_handover(conn)
        if not last or last["status"] != "emergency":
            raise HTTPException(
                403, f"制片人仅在实名应急接管后才能执行「{action}」等现场播控操作")
        return
    require_scope(conn, user, "current_air", action)


def responsibility_view(conn: sqlite3.Connection) -> dict:
    sc = scope_of(conn)
    seg_map: dict[str, dict] = {}
    for s in load_segments(conn):
        if s["status"] == "airing":
            owner, scope_label = sc["current_air"], "现场控制"
        elif s["status"] == "planned":
            owner, scope_label = sc["future"], "后文办理"
        else:
            owner, scope_label = None, "已播/已撤"
        seg_map[s["id"]] = {
            "director_id": owner,
            "director_name": _owner_name(conn, owner) if owner else None,
            "scope": scope_label,
        }
    return {
        "mode": sc["mode"],
        "current_air": user_brief(conn, sc["current_air"]),
        "future": user_brief(conn, sc["future"]),
        "segments": seg_map,
    }


def apply_responsibility(conn: sqlite3.Connection, h: dict) -> None:
    """把责任域落到 segments.director_id，供页面与回看展示。"""
    if h["status"] == "staged":
        air_owner, future_owner = h["outgoing_id"], h["incoming_id"]
    elif h["status"] == "emergency":
        air_owner = future_owner = h["supervisor_id"]
    elif h["status"] == "revoked":
        air_owner = future_owner = h["outgoing_id"]
    else:  # completed
        air_owner = future_owner = h["incoming_id"]
    conn.execute(
        "UPDATE segments SET director_id=? WHERE program_id=? AND status='airing'",
        (air_owner, PROGRAM_ID),
    )
    conn.execute(
        "UPDATE segments SET director_id=? WHERE program_id=? AND status='planned'",
        (future_owner, PROGRAM_ID),
    )


# --------------------------------------------------------------------------- checklist
def _problem_item(code: str, kind: str, seg: dict, reason: dict, owner_hint: str) -> dict:
    return {
        "code": code, "kind": kind, "segment_id": seg["id"],
        "title": f"{seg['id']}「{seg['title']}」{reason['message']}",
        "summary": reason.get("detail") or reason["message"],
        "owner_hint": owner_hint,
        "detail": {"reason_code": reason["code"], "segment_title": seg["title"],
                   "kind": seg["kind"], "duration_sec": seg["duration_sec"],
                   # 稳定指纹：只反映该就绪缺项的实质状态，不含实时漂移值
                   "_fp": "|".join(str(x) for x in (
                       reason["code"], seg["script_status"], seg["audio_ready"],
                       seg["outline_status"], seg["duration_sec"], seg["script_version"]))},
    }


def build_checklist_items(conn: sqlite3.Connection, now: float) -> list[dict]:
    """从真实在办状态产生交接清单条目。"""
    items: list[dict] = []
    air = current_airing(conn)
    if air:
        fact = conn.execute(
            "SELECT * FROM facts WHERE segment_id=? AND actual_end_sec IS NULL ORDER BY id DESC",
            (air["id"],),
        ).fetchone()
        elapsed = (now - fact["actual_start_sec"]) if fact else 0
        projected = (fact["actual_start_sec"] + air["duration_sec"]) if fact else None
        ext = conn.execute(
            "SELECT * FROM segment_extensions WHERE segment_id=? ORDER BY id DESC LIMIT 1",
            (air["id"],),
        ).fetchone()
        projected_end = ext["extend_to_sec"] if ext else projected
        items.append({
            "code": f"current:{air['id']}", "kind": "current", "segment_id": air["id"],
            "title": f"当前段已播位置：{air['id']}「{air['title']}」",
            "summary": (
                f"实际开始 {fmt(fact['actual_start_sec'] if fact else None)}，已播 {fmt_mmss(elapsed)} / "
                f"计划 {fmt_mmss(air['duration_sec'])}，"
                + (f"主持确认延长至 {fmt(projected_end)} 结束" if ext
                   else f"预计 {fmt(projected)} 结束")
            ),
            "owner_hint": "旧岗导播（现场控制，安全结束前不交）",
            "detail": {
                "segment_id": air["id"], "actual_start_sec": fact["actual_start_sec"] if fact else None,
                "elapsed_sec": elapsed, "duration_sec": air["duration_sec"],
                "projected_end_sec": projected_end,
                "extension": dict(ext) if ext else None,
                # 指纹只在延长登记/计划时长变化时改变，已播秒数漂移不触发失效
                "_fp": f"{fact['actual_start_sec'] if fact else None}|{air['duration_sec']}|"
                       f"{ext['id'] if ext else 0}",
            },
        })
    for seg in planned_segments(conn):
        rd = readiness(seg)
        if rd["ready"]:
            continue
        for reason in rd["reasons"]:
            if reason["code"] == "script":
                items.append(_problem_item(
                    f"script:{seg['id']}", "material", seg, reason,
                    f"记者 {_owner_name(conn, seg['owner_id'])} 欠料，退稿/补稿找该记者"))
            elif reason["code"] == "audio":
                items.append(_problem_item(
                    f"audio:{seg['id']}", "material", seg, reason,
                    f"记者 {_owner_name(conn, seg['owner_id'])} 办理音源"))
            elif reason["code"] == "outline":
                items.append(_problem_item(
                    f"outline:{seg['id']}", "outline", seg, reason,
                    f"主持人 {_owner_name(conn, seg['host_id'])} 确认提纲"))
    # 下一硬点
    prog = conn.execute("SELECT * FROM programs WHERE id=?", (PROGRAM_ID,)).fetchone()
    remaining = max(0, HARD_POINT_SEC - now)
    planned = planned_segments(conn)
    total = sum(int(s["duration_sec"]) for s in planned)
    gap = total - remaining
    risk = "硬点风险：剩余计划超过剩余时间" if gap > 0 else (
        "硬点前留空档，不能以静音填充" if gap < 0 else "当前计划与硬点对齐")
    items.append({
        "code": "hardpoint", "kind": "hardpoint", "segment_id": None,
        "title": f"下一硬点：{prog['hardpoint_label']}（{fmt(HARD_POINT_SEC)}）",
        "summary": f"距硬点剩余 {fmt_mmss(remaining)}，剩余计划合计 {fmt_mmss(total)}，{risk}",
        "owner_hint": "新旧岗共同盯防，后文安排由新岗办理",
        "detail": {"hardpoint_sec": HARD_POINT_SEC, "remaining_sec": remaining,
                   "planned_total_sec": total, "gap_sec": gap,
                   # 指纹只反映硬点风险方向与计划合计，剩余秒数实时漂移不触发失效
                   "_fp": f"risk={1 if gap > 0 else (-1 if gap < 0 else 0)}|total={total}"},
    })
    # 仍需人工判断的问题：开放待办 + 临时处置申请。
    # 自动待办若对应的是已经在上面列出的就绪缺项，则不重复入清单。
    problem_segments = {it.get("segment_id") for it in items if it.get("segment_id")}
    for t in conn.execute("SELECT t.*, s.title AS segment_title FROM todos t"
                          " LEFT JOIN segments s ON s.id=t.segment_id"
                          " WHERE t.status='open' ORDER BY t.id").fetchall():
        if t["auto"] and t["segment_id"] in problem_segments:
            continue
        items.append({
            "code": f"todo:{t['id']}", "kind": "question", "segment_id": t["segment_id"],
            "title": f"待人工判断：{t['text']}",
            "summary": f"关联 {t['segment_id'] or '本期节目'}{(' ' + t['segment_title']) if t['segment_title'] else ''}",
            "owner_hint": "需新岗接手后人工判断后关闭",
            "detail": {"todo_id": t["id"], "auto": bool(t["auto"]),
                       "_fp": f"{t['id']}|{t['status']}|{t['text']}"},
        })
    if prog["override_requested"]:
        items.append({
            "code": "override-pending", "kind": "question", "segment_id": None,
            "title": "临时处置申请待制片人受理",
            "summary": f"申请人 {prog['override_by']}：{prog['override_reason']}",
            "owner_hint": "新岗跟进受理结果",
            "detail": {"reason": prog["override_reason"], "by": prog["override_by"],
                       "_fp": f"{prog['override_by']}|{prog['override_reason']}"},
        })
    return items


def _insert_item(conn: sqlite3.Connection, hid: int, now: float, it: dict,
                 is_new: bool = False) -> int:
    cur = conn.execute(
        "INSERT INTO handover_items (handover_id,code,kind,segment_id,title,summary,owner_hint,"
        "status,is_new,detail_json,created_at_sec,updated_at_sec)"
        " VALUES (?,?,?,?,?,?,?, 'pending', ?,?,?,?)",
        (hid, it["code"], it["kind"], it.get("segment_id"), it["title"], it["summary"],
         it.get("owner_hint"), 1 if is_new else 0,
         json.dumps(it.get("detail", {}), ensure_ascii=False), now, now),
    )
    return int(cur.lastrowid)


def add_handover_item(conn: sqlite3.Connection, h: dict, now: float, it: dict) -> int:
    """交接发起后出现的新事项：新增为待确认项，绝不覆盖此前确认。"""
    exists = conn.execute(
        "SELECT id FROM handover_items WHERE handover_id=? AND code=?",
        (h["id"], it["code"]),
    ).fetchone()
    if exists:
        return int(exists["id"])
    iid = _insert_item(conn, h["id"], now, it, is_new=True)
    conn.execute("UPDATE handovers SET new_since_issue=1 WHERE id=?", (h["id"],))
    _hev(conn, h["id"], now, None, "系统", "handover_new_item",
         f"交接发起后新增事项（待新岗确认，不覆盖此前确认）：{it['title']}",
         json.dumps({"item_id": iid, "code": it["code"]}, ensure_ascii=False))
    _msg(conn, h["id"], now, None, "系统", "system", "notice", iid,
         f"新增交接事项：{it['title']}——新岗需单独确认，此前的逐项确认不自动覆盖本项。")
    return iid


def sync_handover(conn: sqlite3.Connection, now: float) -> list[dict]:
    """状态变化后同步：追加新问题项、刷新摘要，不自动关闭问题。

    例外（保守处理）：除“当前段位置”这类本就实时漂移的项外，已被新岗 accepted 的项若
    底层事实发生实质变化（硬点风险、欠料、提纲、衔接问题等），回退为待确认并通知，确保
    此前确认不会自动覆盖变化后的新情况。
    """
    h = active_handover(conn)
    if not h:
        return []
    have = {r["code"]: r for r in conn.execute(
        "SELECT * FROM handover_items WHERE handover_id=?", (h["id"],)).fetchall()}
    added: list[dict] = []
    reconfirm_kinds = ("material", "outline", "hardpoint", "question", "link")
    for it in build_checklist_items(conn, now):
        if it["code"] not in have:
            it_id = _insert_item(conn, h["id"], now, it, is_new=True)
            conn.execute("UPDATE handovers SET new_since_issue=1 WHERE id=?", (h["id"],))
            _hev(conn, h["id"], now, None, "系统", "handover_new_item",
                 f"交接发起后在办状态变化，新增事项：{it['title']}",
                 json.dumps({"item_id": it_id, "code": it["code"]}, ensure_ascii=False))
            _msg(conn, h["id"], now, None, "系统", "system", "notice", it_id,
                 f"新增交接事项：{it['title']}——新岗需单独确认。")
            added.append(it)
            continue
        row = have[it["code"]]
        new_detail = json.dumps(it.get("detail", {}), ensure_ascii=False)
        try:
            old_fp = json.loads(row["detail_json"] or "{}").get("_fp")
        except ValueError:
            old_fp = None
        changed = old_fp != it.get("detail", {}).get("_fp")
        if changed and row["status"] == "accepted" and it["kind"] in reconfirm_kinds:
            conn.execute(
                "UPDATE handover_items SET summary=?, detail_json=?, status='pending',"
                " is_new=1, updated_at_sec=? WHERE id=?",
                (it["summary"], new_detail, now, row["id"]),
            )
            conn.execute("UPDATE handovers SET new_since_issue=1 WHERE id=?", (h["id"],))
            _hev(conn, h["id"], now, None, "系统", "handover_item_reconfirm",
                 f"「{it['title']}」底层状态已变化，原“已接下”回退为待确认，请新岗重新核对",
                 json.dumps({"item_id": row["id"], "code": it["code"]}, ensure_ascii=False))
            _msg(conn, h["id"], now, None, "系统", "system", "notice", row["id"],
                 "该项在办状态已变化，你此前的确认不再自动生效，请重新核对后确认。")
        else:
            conn.execute(
                "UPDATE handover_items SET summary=?, detail_json=?, updated_at_sec=? WHERE id=?",
                (it["summary"], new_detail, now, row["id"]),
            )
    return added


# --------------------------------------------------------------------------- events/messages
def _hev(conn, hid, now, actor, actor_name, type_, message, detail=None):
    conn.execute(
        "INSERT INTO handover_events (handover_id,at_sec,actor_id,actor_name,type,message,detail_json)"
        " VALUES (?,?,?,?,?,?,?)",
        (hid, now, actor, actor_name, type_, message, detail),
    )


def _msg(conn, hid, now, author_id, author_name, side, kind, item_id, text):
    conn.execute(
        "INSERT INTO handover_messages (handover_id,item_id,author_id,author_name,author_side,"
        "kind,text,at_sec) VALUES (?,?,?,?,?,?,?,?)",
        (hid, item_id, author_id, author_name, side, kind, text, now),
    )


def _side_of(h: dict, user: dict) -> str:
    if user["id"] == h["outgoing_id"]:
        return "outgoing"
    if user["id"] == h["incoming_id"]:
        return "incoming"
    if user["id"] == h["supervisor_id"]:
        return "supervisor"
    raise HTTPException(403, "你不是本次交接的参与方，只能查看")


# --------------------------------------------------------------------------- lifecycle
def initiate(conn: sqlite3.Connection, now: float, user: dict, body) -> dict:
    if active_handover(conn):
        raise HTTPException(409, "已有进行中的交接，请先完成或撤回后再安排新班次")
    outgoing = _director_or_404(conn, body.outgoing_id)
    incoming = _director_or_404(conn, body.incoming_id)
    if outgoing["id"] == incoming["id"]:
        raise HTTPException(409, "旧岗与新岗不能是同一人")
    cur = conn.execute(
        "INSERT INTO handovers (program_id,status,protocol,outgoing_id,incoming_id,supervisor_id,"
        "planned_at_sec,initiated_at_sec,note) VALUES (?, 'staged','staged',?,?,?,?,?,?)",
        (PROGRAM_ID, outgoing["id"], incoming["id"], user["id"],
         body.planned_at_sec, now, body.note),
    )
    hid = int(cur.lastrowid)
    h = handover_get(conn, hid)
    for it in build_checklist_items(conn, now):
        _insert_item(conn, hid, now, it, is_new=False)
    apply_responsibility(conn, h)
    _hev(conn, hid, now, user["id"], user["name"], "handover_initiated",
         f"主管安排轮班交接：旧岗 {outgoing['name']} → 新岗 {incoming['name']}，"
         f"计划交接时刻 {fmt(body.planned_at_sec) if body.planned_at_sec else '未指定'}；"
         "分段协议：后文办理权即刻交新岗，在播段安全结束后完成现场接管。",
         json.dumps({"outgoing": outgoing["id"], "incoming": incoming["id"]}, ensure_ascii=False))
    _msg(conn, hid, now, user["id"], user["name"], "supervisor", "notice", None,
         f"交接已发起：旧岗 {outgoing['name']}、新岗 {incoming['name']}。清单从当前真实在办状态生成，"
         "请新岗逐项确认；拒收或追问都会保持未接状态。")
    log_event(conn, now, user, "handover_initiated",
              f"发起导播轮班交接：{outgoing['name']} → {incoming['name']}（分段协议）")
    return h


def _get_item(conn, h: dict, item_id: int) -> dict:
    row = conn.execute("SELECT * FROM handover_items WHERE id=? AND handover_id=?",
                       (item_id, h["id"])).fetchone()
    if not row:
        raise HTTPException(404, "交接清单项不存在")
    return dict(row)


def accept_item(conn, now, user, hid, item_id):
    h = handover_get(conn, hid)
    if h["status"] != "staged":
        raise HTTPException(409, "交接已结束，清单项不可再确认")
    _side_of(h, user)
    if user["id"] != h["incoming_id"]:
        raise HTTPException(403, "只有新岗能逐项确认接下事项，旧岗确认不算接班")
    it = _get_item(conn, h, item_id)
    conn.execute(
        "UPDATE handover_items SET status='accepted', reject_reason=NULL, question_text=NULL,"
        " updated_at_sec=? WHERE id=?", (now, item_id))
    _hev(conn, hid, now, user["id"], user["name"], "handover_item_accepted",
         f"新岗确认接下：{it['title']}")
    _msg(conn, hid, now, user["id"], user["name"], "incoming", "note", item_id,
         f"已确认接下：{it['title']}")


def reject_item(conn, now, user, hid, item_id, reason):
    h = handover_get(conn, hid)
    if h["status"] != "staged":
        raise HTTPException(409, "交接已结束，不能再拒收")
    if user["id"] != h["incoming_id"]:
        raise HTTPException(403, "只有新岗能拒收清单事项")
    it = _get_item(conn, h, item_id)
    conn.execute(
        "UPDATE handover_items SET status='rejected', reject_reason=?, updated_at_sec=? WHERE id=?",
        (reason, now, item_id))
    _hev(conn, hid, now, user["id"], user["name"], "handover_item_rejected",
         f"新岗拒收：{it['title']}；理由：{reason}",
         json.dumps({"reason": reason}, ensure_ascii=False))
    _msg(conn, hid, now, user["id"], user["name"], "incoming", "note", item_id,
         f"拒收本项：{reason}。补齐说明前该交接保持未接。")


def reset_item(conn, now, user, hid, item_id):
    h = handover_get(conn, hid)
    if h["status"] != "staged":
        raise HTTPException(409, "交接已结束")
    if user["id"] != h["incoming_id"]:
        raise HTTPException(403, "只有新岗能改变自己的确认状态")
    it = _get_item(conn, h, item_id)
    if it["status"] == "pending":
        return
    conn.execute(
        "UPDATE handover_items SET status='pending', reject_reason=NULL, question_text=NULL,"
        " updated_at_sec=? WHERE id=?", (now, item_id))
    _hev(conn, hid, now, user["id"], user["name"], "handover_item_reset",
         f"新岗撤回对该项的结论，重新待确认：{it['title']}")


def ask_question(conn, now, user, hid, item_id, text):
    h = handover_get(conn, hid)
    if h["status"] != "staged":
        raise HTTPException(409, "交接已结束，不能再追问")
    if user["id"] != h["incoming_id"]:
        raise HTTPException(403, "只有新岗能发起追问")
    it = _get_item(conn, h, item_id)
    conn.execute(
        "UPDATE handover_items SET status='pending_answer', question_text=?, updated_at_sec=? WHERE id=?",
        (text, now, item_id))
    _msg(conn, hid, now, user["id"], user["name"], "incoming", "question", item_id, text)
    _hev(conn, hid, now, user["id"], user["name"], "handover_question",
         f"新岗就「{it['title']}」追问：{text}")


def answer_question(conn, now, user, hid, item_id, text):
    h = handover_get(conn, hid)
    if h["status"] != "staged":
        raise HTTPException(409, "交接已结束")
    if user["id"] != h["outgoing_id"]:
        raise HTTPException(403, "只有旧岗能回答新岗的追问")
    it = _get_item(conn, h, item_id)
    _msg(conn, hid, now, user["id"], user["name"], "outgoing", "answer", item_id, text)
    if it["status"] == "pending_answer":
        conn.execute(
            "UPDATE handover_items SET status='pending', updated_at_sec=? WHERE id=?", (now, item_id))
    _hev(conn, hid, now, user["id"], user["name"], "handover_answer",
         f"旧岗就「{it['title']}」答复：{text}")


def add_note(conn, now, user, hid, item_id, text):
    h = handover_get(conn, hid)
    if h["status"] != "staged":
        raise HTTPException(409, "交接已结束")
    side = _side_of(h, user)
    _msg(conn, hid, now, user["id"], user["name"], side, "note", item_id, text)


def completion_blockers(conn, h: dict) -> dict:
    rows = conn.execute("SELECT * FROM handover_items WHERE handover_id=?", (h["id"],)).fetchall()
    return {
        "rejected": [dict(r) for r in rows if r["status"] == "rejected"],
        "pending_answer": [dict(r) for r in rows if r["status"] == "pending_answer"],
        "pending": [dict(r) for r in rows if r["status"] == "pending"],
        "accepted": [dict(r) for r in rows if r["status"] == "accepted"],
    }


def complete(conn, now, user):
    h = active_handover(conn)
    if not h:
        raise HTTPException(409, "当前没有进行中的交接")
    if user["id"] != h["incoming_id"]:
        raise HTTPException(403, "只能由新岗本人完成接班；打开页面、到点或旧岗发送都不构成接班")
    if current_airing(conn):
        raise HTTPException(409, "当前段仍在播出，需等其安全结束后才能完成现场最后接管")
    blockers = completion_blockers(conn, h)
    if blockers["rejected"] or blockers["pending_answer"] or blockers["pending"]:
        names = [f"拒收 {len(blockers['rejected'])} 项",
                 f"待答 {len(blockers['pending_answer'])} 项",
                 f"未确认 {len(blockers['pending'])} 项"]
        raise HTTPException(409, "仍有缺项，交接保持未接：" + "、".join(names))
    conn.execute(
        "UPDATE handovers SET status='completed', completed_at_sec=? WHERE id=?", (now, h["id"]))
    h2 = handover_get(conn, h["id"])
    apply_responsibility(conn, h2)
    _hev(conn, h["id"], now, user["id"], user["name"], "handover_completed",
         "新岗逐项确认完毕且当前段已安全结束，现场控制与后文办理全部移交新岗")
    _msg(conn, h["id"], now, user["id"], user["name"], "incoming", "notice", None,
         "接班完成：现场及后文责任自此刻起统一由新岗承担。")
    log_event(conn, now, user, "handover_completed",
              f"导播轮班交接完成：{h2['outgoing_id']} → {h2['incoming_id']}")
    return h2


def revoke(conn, now, user, reason):
    h = active_handover(conn)
    if not h:
        raise HTTPException(409, "当前没有进行中的交接")
    _side_of(h, user)
    conn.execute(
        "UPDATE handovers SET status='revoked', revoked_at_sec=?, revoked_by=?, revoke_reason=? WHERE id=?",
        (now, user["id"], reason, h["id"]))
    h2 = handover_get(conn, h["id"])
    apply_responsibility(conn, h2)
    _hev(conn, h["id"], now, user["id"], user["name"], "handover_revoked",
         f"{user['name']} 撤回交接，现场与后文责任全部回到旧岗：{reason}",
         json.dumps({"reason": reason}, ensure_ascii=False))
    _msg(conn, h["id"], now, user["id"], user["name"], _side_of(h2, user), "notice", None,
         f"交接已撤回：{reason}。责任恢复为旧岗独自承担，未出现无人负责的在播段。")
    log_event(conn, now, user, "handover_revoked", f"导播交接撤回：{reason}")
    return h2


def reassign(conn, now, user, new_incoming_id, reason):
    h = active_handover(conn)
    if not h:
        raise HTTPException(409, "当前没有进行中的交接，无法更换接班人")
    new_user = _director_or_404(conn, new_incoming_id)
    if new_user["id"] == h["outgoing_id"]:
        raise HTTPException(409, "替补新岗不能与旧岗为同一人")
    old_incoming = user_brief(conn, h["incoming_id"])
    conn.execute("UPDATE handovers SET incoming_id=? WHERE id=?", (new_user["id"], h["id"]))
    # 原新岗的所有确认一律作废，由替补重新逐项确认（不能伪造原新岗同意）
    conn.execute(
        "UPDATE handover_items SET status='pending', reject_reason=NULL, question_text=NULL,"
        " updated_at_sec=? WHERE handover_id=?", (now, h["id"]))
    h2 = handover_get(conn, h["id"])
    apply_responsibility(conn, h2)
    _hev(conn, h["id"], now, user["id"], user["name"], "handover_reassigned",
         f"主管更换接班人：{old_incoming['name']} → {new_user['name']}；理由：{reason}。"
         "原新岗的逐项确认全部作废，替补须重新确认。",
         json.dumps({"old": old_incoming["id"], "new": new_user["id"], "reason": reason},
                    ensure_ascii=False))
    _msg(conn, h["id"], now, user["id"], user["name"], "supervisor", "notice", None,
         f"主管指定替补新岗 {new_user['name']}：原 {old_incoming['name']} 的确认全部作废，"
         "请逐项重新确认；历史问答保留可查。")
    log_event(conn, now, user, "handover_reassigned",
              f"交接接班人变更：{old_incoming['name']} → {new_user['name']}（{reason}）")
    return h2


def emergency_takeover(conn, now, user, reason):
    h = active_handover(conn)
    if not h:
        raise HTTPException(409, "当前没有进行中的交接，无需应急接管")
    blockers = completion_blockers(conn, h)
    unresolved = [
        {"id": r["id"], "code": r["code"], "title": r["title"], "status": r["status"],
         "reject_reason": r["reject_reason"], "question_text": r["question_text"]}
        for r in blockers["rejected"] + blockers["pending_answer"] + blockers["pending"]
    ]
    incoming = user_brief(conn, h["incoming_id"])
    conn.execute(
        "UPDATE handovers SET status='emergency', emergency_at_sec=?, emergency_reason=?,"
        " unresolved_json=? WHERE id=?",
        (now, reason, json.dumps(unresolved, ensure_ascii=False), h["id"]))
    h2 = handover_get(conn, h["id"])
    apply_responsibility(conn, h2)
    _hev(conn, h["id"], now, user["id"], user["name"], "handover_emergency",
         f"主管实名应急接管：{reason}；新岗 {incoming['name']} 未完成接班，"
         f"未接清单 {len(unresolved)} 项原样保留，不代其确认。",
         json.dumps({"reason": reason, "unresolved": unresolved}, ensure_ascii=False))
    _msg(conn, h["id"], now, user["id"], user["name"], "supervisor", "notice", None,
         f"主管应急接管：{reason}。未接 {len(unresolved)} 项保留在案，未伪造新岗同意。")
    log_event(conn, now, user, "handover_emergency",
              f"主管应急接管播控，未接清单 {len(unresolved)} 项：{reason}")
    return h2, unresolved


# --------------------------------------------------------------------------- reads
def _item_rows(conn, hid):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM handover_items WHERE handover_id=? ORDER BY id", (hid,)).fetchall()]


def _msg_rows(conn, hid):
    out = []
    for r in conn.execute(
        "SELECT * FROM handover_messages WHERE handover_id=? ORDER BY id", (hid,)).fetchall():
        out.append(dict(r))
    return out


def _event_rows(conn, hid):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM handover_events WHERE handover_id=? ORDER BY id", (hid,)).fetchall()]


def _decorate(conn, h: dict) -> dict:
    h = dict(h)
    h["outgoing"] = user_brief(conn, h["outgoing_id"])
    h["incoming"] = user_brief(conn, h["incoming_id"])
    h["supervisor"] = user_brief(conn, h["supervisor_id"])
    items = _item_rows(conn, h["id"])
    for it in items:
        try:
            it["detail"] = json.loads(it.pop("detail_json") or "{}")
        except ValueError:
            it["detail"] = {}
    h["items"] = items
    h["messages"] = _msg_rows(conn, h["id"])
    h["timeline"] = _event_rows(conn, h["id"])
    h["unresolved"] = json.loads(h.pop("unresolved_json") or "[]")
    h["detail"] = json.loads(h.pop("detail_json") or "{}")
    counts = {"pending": 0, "accepted": 0, "rejected": 0, "pending_answer": 0, "new": 0}
    for it in items:
        counts[it["status"]] = counts.get(it["status"], 0) + 1
        if it["is_new"]:
            counts["new"] += 1
    h["counts"] = counts
    return h


def handover_detail(conn, hid: int) -> dict:
    return _decorate(conn, handover_get(conn, hid))


def list_handovers(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM handovers WHERE program_id=? ORDER BY id", (PROGRAM_ID,)).fetchall()
    return [_decorate(conn, dict(r)) for r in rows]


def list_extensions(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM segment_extensions ORDER BY id").fetchall()]


def request_extension(conn, now, user, seg, reason, extend_to_sec):
    fact = conn.execute(
        "SELECT * FROM facts WHERE segment_id=? AND actual_end_sec IS NULL ORDER BY id DESC",
        (seg["id"],)).fetchone()
    if not fact:
        raise HTTPException(409, "该段不在播出，不能申请延长")
    planned_end = float(fact["plan_end_sec"])
    if extend_to_sec <= now:
        raise HTTPException(409, "延长后的结束时刻必须晚于当前时钟")
    delta = int(round(extend_to_sec - float(fact["actual_start_sec"]) - int(seg["duration_sec"])))
    h = active_handover(conn)
    cur = conn.execute(
        "INSERT INTO segment_extensions (segment_id,fact_id,requested_by,requested_at_sec,"
        "planned_end_sec,extend_to_sec,delta_sec,reason,handover_id) VALUES (?,?,?,?,?,?,?,?,?)",
        (seg["id"], fact["id"], user["id"], now, planned_end, extend_to_sec, delta, reason,
         h["id"] if h else None),
    )
    ext_id = int(cur.lastrowid)
    log_event(conn, now, user, "segment_extension",
              f"主持人确认「{seg['title']}」延长 {fmt_mmss(delta)}，预计 {fmt(extend_to_sec)} 结束：{reason}",
              seg["id"])
    if h:
        # 拖时改变新岗对后续硬点的安排：形成待确认的衔接问题，不覆盖任何已有确认/输入
        remaining = max(0, HARD_POINT_SEC - extend_to_sec)
        add_handover_item(conn, h, now, {
            "code": f"extension:{seg['id']}:{ext_id}", "kind": "link", "segment_id": seg["id"],
            "title": f"衔接问题：{seg['id']}「{seg['title']}」主持确认延长至 {fmt(extend_to_sec)}",
            "summary": f"拖时 {fmt_mmss(delta)}，延长后距硬点仅剩 {fmt_mmss(remaining)}，"
                       "后文硬点安排需新岗重新核对确认",
            "owner_hint": "后文办理权在新岗，由新岗核对并确认衔接安排",
            "detail": {"extension_id": ext_id, "extend_to_sec": extend_to_sec,
                       "delta_sec": delta, "hardpoint_remaining_sec": remaining},
        })
    return ext_id
