"""两种交接协议的离线对照模拟（题目要求的指标比较，不是第二套切换引擎）。

实现者只交付一套真实切换引擎（分段交接 staged，见 app/handover.py 与各 /api/handovers 端点）。
本脚本不重写引擎：
- 分段交接（真实实现）：2' 发起后未开始内容办理权即交新岗，在播段 12' 安全结束后完成接管，
  全部动作走真实接口、真实责任拦截。
- 整体等待（策略建模）：复用同一套业务接口与同一份真实清单生成器 build_checklist_items，
  但按整体等待策略把责任移交推迟到 12'——12' 前新岗的办理请求按策略记为“拒绝并转述旧岗代办”，
  由旧岗通过真实接口执行；12' 当前段结束后才建立真实交接单并一次完成。
  这样不需要第二套切换引擎，只改变责任移交的时点假设。

同一时间线（样例）：0' 访谈开播 → 2' 发起交接 → 4' 下一条稿件事实错误须退回 →
6' 主持确认当前访谈延到 12' → 12' 结束并完成接班。
对照指标：交接等待、跨岗转述次数、后续问题能由谁立即办理、各时点实际仍未确认项。

    .venv/bin/python sim_compare.py
"""

from __future__ import annotations

import os
import tempfile

from fastapi.testclient import TestClient

T0 = 12 * 3600 + 4 * 60
H = lambda t: {"X-Token": t}


def _fresh_client():
    os.environ["NEWSROOM_DB"] = os.path.join(tempfile.mkdtemp(prefix="ho-sim-"), "sim.db")
    from app.main import create_app
    cm = TestClient(create_app())
    return cm.__enter__(), cm


def prepare(c):
    c.post("/api/segments/S10/script", headers=H("rep2-token"),
           json={"content": "高温橙色预警，供电负荷创新高。"})
    c.post("/api/segments/S11/audio", headers=H("rep1-token"), json={"ready": True})
    c.post("/api/segments/S10/audio", headers=H("rep2-token"), json={"ready": True})
    for sid, pts in [
        ("S09", [{"key": "p1", "label": "错峰", "sec": 60},
                 {"key": "p2", "label": "补水", "sec": 60},
                 {"key": "p3", "label": "参与", "sec": 60}]),
        ("S10", [{"key": "p1", "label": "预警", "sec": 90},
                 {"key": "p2", "label": "保供", "sec": 90}]),
    ]:
        assert c.post(f"/api/segments/{sid}/outline/confirm",
                      headers=H("host-token"), json={"text": "t", "points": pts}).status_code == 200


def set_clock(c, sec):
    from app import db as dbmod
    conn = dbmod.connect(os.environ["NEWSROOM_DB"])
    dbmod.set_clock(conn, sec, True)
    conn.close()


def real_checklist_size(c):
    """直接调用真实清单生成器，证明两种协议看到的是同一份真实在办清单。"""
    from app import db as dbmod
    from app.handover import build_checklist_items
    conn = dbmod.connect(os.environ["NEWSROOM_DB"])
    try:
        now, _ = dbmod.clock_now(conn)
        return len(build_checklist_items(conn, now))
    finally:
        conn.close()


def staged_unconfirmed(c):
    st = c.get("/api/state", headers=H("dir2-token")).json()
    ah = st["active_handover"]
    if not ah:
        return 0, 0
    pending = sum(1 for i in ah["items"] if i["status"] in ("pending", "pending_answer", "rejected"))
    return pending, len(ah["items"])


def accept_all(c, hid):
    st = c.get("/api/state", headers=H("dir2-token")).json()
    for it in st["active_handover"]["items"]:
        if it["status"] != "accepted":
            assert c.post(f"/api/handovers/{hid}/items/{it['id']}/accept",
                          headers=H("dir2-token")).status_code == 200


def run_staged():
    """真实分段协议：全部动作走真实接口与真实责任拦截。"""
    c, cm = _fresh_client()
    m = {"relay": 0, "minute4_actor": None, "timeline": []}
    prepare(c)
    c.post("/api/director/start", headers=H("dir1-token"), json={"segment_id": "S09"})
    set_clock(c, T0 + 120)  # 2'
    hid = c.post("/api/handovers", headers=H("prod-token"),
                 json={"outgoing_id": "dir-1", "incoming_id": "dir-2",
                       "planned_at_sec": T0 + 120}).json()["handover"]["id"]
    m["timeline"].append(("2' 发起", *staged_unconfirmed(c)))
    set_clock(c, T0 + 240)  # 4'
    # 新岗对已交出的后文独立退稿，无需旧岗转述
    r = c.post("/api/segments/S10/script/return", headers=H("dir2-token"),
               json={"note": "事实错误须退回补稿"})
    assert r.status_code == 200, r.text
    m["minute4_actor"] = "新岗韩松（后文责任域，立即办理）"
    m["timeline"].append(("4' 退稿后", *staged_unconfirmed(c)))
    set_clock(c, T0 + 360)  # 6'
    c.post("/api/segments/S09/extension", headers=H("host-token"),
           json={"reason": "访谈延到 12:00", "extend_to_sec": T0 + 720})
    m["timeline"].append(("6' 拖时衔接问题", *staged_unconfirmed(c)))
    set_clock(c, T0 + 720)  # 12'
    c.post("/api/director/stop", headers=H("dir1-token"), json={})
    accept_all(c, hid)
    assert c.post(f"/api/handovers/{hid}/complete",
                  headers=H("dir2-token")).status_code == 200
    m["timeline"].append(("12' 完成接班", *staged_unconfirmed(c)))
    m["wait_future_sec"] = 0          # 后文办理权发起即交
    m["wait_air_sec"] = 600           # 现场控制等当前段安全结束（2'→12'）
    cm.__exit__(None, None, None)
    return m


def run_whole_wait():
    """整体等待（策略建模）：12' 前不移交责任，新岗请求按策略拒绝并由旧岗真实代办。"""
    c, cm = _fresh_client()
    m = {"relay": 0, "minute4_actor": None, "timeline": []}
    prepare(c)
    c.post("/api/director/start", headers=H("dir1-token"), json={"segment_id": "S09"})
    set_clock(c, T0 + 120)  # 2'：清单已可从真实状态生成，但责任不移交
    total_2 = real_checklist_size(c)
    m["timeline"].append(("2' 发起", total_2, total_2))  # 全部未确认
    set_clock(c, T0 + 240)  # 4'
    # 整体等待策略：新岗此刻无后文办理权 → 策略拒绝，必须跨岗转述给旧岗
    policy_allows_new_director = False
    if not policy_allows_new_director:
        m["relay"] += 1
        # 旧岗通过真实接口代办（此时引擎里没有进行中的交接，旧岗本就持权）
        r = c.post("/api/segments/S10/script/return", headers=H("dir1-token"),
                   json={"note": "代新岗退回：事实错误须补稿"})
        assert r.status_code == 200, r.text
    m["minute4_actor"] = "旧岗赵野（新岗请求→跨岗转述→旧岗代办）"
    total_4 = real_checklist_size(c)
    m["timeline"].append(("4' 退稿后", total_4, total_4))
    set_clock(c, T0 + 360)  # 6'
    c.post("/api/segments/S09/extension", headers=H("host-token"),
           json={"reason": "访谈延到 12:00", "extend_to_sec": T0 + 720})
    total_6 = real_checklist_size(c)
    m["timeline"].append(("6' 拖时衔接问题", total_6, total_6))
    set_clock(c, T0 + 720)  # 12'：当前段安全结束，才建立真实交接并一次完成
    c.post("/api/director/stop", headers=H("dir1-token"), json={})
    hid = c.post("/api/handovers", headers=H("prod-token"),
                 json={"outgoing_id": "dir-1", "incoming_id": "dir-2"}).json()["handover"]["id"]
    accept_all(c, hid)
    assert c.post(f"/api/handovers/{hid}/complete",
                  headers=H("dir2-token")).status_code == 200
    m["timeline"].append(("12' 完成接班", 0, staged_unconfirmed(c)[1]))
    m["wait_future_sec"] = 600        # 后文也要等到 12'
    m["wait_air_sec"] = 600
    cm.__exit__(None, None, None)
    return m


def main():
    staged = run_staged()
    whole = run_whole_wait()
    print("=" * 78)
    print("交接协议对照（同一条 0/2/4/6/12 分钟时间线，清单均从真实在办状态生成）")
    print("=" * 78)
    rows = [
        ("后文办理权交接等待", f"{staged['wait_future_sec']} 秒（发起即交）",
         f"{whole['wait_future_sec']} 秒（等到 12'）"),
        ("现场控制交接等待", f"{staged['wait_air_sec']} 秒（当前段安全结束）",
         f"{whole['wait_air_sec']} 秒（当前段安全结束）"),
        ("4' 退稿跨岗转述次数", str(staged["relay"]), str(whole["relay"])),
        ("4' 后续问题立即办理人", staged["minute4_actor"], whole["minute4_actor"]),
    ]
    for label, a, b in rows:
        print(f"\n● {label}\n    分段交接 : {a}\n    整体等待 : {b}")
    print("\n● 各时点实际仍未确认项 / 清单总项（静态复制清单不会随状态变化，这里实时生成）")
    print(f"    {'时点':<18}{'分段交接':>14}{'整体等待':>14}")
    for (ta, pa, na), (tb, pb, nb) in zip(staged["timeline"], whole["timeline"]):
        assert ta == tb
        print(f"    {ta:<18}{f'{pa}/{na}':>14}{f'{pb}/{nb}':>14}")
    print("\n● 6' 拖时衔接问题")
    print("    分段交接 : 立即成为新岗的待确认衔接问题，新岗据此重排后文硬点（旧岗无权改已交出段）")
    print("    整体等待 : 新岗只能获知不能办理；旧岗继续代办，12' 交接时该项仍须新岗逐项确认")
    print("\n结论：两种协议都强制逐项确认、当前连续且不丢责任；分段交接少一次跨岗转述、")
    print("后文问题可由新岗立即办理，代价是过渡期须按 current_air/future 两个责任域精确分权。")
    assert staged["relay"] == 0 and whole["relay"] == 1
    assert staged["wait_future_sec"] < whole["wait_future_sec"]
    assert staged["timeline"][-1][0] == "12' 完成接班" and staged["timeline"][-1][1] == 0
    print("\n模拟断言全部通过。")


if __name__ == "__main__":
    main()
