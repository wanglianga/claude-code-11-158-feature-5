"""直播轮班交接（分段协议）后端场景测试。

覆盖题目要求：真实清单生成、逐项确认/拒收/追问、责任域服务端拦截、
新增事项不覆盖旧确认、拖时衔接问题、撤回/换人/应急接管、事实责任不回写、
完成后旧岗越权阻止，以及 0/2/4/6/12 分钟样例的分段协议全程。
"""

import os
import threading

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("NEWSROOM_DB", "/tmp/placeholder.db")

from app import db as dbmod
from app.main import create_app

T0 = 12 * 3600 + 4 * 60
HARD = 12 * 3600 + 12 * 60


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSROOM_DB", str(tmp_path / "ho.db"))
    with TestClient(create_app()) as c:
        c.db_path = os.environ["NEWSROOM_DB"]
        yield c


def h(token):
    return {"X-Token": token}


def state(c, token="dir1-token"):
    return c.get("/api/state", headers=h(token)).json()


def prepare_all(c):
    c.post("/api/segments/S10/script", headers=h("rep2-token"),
           json={"content": "高温橙色预警，供电负荷创新高。"})
    c.post("/api/segments/S11/audio", headers=h("rep1-token"), json={"ready": True})
    c.post("/api/segments/S10/audio", headers=h("rep2-token"), json={"ready": True})
    for sid, pts in [
        ("S09", [{"key": "p1", "label": "错峰", "sec": 60},
                 {"key": "p2", "label": "补水", "sec": 60},
                 {"key": "p3", "label": "参与", "sec": 60}]),
        ("S10", [{"key": "p1", "label": "预警", "sec": 90},
                 {"key": "p2", "label": "保供", "sec": 90}]),
    ]:
        r = c.post(f"/api/segments/{sid}/outline/confirm", headers=h("host-token"),
                   json={"text": "确认稿", "points": pts})
        assert r.status_code == 200, r.text


def start_airing(c, token="dir1-token", sid="S09"):
    r = c.post("/api/director/start", headers=h(token), json={"segment_id": sid})
    assert r.status_code == 200, r.text
    return r


def initiate(c, outgoing="dir-1", incoming="dir-2", planned=T0 + 120, token="prod-token"):
    r = c.post("/api/handovers", headers=h(token),
               json={"outgoing_id": outgoing, "incoming_id": incoming,
                     "planned_at_sec": planned, "note": "午间轮班"})
    assert r.status_code == 200, r.text
    return r.json()["handover"]["id"]


def item_map(st):
    return {i["code"]: i for i in st["active_handover"]["items"]}


def accept_all(c, hid, token="dir2-token"):
    st = state(c, token)
    for it in st["active_handover"]["items"]:
        if it["status"] != "accepted":
            r = c.post(f"/api/handovers/{hid}/items/{it['id']}/accept", headers=h(token))
            assert r.status_code == 200, r.text


# --------------------------------------------------------------------- 清单与发起
def test_checklist_built_from_real_state(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    st = state(client)
    codes = {i["code"] for i in st["active_handover"]["items"]}
    # 当前段已播位置、下一硬点、仍需人工判断的问题都来自真实状态
    assert "current:S09" in codes
    assert "hardpoint" in codes
    cur = next(i for i in st["active_handover"]["items"] if i["code"] == "current:S09")
    assert cur["detail"]["actual_start_sec"] == T0
    hp = next(i for i in st["active_handover"]["items"] if i["code"] == "hardpoint")
    assert hp["detail"]["hardpoint_sec"] == HARD


def test_checklist_contains_material_and_outline_gaps(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSROOM_DB", str(tmp_path / "ho2.db"))
    with TestClient(create_app()) as c:
        # 不做任何准备直接发起（此时无在播段）
        hid = initiate(c)
        st = state(c)
        codes = {i["code"] for i in st["active_handover"]["items"]}
        assert "script:S10" in codes, "记者尚欠 S10 稿件须入清单"
        assert "outline:S09" in codes, "主持未确认 S09 提纲须入清单"
        assert "audio:S11" in codes
        kinds = {i["kind"] for i in st["active_handover"]["items"]}
        assert {"material", "outline", "hardpoint", "question"} <= kinds


def test_only_supervisor_schedules_and_directors_only(client):
    r = client.post("/api/handovers", headers=h("dir1-token"),
                    json={"outgoing_id": "dir-1", "incoming_id": "dir-2"})
    assert r.status_code == 403
    r = client.post("/api/handovers", headers=h("prod-token"),
                    json={"outgoing_id": "rep-1", "incoming_id": "dir-2"})
    assert r.status_code == 409 and "导播岗位" in r.json()["detail"]
    r = client.post("/api/handovers", headers=h("prod-token"),
                    json={"outgoing_id": "dir-1", "incoming_id": "dir-1"})
    assert r.status_code == 409


# --------------------------------------------------------------------- 责任域
def test_staged_responsibility_split_and_server_guards(client):
    prepare_all(client)
    start_airing(client)
    initiate(client)
    st = state(client)
    assert st["responsibility"]["mode"] == "staged"
    assert st["responsibility"]["current_air"]["id"] == "dir-1"
    assert st["responsibility"]["future"]["id"] == "dir-2"
    # 旧岗无权改已交出的后文（退稿/调序/恢复方案）
    r = client.post("/api/segments/S10/script/return", headers=h("dir1-token"),
                    json={"note": "事实错误"})
    assert r.status_code == 403 and "后文办理" in r.json()["detail"]
    r = client.post("/api/plan/reorder", headers=h("dir1-token"),
                    json={"ordered_ids": ["S10", "S11", "S12"]})
    assert r.status_code == 403
    # 新岗可独立退稿；旧岗不能结束在播段之外，新岗不能结束当前段
    r = client.post("/api/segments/S10/script/return", headers=h("dir2-token"),
                    json={"note": "事实错误，退回补稿"})
    assert r.status_code == 200
    r = client.post("/api/director/stop", headers=h("dir2-token"), json={})
    assert r.status_code == 403 and "现场控制" in r.json()["detail"]
    # 旧岗仍控制现场
    assert client.post("/api/clock/pause", headers=h("dir1-token"),
                       json={}).status_code == 200
    assert client.post("/api/clock/pause", headers=h("dir2-token"),
                       json={}).status_code == 403
    # 交接进行中任何导播都不能开始下一条
    assert client.post("/api/director/start", headers=h("dir2-token"),
                       json={"segment_id": "S10"}).status_code == 403
    # 记者/主持的本职操作不受导播交接限制
    assert client.post("/api/segments/S10/script", headers=h("rep2-token"),
                       json={"content": "补正后的稿件"}).status_code == 200


def test_producer_keeps_own_authority_during_handover(client):
    prepare_all(client)
    start_airing(client)
    initiate(client)
    # 制片人退稿、调序仍是其本职，不被导播交接拦截
    r = client.post("/api/segments/S10/script/return", headers=h("prod-token"),
                    json={"note": "制片意见"})
    assert r.status_code == 200
    r = client.post("/api/plan/reorder", headers=h("prod-token"),
                    json={"ordered_ids": ["S11", "S10", "S12"]})
    assert r.status_code == 200


# --------------------------------------------------------------------- 逐项确认
def test_item_lifecycle_reject_ask_blocks_completion(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    st = state(client, "dir2-token")
    # 旧岗不能替新岗确认
    some_id = st["active_handover"]["items"][0]["id"]
    r = client.post(f"/api/handovers/{hid}/items/{some_id}/accept", headers=h("dir1-token"))
    assert r.status_code == 403
    # 拒收一项
    cur = next(i for i in st["active_handover"]["items"] if i["code"] == "current:S09")
    r = client.post(f"/api/handovers/{hid}/items/{cur['id']}/reject", headers=h("dir2-token"),
                    json={"reason": "已播位置说明不清"})
    assert r.status_code == 200
    client.post("/api/director/stop", headers=h("dir1-token"), json={})
    r = client.post(f"/api/handovers/{hid}/complete", headers=h("dir2-token"))
    assert r.status_code == 409 and "拒收 1 项" in r.json()["detail"]
    # 追问同样拦住完成，旧岗答复后回到待确认
    client.post(f"/api/handovers/{hid}/items/{cur['id']}/reset", headers=h("dir2-token"))
    client.post(f"/api/handovers/{hid}/items/{cur['id']}/ask", headers=h("dir2-token"),
                json={"text": "实际开始点位是？"})
    r = client.post(f"/api/handovers/{hid}/complete", headers=h("dir2-token"))
    assert r.status_code == 409 and "待答 1 项" in r.json()["detail"]
    r = client.post(f"/api/handovers/{hid}/items/{cur['id']}/answer", headers=h("dir1-token"),
                    json={"text": "12:04 整，已播 2 分钟"})
    assert r.status_code == 200
    st = state(client, "dir2-token")
    assert item_map(st)["current:S09"]["status"] == "pending"
    accept_all(client, hid)
    r = client.post(f"/api/handovers/{hid}/complete", headers=h("dir2-token"))
    assert r.status_code == 200


def test_open_page_or_timer_does_not_hand_over(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    # 新岗只是反复打开状态页、时钟走到计划交接时刻，都不构成接班
    for _ in range(3):
        state(client, "dir2-token")
    conn = dbmod.connect(client.db_path)
    dbmod.set_clock(conn, T0 + 120, True)
    conn.close()
    st = state(client, "dir2-token")
    assert st["active_handover"]["status"] == "staged"
    assert all(i["status"] == "pending" for i in st["active_handover"]["items"])
    # 旧岗自己也不能点完成
    r = client.post(f"/api/handovers/{hid}/complete", headers=h("dir1-token"))
    assert r.status_code == 403


# --------------------------------------------------------------------- 新增事项
def test_new_item_after_issue_never_overrides_prior_confirmation(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    st = state(client, "dir2-token")
    hp = item_map(st)["hardpoint"]
    client.post(f"/api/handovers/{hid}/items/{hp['id']}/accept", headers=h("dir2-token"))
    # 第 4 分钟：新岗退 S10 稿 → 清单追加新事项，硬点项确认保持不变
    r = client.post("/api/segments/S10/script/return", headers=h("dir2-token"),
                    json={"note": "事实错误须退回补稿"})
    assert r.status_code == 200
    st = state(client, "dir2-token")
    im = item_map(st)
    assert im["hardpoint"]["status"] == "accepted"
    assert im["script:S10"]["status"] == "pending" and im["script:S10"]["is_new"] == 1
    assert st["active_handover"]["new_since_issue"] == 1
    # 已正式交出的无关事项（硬点）不因此收回
    assert im["hardpoint"]["status"] == "accepted"


def test_extension_creates_link_question_without_touching_inputs(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    st = state(client, "dir2-token")
    cur = item_map(st)["current:S09"]
    client.post(f"/api/handovers/{hid}/items/{cur['id']}/ask", headers=h("dir2-token"),
                json={"text": "嘉宾状态如何？"})
    # 第 6 分钟：主持确认延长到 12:12
    r = client.post("/api/segments/S09/extension", headers=h("host-token"),
                    json={"reason": "访谈还要延到 12:12", "extend_to_sec": HARD})
    assert r.status_code == 200
    st = state(client, "dir2-token")
    im = item_map(st)
    link = next(i for i in st["active_handover"]["items"] if i["kind"] == "link")
    assert link["status"] == "pending" and link["is_new"] == 1
    # 正在输入/追问的说明不被覆盖
    assert im["current:S09"]["status"] == "pending_answer"
    assert im["current:S09"]["question_text"] == "嘉宾状态如何？"
    assert link["detail"]["hardpoint_remaining_sec"] == 0
    # 延长登记不回写已发生事实
    f = next(x for x in st["facts"] if x["segment_id"] == "S09")
    assert f["actual_end_sec"] is None and f["started_by"] == "dir-1"


# --------------------------------------------------------------------- 完成与责任
def test_completion_requires_no_airing_and_all_accepted(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    accept_all(client, hid)
    # 段还在播：不能完成最后接管
    r = client.post(f"/api/handovers/{hid}/complete", headers=h("dir2-token"))
    assert r.status_code == 409 and "安全结束" in r.json()["detail"]
    client.post("/api/director/stop", headers=h("dir1-token"), json={})
    assert client.post(f"/api/handovers/{hid}/complete",
                       headers=h("dir2-token")).status_code == 200
    st = state(client)
    assert st["active_handover"] is None
    assert st["responsibility"]["mode"] == "completed"


def test_post_completion_old_director_blocked_and_facts_kept(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    client.post("/api/director/stop", headers=h("dir1-token"), json={})
    accept_all(client, hid)
    client.post(f"/api/handovers/{hid}/complete", headers=h("dir2-token"))
    # 交班后旧页再点结束/调序/退稿，服务端按真实责任阻止
    assert client.post("/api/plan/reorder", headers=h("dir1-token"),
                       json={"ordered_ids": ["S10", "S11", "S12"]}).status_code == 403
    assert client.post("/api/segments/S10/script/return", headers=h("dir1-token"),
                       json={"note": "x"}).status_code == 403
    # 新岗开播下一段，事实里 S09 保留旧岗操作者，S10 记新岗
    r = client.post("/api/director/start", headers=h("dir2-token"),
                    json={"segment_id": "S10"})
    assert r.status_code == 200
    st = state(client, "dir2-token")
    f09 = next(f for f in st["facts"] if f["segment_id"] == "S09")
    f10 = next(f for f in st["facts"] if f["segment_id"] == "S10")
    assert (f09["started_by"], f09["stopped_by"]) == ("dir-1", "dir-1")
    assert f10["started_by"] == "dir-2"
    # 旧岗无法结束新岗在播的段
    assert client.post("/api/director/stop", headers=h("dir1-token"),
                       json={}).status_code == 403
    assert client.post("/api/director/stop", headers=h("dir2-token"),
                       json={}).status_code == 200


def test_logout_does_not_release_responsibility(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    client.post("/api/director/stop", headers=h("dir1-token"), json={})
    accept_all(client, hid)
    client.post(f"/api/handovers/{hid}/complete", headers=h("dir2-token"))
    # “旧岗退出登录”用不带令牌/重新登录模拟：责任来自服务端交接状态，与会话无关
    r = client.post("/api/director/start", headers=h("dir1-token"),
                    json={"segment_id": "S10"})
    assert r.status_code == 403
    st = state(client, "dir2-token")
    assert st["responsibility"]["current_air"]["id"] == "dir-2"


# --------------------------------------------------------------------- 撤回/换人/应急
def test_revoke_by_either_party_restores_outgoing(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    # 新岗先确认一项，再撤回
    st = state(client, "dir2-token")
    client.post(f"/api/handovers/{hid}/items/{st['active_handover']['items'][0]['id']}/accept",
                headers=h("dir2-token"))
    check_revoke = client.post(f"/api/handovers/{hid}/revoke", headers=h("dir2-token"),
                               json={"reason": "新岗临时有其他任务"})
    assert check_revoke.status_code == 200
    st = state(client)
    assert st["active_handover"] is None
    assert st["responsibility"]["mode"] == "revoked"
    # 旧岗重新拿到全部责任，新岗操作被阻止
    assert client.post("/api/plan/reorder", headers=h("dir2-token"),
                       json={"ordered_ids": ["S10", "S11", "S12"]}).status_code == 403
    assert client.post("/api/plan/reorder", headers=h("dir1-token"),
                       json={"ordered_ids": ["S10", "S11", "S12"]}).status_code == 200
    # 旧岗本人同样可以撤回（再发起一轮，由旧岗撤回），双方都有撤回权
    hid2 = initiate(client)
    r2 = client.post(f"/api/handovers/{hid2}/revoke", headers=h("dir1-token"),
                     json={"reason": "旧岗判断当前不宜交接"})
    assert r2.status_code == 200
    assert state(client)["responsibility"]["mode"] == "revoked"


def test_concurrent_revoke_only_one_wins_without_responsibility_gap(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    results = []
    barrier = threading.Barrier(2)

    def revoke(token):
        c2 = TestClient(create_app())
        barrier.wait()
        r = c2.post(f"/api/handovers/{hid}/revoke", headers=h(token),
                    json={"reason": "双方同时撤回"})
        results.append((token, r.status_code))
        c2.close()

    t1 = threading.Thread(target=revoke, args=("dir1-token",))
    t2 = threading.Thread(target=revoke, args=("dir2-token",))
    t1.start(); t2.start(); t1.join(); t2.join()
    codes = sorted(c for _, c in results)
    # 一个撤回成功，另一个因交接已结束而冲突；不会出现双方都“成功”或责任悬空
    assert codes == [200, 409], results
    st = state(client)
    assert st["active_handover"] is None
    assert st["responsibility"]["mode"] == "revoked"
    # 在播段责任明确仍指向旧岗，不存在无人负责的在播访谈
    assert st["responsibility"]["current_air"]["id"] == "dir-1"


def test_reassign_resets_confirmations_and_requires_recheck(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    accept_all(client, hid)
    # 主管把新岗从 dir-2 换成 dir-1 不允许（与旧岗同人），换 dir-2→另一名导播需第三人，
    # 现有两名导播下用“旧岗↔新岗对调”验证作废逻辑：先撤回再发起新一轮并换人
    client.post(f"/api/handovers/{hid}/revoke", headers=h("prod-token"),
                json={"reason": "安排调整"})
    hid2 = initiate(client, outgoing="dir-1", incoming="dir-2")
    accept_all(client, hid2)
    # 两名导播体系内 reassign 到旧岗被拒
    r = client.post(f"/api/handovers/{hid2}/reassign", headers=h("prod-token"),
                    json={"new_incoming_id": "dir-1", "reason": "新岗缺席"})
    assert r.status_code == 409
    # 第三名导播（种子已含 dir-3）作为替补；INSERT OR IGNORE 保证可重复执行
    conn = dbmod.connect(client.db_path)
    conn.execute("INSERT OR IGNORE INTO users (id,name,role,title,token) VALUES "
                 "('dir-3','周衡','director','导播（替补）','dir3-token')")
    conn.close()
    r = client.post(f"/api/handovers/{hid2}/reassign", headers=h("prod-token"),
                    json={"new_incoming_id": "dir-3", "reason": "韩松缺席，主管指定替补"})
    assert r.status_code == 200
    st = state(client, "dir3-token")
    assert all(i["status"] == "pending" for i in st["active_handover"]["items"]), \
        "原新岗确认必须全部作废，替补重新确认"
    assert st["responsibility"]["future"]["id"] == "dir-3"
    # 原新岗 dir-2 再操作后文被阻止
    assert client.post("/api/plan/reorder", headers=h("dir2-token"),
                       json={"ordered_ids": ["S10", "S11", "S12"]}).status_code == 403


def test_emergency_takeover_records_reason_and_keeps_unresolved(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    st = state(client, "dir2-token")
    cur = item_map(st)["current:S09"]
    client.post(f"/api/handovers/{hid}/items/{cur['id']}/reject", headers=h("dir2-token"),
                json={"reason": "说明不足，无法接"})
    r = client.post(f"/api/handovers/{hid}/emergency", headers=h("prod-token"),
                    json={"reason": "新岗失联，现场必须立即处置"})
    assert r.status_code == 200
    assert len(r.json()["unresolved"]) >= 1
    st = state(client)
    assert st["active_handover"] is None
    assert st["responsibility"]["mode"] == "emergency"
    assert st["responsibility"]["current_air"]["id"] == "prod-1"
    detail = next(x for x in st["handovers"] if x["id"] == hid)
    assert detail["emergency_reason"] and detail["unresolved"]
    # 没有伪造新岗同意：拒收项原样保留
    assert any(i["status"] == "rejected" for i in detail["items"])
    # 主管凭实名接管可执行现场播控，导播均被挡
    assert client.post("/api/director/stop", headers=h("prod-token"),
                       json={}).status_code == 200
    assert client.post("/api/director/stop", headers=h("dir1-token"),
                       json={}).status_code == 403


def test_no_emergency_without_real_takeover_for_producer_air_control(client):
    prepare_all(client)
    start_airing(client)
    # 未应急接管时制片人不能操作现场播控
    r = client.post("/api/director/stop", headers=h("prod-token"), json={})
    assert r.status_code == 403 and "应急接管" in r.json()["detail"]


# --------------------------------------------------------------------- 提前结束与补稿
def test_early_end_while_incoming_unconfirmed_stays_open(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    # 当前段提前结束，但新岗一项未确认：交接保持未接，现场责任仍挂旧岗
    client.post("/api/director/stop", headers=h("dir1-token"), json={})
    r = client.post(f"/api/handovers/{hid}/complete", headers=h("dir2-token"))
    assert r.status_code == 409 and "未确认" in r.json()["detail"]
    st = state(client)
    assert st["active_handover"]["status"] == "staged"
    assert st["responsibility"]["current_air"]["id"] == "dir-1"


def test_reporter_resubmit_during_handover_updates_checklist(client):
    prepare_all(client)
    start_airing(client)
    hid = initiate(client)
    client.post("/api/segments/S10/script/return", headers=h("dir2-token"),
                json={"note": "事实错误"})
    st = state(client, "dir2-token")
    assert item_map(st)["script:S10"]["is_new"] == 1
    # 记者补稿后，S10 缺料消失；清单保留该项的处理痕迹，新岗仍需对其作出结论
    r = client.post("/api/segments/S10/script", headers=h("rep2-token"),
                    json={"content": "补正后的 S10 稿件"})
    assert r.status_code == 200
    st = state(client, "dir2-token")
    s10 = next(s for s in st["segments"] if s["id"] == "S10")
    assert s10["script_status"] == "submitted"
    # 历史项不自动关闭，由新岗人工确认（系统不替人接班）
    assert item_map(st)["script:S10"]["status"] == "pending"


def test_prior_acceptance_resets_on_real_change_not_refresh(client):
    # 种子态（12:04 暂停、差额 2:00、无在播段）发起交接
    hid = initiate(client)
    st = state(client, "dir2-token")
    hp = item_map(st)["hardpoint"]
    client.post(f"/api/handovers/{hid}/items/{hp['id']}/accept", headers=h("dir2-token"))
    # 一次不改变底层事实的写操作（留说明）会触发同步，但硬点指纹未变 → 不误伤已接下
    assert client.post(f"/api/handovers/{hid}/note", headers=h("dir1-token"),
                       json={"text": "硬点我会盯紧"}).status_code == 200
    st = state(client, "dir2-token")
    assert item_map(st)["hardpoint"]["status"] == "accepted"
    # 实质变化：制片人撤出 S11，剩余计划合计 600→480，硬点指纹变化
    # → 原“已接下”自动回退待确认，并产生重确认事件（不伪造新岗同意）
    r = client.post("/api/recovery/approve", headers=h("prod-token"),
                    json={"mode": "withdraw", "withdraw_ids": ["S11"]})
    assert r.status_code == 200, r.text
    st = state(client, "dir2-token")
    assert item_map(st)["hardpoint"]["status"] == "pending"
    detail = next(x for x in st["handovers"] if x["id"] == hid)
    assert any(e["type"] == "handover_item_reconfirm" for e in detail["timeline"])


# --------------------------------------------------------------------- 0/2/4/6/12 全程
def test_full_staged_minute_by_minute_scenario(client):
    """对照题目样例（分段协议）：0' 开播、2' 发起、4' 新岗独立退稿、6' 拖时衔接、12' 交班。"""
    prepare_all(client)
    # 第 0 分钟：旧岗 dir-1 开始访谈 S09
    start_airing(client, "dir1-token")
    conn = dbmod.connect(client.db_path)
    dbmod.set_clock(conn, T0 + 120, True)  # 第 2 分钟
    conn.close()
    hid = initiate(client, planned=T0 + 120)
    st = state(client, "dir2-token")
    assert st["responsibility"]["current_air"]["id"] == "dir-1"
    assert st["responsibility"]["future"]["id"] == "dir-2"
    # 第 4 分钟：新岗独立退 S10，旧岗无权改已交出后文
    conn = dbmod.connect(client.db_path)
    dbmod.set_clock(conn, T0 + 240, True)
    conn.close()
    assert client.post("/api/segments/S10/script/return", headers=h("dir1-token"),
                       json={"note": "x"}).status_code == 403
    assert client.post("/api/segments/S10/script/return", headers=h("dir2-token"),
                       json={"note": "事实错误须退回补稿"}).status_code == 200
    # 第 6 分钟：主持确认延到第 12 分钟，形成待确认衔接问题
    conn = dbmod.connect(client.db_path)
    dbmod.set_clock(conn, T0 + 360, True)
    conn.close()
    client.post("/api/segments/S09/extension", headers=h("host-token"),
                json={"reason": "当前访谈延到 12:00", "extend_to_sec": T0 + 720})
    st = state(client, "dir2-token")
    link = next(i for i in st["active_handover"]["items"] if i["kind"] == "link")
    assert link["status"] == "pending"
    # 第 12 分钟：旧岗结束在播段，新岗逐项确认后完成接班
    conn = dbmod.connect(client.db_path)
    dbmod.set_clock(conn, T0 + 720, True)
    conn.close()
    assert client.post("/api/director/stop", headers=h("dir1-token"),
                       json={}).status_code == 200
    accept_all(client, hid)
    r = client.post(f"/api/handovers/{hid}/complete", headers=h("dir2-token"))
    assert r.status_code == 200
    st = state(client, "dir2-token")
    assert st["responsibility"]["mode"] == "completed"
    # 回看：时间线含发起、新事项、延长、完成，且两岗责任变化可追溯
    detail = next(x for x in st["handovers"] if x["id"] == hid)
    types = {e["type"] for e in detail["timeline"]}
    assert {"handover_initiated", "handover_new_item", "handover_completed"} <= types
    # 跨岗转述次数=0（新岗第 4 分钟直接退稿），问答在追问场景才产生
    assert not any(m["kind"] == "question" for m in detail["messages"])
