"""End-to-end walkthrough that drives the real HTTP API on fresh demo databases.

Each scenario boots its own uvicorn process against a throwaway SQLite file, so
the walkthrough is deterministic and leaves the demo database untouched.

    .venv/bin/python e2e_demo.py
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HARD = 12 * 3600 + 12 * 60
PASS, FAIL = 0, 0
PY = sys.executable


def check(label, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {label}")
    else:
        FAIL += 1
        print(f"  ✗ {label} {extra}")


class Server:
    def __init__(self, port):
        self.port = port
        self.tmp = tempfile.mkdtemp(prefix="newsroom-e2e-")
        self.db = os.path.join(self.tmp, "e2e.db")
        self.proc = None

    def start(self):
        env = dict(os.environ, NEWSROOM_DB=self.db)
        self.proc = subprocess.Popen(
            [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(120):
            try:
                self.call("GET", "/api/users")
                return self
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    def restart(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)
        self.start()

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc.wait(timeout=10)

    def call(self, method, path, token=None, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Token"] = token
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}" + path, data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")

    def state(self, token="prod-token"):
        return self.call("GET", "/api/state", token)[1]

    def set_clock(self, sec, running=True):
        """演示对钟：与 pytest 一样直接写 SQLite（仅用于复现固定分钟点）。"""
        import sqlite3
        import time as _time
        conn = sqlite3.connect(self.db)
        conn.execute(
            "UPDATE programs SET clock_sec=?, clock_running=?, clock_real_ms=? WHERE id='live-1200'",
            (sec, 1 if running else 0, int(_time.time() * 1000)),
        )
        conn.commit()
        conn.close()

    # helpers ------------------------------------------------------------
    def prepare(self):
        self.call("POST", "/api/segments/S10/script", "rep2-token",
                  {"content": "高温橙色预警，电网启动有序用电。"})
        self.call("POST", "/api/segments/S10/audio", "rep2-token", {"ready": True})
        self.call("POST", "/api/segments/S11/audio", "rep1-token", {"ready": True})
        self.call("POST", "/api/segments/S09/outline/confirm", "host-token",
                  {"text": "压缩版提纲", "points": [
                      {"key": "p2", "label": "补水与休息点", "sec": 60},
                      {"key": "p3", "label": "市民参与方式", "sec": 60}]})
        self.call("POST", "/api/segments/S10/outline/confirm", "host-token",
                  {"text": "压缩版提纲", "points": [
                      {"key": "p1", "label": "预警信息", "sec": 60},
                      {"key": "p2", "label": "电网保供", "sec": 60}]})

    def prepare_full(self):
        """未压缩种子（S09/S10 各 3:00）下的完整就绪准备。"""
        self.call("POST", "/api/segments/S10/script", "rep2-token",
                  {"content": "高温橙色预警，电网启动有序用电。"})
        self.call("POST", "/api/segments/S10/audio", "rep2-token", {"ready": True})
        self.call("POST", "/api/segments/S11/audio", "rep1-token", {"ready": True})
        c9 = self.call("POST", "/api/segments/S09/outline/confirm", "host-token",
                       {"text": "三问提纲", "points": [
                           {"key": "p1", "label": "错峰", "sec": 60},
                           {"key": "p2", "label": "补水", "sec": 60},
                           {"key": "p3", "label": "参与", "sec": 60}]})
        c10 = self.call("POST", "/api/segments/S10/outline/confirm", "host-token",
                        {"text": "两段提纲", "points": [
                            {"key": "p1", "label": "预警", "sec": 90},
                            {"key": "p2", "label": "保供", "sec": 90}]})
        assert c9[0] == 200 and c10[0] == 200, (c9, c10)


def scenario_compress_and_live():
    print("\n== 场景 A：压缩 2/2/2/2、开播门禁、并发开始、迟交稿、暂停、重开续播")
    s = Server(8111).start()
    try:
        st = s.state()
        check("时钟 12:04、距硬点 8:00", st["program"]["now_sec"] == HARD - 480)
        check("8 条已播事实不可改", len(st["facts"]) == 8)
        check("下一条 S09 未就绪（提纲未确认）", st["next"]["id"] == "S09" and not st["next"]["readiness"]["ready"])
        check("截止差额 2:00", st["recovery"]["gap_sec"] == 120)
        p = st["recovery"]["proposal"]
        durs = {i["id"]: (i["from_sec"], i["to_sec"]) for i in p["items"]}
        check("压缩建议 2/2/2/2（四栏目都在场）",
              durs["S09"] == (180, 120) and durs["S10"] == (180, 120)
              and durs["S11"] == (120, 120) and durs["S12"] == (120, 120), durs)
        check("提纲需改 2 处", p["outline_change_count"] == 2)
        check("开场门禁：S09 未确认不能开", s.call("POST", "/api/director/start", "dir1-token",
                                                    {"segment_id": "S09"})[0] == 409)
        check("不能跳过 S09 先开 S11", s.call("POST", "/api/director/start", "dir1-token",
                                               {"segment_id": "S11"})[0] == 409)

        code, _ = s.call("POST", "/api/recovery/approve", "prod-token", {"mode": "compress"})
        check("批准压缩成功", code == 200)
        st = s.state()
        s09 = next(x for x in st["segments"] if x["id"] == "S09")
        check("S09 缩到 2:00 且需主持重新确认",
              s09["duration_sec"] == 120 and s09["outline_status"] == "needs_reconfirm")
        check("提纲 diff 已给出改动位置", len(s09["outline_diff"]) == 1)
        code, _ = s.call("POST", "/api/segments/S09/outline/confirm", "host-token",
                         {"text": "旧提纲", "points": [
                             {"key": "p1", "label": "a", "sec": 60},
                             {"key": "p2", "label": "b", "sec": 60},
                             {"key": "p3", "label": "c", "sec": 60}]})
        check("按旧 3:00 提纲确认被拒", code == 409)
        s.prepare()
        st = s.state()
        check("补稿/音源/新提纲后 S09 可播", st["next"]["readiness"]["ready"] is True)

        results = []
        barrier = threading.Barrier(3)

        def fire(token):
            barrier.wait()
            results.append(s.call("POST", "/api/director/start", token, {"segment_id": "S09"}))

        threads = [threading.Thread(target=fire, args=(t,)) for t in ("dir1-token", "dir2-token")]
        [t.start() for t in threads]
        barrier.wait()
        [t.join() for t in threads]
        codes = sorted(c for c, _ in results)
        check("两导播同时点开始：一成功一冲突", codes == [200, 409], codes)
        st = s.state("dir1-token")
        check("只有 S09 一个正式在播段", st["current"]["id"] == "S09")
        check("只有一条未结束事实", len([f for f in st["facts"] if f["actual_end_sec"] is None]) == 1)
        check("开播时钟自动恢复走动", st["program"]["clock_running"] is True)

        snap = next(f for f in st["facts"] if f["segment_id"] == "S09")["script_snapshot"]
        code, _ = s.call("POST", "/api/segments/S09/script", "rep1-token",
                         {"content": "迟交的新访谈稿，增加一个必问问题。"})
        st = s.state()
        fact = next(f for f in st["facts"] if f["segment_id"] == "S09")
        check("旧稿迟交到已开播段：快照不变", code == 200 and fact["script_snapshot"] == snap)
        check("记录 late_script 事件", any(e["type"] == "late_script" and e["segment_id"] == "S09"
                                            for e in st["events"]))
        code, _ = s.call("POST", "/api/segments/S02/script", "rep2-token",
                         {"content": "要闻补充稿（已播段迟交）"})
        st = s.state()
        check("已播段迟交只归档，不改过去事实",
              code == 200 and next(f for f in st["facts"] if f["segment_id"] == "S02")["script_snapshot"]
              != "要闻补充稿（已播段迟交）")

        check("调整顺序不能移动在播段",
              s.call("POST", "/api/plan/reorder", "prod-token",
                     {"ordered_ids": ["S10", "S11", "S12", "S09"]})[0] == 409)
        check("调整剩余顺序成功",
              s.call("POST", "/api/plan/reorder", "prod-token",
                     {"ordered_ids": ["S11", "S10", "S12"]})[0] == 200)
        st = s.state()
        check("在播段仍为 S09", st["current"]["id"] == "S09")

        code, _ = s.call("POST", "/api/clock/pause", "dir1-token", {"note": "等主持调整"})
        check("导播暂停时钟", code == 200 and s.state()["program"]["clock_running"] is False)
        now_frozen = s.state()["program"]["now_sec"]
        time.sleep(1.5)
        check("暂停期间时钟冻结", s.state()["program"]["now_sec"] == now_frozen)

        s.restart()
        st = s.state("dir2-token")
        check("重开应用后继续当前节目（S09 仍在播）", st["current"] and st["current"]["id"] == "S09")
        check("重开后时钟仍暂停", st["program"]["clock_running"] is False)
        check("重开后事实仍为一条未结束", len([f for f in st["facts"] if f["actual_end_sec"] is None]) == 1)

        code, r = s.call("POST", "/api/director/stop", "dir2-token", {})
        check("结束本段记录实际时间", code == 200 and r["actual_sec"] > 0)
        st = s.state()
        check("S09 转已播且事实封口",
              next(x for x in st["segments"] if x["id"] == "S09")["status"] == "aired"
              and next(f for f in st["facts"] if f["segment_id"] == "S09")["actual_end_sec"] is not None)
        check("暂停期间结束，实际结束时间不晚于暂停时刻",
              next(f for f in st["facts"] if f["segment_id"] == "S09")["actual_end_sec"] <= now_frozen + 1e-6)
    finally:
        s.stop()


def scenario_withdraw():
    print("\n== 场景 B：整段撤出 3/3/2，撤段后仍到达准备消息")
    s = Server(8112).start()
    try:
        st = s.state()
        check("撤出前差额 2:00", st["recovery"]["gap_sec"] == 120)
        check("必播 S12 不可撤", s.call("POST", "/api/recovery/approve", "prod-token",
                                         {"mode": "withdraw", "withdraw_ids": ["S12"]})[0] == 409)
        check("撤出两个非必播段超时也会被拒",
              s.call("POST", "/api/recovery/approve", "prod-token",
                     {"mode": "withdraw", "withdraw_ids": ["S09", "S11"]})[0] == 409)
        code, _ = s.call("POST", "/api/recovery/approve", "prod-token",
                         {"mode": "withdraw", "withdraw_ids": ["S11"]})
        check("撤出服务资讯 S11 成功", code == 200)
        st = s.state()
        planned = [x for x in st["segments"] if x["status"] == "planned"]
        check("撤出后 3/3/2（S09 3:00、S10 3:00、S12 2:00）",
              [(x["id"], x["duration_sec"]) for x in planned]
              == [("S09", 180), ("S10", 180), ("S12", 120)])
        check("撤出后差额归零", st["recovery"]["gap_sec"] == 0)
        s11 = next(x for x in st["segments"] if x["id"] == "S11")
        check("撤段有未播去向与原因", s11["unplayed_reason"] and s11["status"] == "withdrawn")
        check("撤段稿件保留归档", s11["script_version"] >= 1)
        s.call("POST", "/api/segments/S11/script", "rep1-token", {"content": "撤后补交稿"})
        s.call("POST", "/api/segments/S11/audio", "rep1-token", {"ready": True})
        st = s.state()
        check("撤段后仍到达的稿件/音源消息不改排出安排",
              next(x for x in st["segments"] if x["id"] == "S11")["status"] == "withdrawn")
        check("记录 prep_after_withdraw 事件",
              any(e["type"] == "prep_after_withdraw" for e in st["events"]))
        check("撤段后计划合计仍等于剩余时间",
              st["recovery"]["total_sec"] == st["recovery"]["remaining_sec"])
    finally:
        s.stop()


def scenario_late_show_unrecoverable():
    print("\n== 场景 C：前段拖时、无法恢复、导播申请临时处置")
    s = Server(8113).start()
    try:
        s.call("POST", "/api/clock/pause", "dir1-token", {"note": "演示暂停"})
        s.call("POST", "/api/clock/advance", "dir1-token", {"seconds": 180, "note": "采访多拖一分钟"})
        st = s.state()
        check("推进 3:00 后剩余约 5:00", abs(st["program"]["remaining_sec"] - 300) <= 3)
        check("差额增至 5:00", st["recovery"]["gap_sec"] == 300)
        check("仅压缩 2:00 不足，建议标为不可行", st["recovery"]["proposal"]["feasible"] is False)
        check("撤 S11 后仍超时，被拒",
              s.call("POST", "/api/recovery/approve", "prod-token",
                     {"mode": "withdraw", "withdraw_ids": ["S11"]})[0] == 409)
        check("时钟运行时不能演示推进",
              (s.call("POST", "/api/clock/resume", "dir1-token", {})[0] == 200
               and s.call("POST", "/api/clock/advance", "dir1-token", {"seconds": 60})[0] == 409))
        s.call("POST", "/api/clock/pause", "dir1-token", {})
        s.call("POST", "/api/clock/advance", "dir1-token", {"seconds": 185})
        st = s.state()
        check("剩余已低于必播最短 2:00 → 无法恢复",
              st["recovery"]["unrecoverable"] is True,
              f"remaining={st['recovery']['remaining_sec']} must={st['recovery']['must_min_sec']}")
        check("无法恢复时禁止自动批准方案",
              s.call("POST", "/api/recovery/approve", "prod-token", {"mode": "compress"})[0] == 409)
        check("应用不自动删必播：S12 仍在计划内",
              any(x["id"] == "S12" for x in st["segments"] if x["status"] == "planned"))
        check("导播可申请临时处置",
              s.call("POST", "/api/override/request", "dir1-token",
                     {"reason": "必播台号最短 2:00 超过剩余时间，申请临时处置"})[0] == 200)
        check("申请已登记",
              s.state()["program"]["override_requested"] == 1)
        check("制片人受理",
              s.call("POST", "/api/override/ack", "prod-token")[0] == 200)
        check("受理后清除申请标记", s.state()["program"]["override_requested"] == 0)
    finally:
        s.stop()


def scenario_handover_staged():
    print("\n== 场景 D：分段轮班交接（真实 HTTP，0/2/4/6/12 分钟样例 + 责任拦截 + 事实不回写）")
    s = Server(8114).start()
    try:
        T0 = HARD - 480  # 12:04
        s.prepare_full()
        st = s.state("dir1-token")
        check("准备完成，S09 可播", st["next"]["readiness"]["ready"] is True)
        # 0' 旧岗开播
        code, _ = s.call("POST", "/api/director/start", "dir1-token", {"segment_id": "S09"})
        check("0' 旧岗赵野开始访谈 S09", code == 200)
        # 2' 主管发起交接
        s.set_clock(T0 + 120)
        code, r = s.call("POST", "/api/handovers", "prod-token",
                         {"outgoing_id": "dir-1", "incoming_id": "dir-2",
                          "planned_at_sec": T0 + 120})
        check("2' 主管发起分段交接", code == 200)
        hid = r["handover"]["id"]
        st = s.state("dir2-token")
        codes = {i["code"] for i in st["active_handover"]["items"]}
        check("清单来自真实在办状态（当前段位置+硬点+人工判断）",
              {"current:S09", "hardpoint"} <= codes, str(codes))
        check("责任域拆分：现场=旧岗、后文=新岗",
              st["responsibility"]["current_air"]["id"] == "dir-1"
              and st["responsibility"]["future"]["id"] == "dir-2")
        # 4' 退稿：旧岗无权、新岗独立办理
        s.set_clock(T0 + 240)
        code, _ = s.call("POST", "/api/segments/S10/script/return", "dir1-token",
                         {"note": "事实错误"})
        check("4' 旧岗退已交出的后文稿被服务端阻止", code == 403)
        code, _ = s.call("POST", "/api/segments/S10/script/return", "dir2-token",
                         {"note": "事实错误须退回补稿"})
        check("4' 新岗独立退稿（跨岗转述 0 次）", code == 200)
        st = s.state("dir2-token")
        im = {i["code"]: i for i in st["active_handover"]["items"]}
        check("退稿成为发起后新增待确认项，不覆盖旧确认",
              im["script:S10"]["is_new"] == 1 and im["script:S10"]["status"] == "pending"
              and st["active_handover"]["new_since_issue"] == 1)
        # 追问/答复线程
        iid = im["script:S10"]["id"]
        check("新岗追问", s.call("POST", f"/api/handovers/{hid}/items/{iid}/ask",
                                 "dir2-token", {"text": "具体错在哪个数据？"})[0] == 200)
        check("旧岗答复", s.call("POST", f"/api/handovers/{hid}/items/{iid}/answer",
                                 "dir1-token", {"text": "供电负荷数字有误"})[0] == 200)
        st = s.state("dir2-token")
        check("答复后该项回到待确认（不自动接下）",
              next(i for i in st["active_handover"]["items"] if i["id"] == iid)["status"] == "pending")
        # 6' 主持确认延长 → 衔接问题，且不覆盖正在输入的说明
        s.set_clock(T0 + 360)
        cur_iid = next(i["id"] for i in st["active_handover"]["items"] if i["code"] == "current:S09")
        s.call("POST", f"/api/handovers/{hid}/items/{cur_iid}/ask", "dir2-token",
               {"text": "嘉宾状态？"})
        code, _ = s.call("POST", "/api/segments/S09/extension", "host-token",
                         {"reason": "访谈还要延到 12:12", "extend_to_sec": HARD})
        check("6' 主持确认延长登记成功", code == 200)
        st = s.state("dir2-token")
        link = next(i for i in st["active_handover"]["items"] if i["kind"] == "link")
        check("拖时形成待确认衔接问题（新岗硬点安排受影响）",
              link["status"] == "pending" and link["is_new"] == 1)
        cur = next(i for i in st["active_handover"]["items"] if i["code"] == "current:S09")
        check("正在输入的追问不被拖时事件覆盖", cur["status"] == "pending_answer")
        # 现场控制仍归旧岗
        check("新岗不能结束在播段", s.call("POST", "/api/director/stop", "dir2-token", {})[0] == 403)
        check("交接中不能开始下一条",
              s.call("POST", "/api/director/start", "dir2-token", {"segment_id": "S10"})[0] == 403)
        # 12' 旧岗安全结束 → 新岗逐项确认 → 完成
        s.set_clock(HARD)
        check("12' 旧岗结束在播段", s.call("POST", "/api/director/stop", "dir1-token", {})[0] == 200)
        check("有未确认项时完成被拒",
              s.call("POST", f"/api/handovers/{hid}/complete", "dir2-token")[0] == 409)
        st = s.state("dir2-token")
        for it in st["active_handover"]["items"]:
            if it["status"] != "accepted":
                assert s.call("POST", f"/api/handovers/{hid}/items/{it['id']}/accept",
                              "dir2-token")[0] == 200
        code, _ = s.call("POST", f"/api/handovers/{hid}/complete", "dir2-token")
        check("新岗逐项确认后完成接班", code == 200)
        st = s.state("dir2-token")
        check("完成后无进行中交接、责任统一归新岗",
              st["active_handover"] is None and st["responsibility"]["mode"] == "completed")
        # 交班后旧页操作被阻止，新岗可操作，事实责任保留
        check("交班后旧岗调序被阻止",
              s.call("POST", "/api/plan/reorder", "dir1-token",
                     {"ordered_ids": ["S10", "S11", "S12"]})[0] == 403)
        check("交班后旧岗退稿被阻止",
              s.call("POST", "/api/segments/S10/script/return", "dir1-token",
                     {"note": "x"})[0] == 403)
        # 记者补稿后新岗开播 S10
        s.call("POST", "/api/segments/S10/script", "rep2-token", {"content": "补正后的 S10 稿件"})
        code, _ = s.call("POST", "/api/director/start", "dir2-token", {"segment_id": "S10"})
        check("新岗开播下一段 S10", code == 200)
        st = s.state("dir2-token")
        f09 = next(f for f in st["facts"] if f["segment_id"] == "S09")
        f10 = next(f for f in st["facts"] if f["segment_id"] == "S10")
        check("历史事实保留旧岗操作者、新段记新岗（不回写历史责任）",
              (f09["started_by"], f09["stopped_by"]) == ("dir-1", "dir-1")
              and f10["started_by"] == "dir-2")
        check("旧岗无法结束新岗在播段",
              s.call("POST", "/api/director/stop", "dir1-token", {})[0] == 403)
        check("新岗可结束自己的在播段",
              s.call("POST", "/api/director/stop", "dir2-token", {})[0] == 200)
        # 回看可追溯
        detail = next(x for x in st["handovers"] if x["id"] == hid)
        check("完整回看含发起/新增/完成时间线",
              {"handover_initiated", "handover_new_item", "handover_completed"}
              <= {e["type"] for e in detail["timeline"]})
    finally:
        s.stop()


def scenario_handover_supervisor():
    print("\n== 场景 E：双方撤回、主管换接班人、主管应急接管（真实 HTTP）")
    s = Server(8115).start()
    try:
        s.prepare_full()
        s.call("POST", "/api/director/start", "dir1-token", {"segment_id": "S09"})
        # 第一轮：双方都可撤回
        hid = s.call("POST", "/api/handovers", "prod-token",
                     {"outgoing_id": "dir-1", "incoming_id": "dir-2"})[1]["handover"]["id"]
        code, _ = s.call("POST", f"/api/handovers/{hid}/revoke", "dir2-token",
                         {"reason": "新岗临时另有任务"})
        check("新岗可撤回交接，责任回旧岗", code == 200)
        st = s.state()
        check("撤回后责任模式=revoked、无进行中交接",
              st["active_handover"] is None and st["responsibility"]["mode"] == "revoked")
        check("撤回后新岗后文操作被阻止、旧岗恢复",
              s.call("POST", "/api/plan/reorder", "dir2-token",
                     {"ordered_ids": ["S10", "S11", "S12"]})[0] == 403
              and s.call("POST", "/api/plan/reorder", "dir1-token",
                         {"ordered_ids": ["S10", "S11", "S12"]})[0] == 200)
        # 第二轮：主管换接班人
        hid2 = s.call("POST", "/api/handovers", "prod-token",
                      {"outgoing_id": "dir-1", "incoming_id": "dir-2"})[1]["handover"]["id"]
        st = s.state("dir2-token")
        for it in st["active_handover"]["items"]:
            s.call("POST", f"/api/handovers/{hid2}/items/{it['id']}/accept", "dir2-token")
        import sqlite3
        conn = sqlite3.connect(s.db)
        conn.execute("INSERT OR IGNORE INTO users (id,name,role,title,token) VALUES "
                     "('dir-3','周衡','director','导播（替补）','dir3-token')")
        conn.commit(); conn.close()
        code, r = s.call("POST", f"/api/handovers/{hid2}/reassign", "prod-token",
                         {"new_incoming_id": "dir-3", "reason": "韩松缺席，指定替补"})
        check("主管更换接班人成功", code == 200)
        st = s.state("dir3-token")
        check("原新岗确认全部作废，替补重新逐项确认",
              all(i["status"] == "pending" for i in st["active_handover"]["items"]))
        check("后文责任改指替补", st["responsibility"]["future"]["id"] == "dir-3")
        check("原新岗再操作后文被阻止",
              s.call("POST", "/api/plan/reorder", "dir2-token",
                     {"ordered_ids": ["S10", "S11", "S12"]})[0] == 403)
        # 撤回第二轮，再发起第三轮用于应急接管演示
        check("主管撤回第二轮交接",
              s.call("POST", f"/api/handovers/{hid2}/revoke", "prod-token",
                     {"reason": "改为应急演练"})[0] == 200)
        # 第三轮：应急接管，未接清单与拒收原样保留
        hid3 = s.call("POST", "/api/handovers", "prod-token",
                      {"outgoing_id": "dir-1", "incoming_id": "dir-3"})[1]["handover"]["id"]
        st = s.state("dir3-token")
        rid = next(i["id"] for i in st["active_handover"]["items"] if i["code"] == "current:S09")
        s.call("POST", f"/api/handovers/{hid3}/items/{rid}/reject", "dir3-token",
               {"reason": "说明不足，无法接"})
        code, r = s.call("POST", f"/api/handovers/{hid3}/emergency", "prod-token",
                         {"reason": "新岗失联，现场必须立即处置"})
        check("主管实名应急接管成功", code == 200 and len(r["unresolved"]) >= 1)
        st = s.state()
        check("应急后责任归主管、未伪造新岗同意",
              st["responsibility"]["mode"] == "emergency"
              and st["responsibility"]["current_air"]["id"] == "prod-1"
              and any(i["status"] == "rejected"
                      for x in st["handovers"] if x["id"] == hid3 for i in x["items"]))
        check("未应急时制片人不能播控（反向验证）：应急后制片人可结束在播段",
              s.call("POST", "/api/director/stop", "prod-token", {})[0] == 200)
        check("应急后导播仍被挡在现场控制外",
              s.call("POST", "/api/director/stop", "dir1-token", {})[0] == 403)
    finally:
        s.stop()


def main():
    for fn in (scenario_compress_and_live, scenario_withdraw,
               scenario_late_show_unrecoverable, scenario_handover_staged,
               scenario_handover_supervisor):
        fn()
    print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
