"""第 13 節處理任務(企業稱工單):類型、派工、去重、冷卻、優先級、VED、驗證(v7.9 13.1 至 13.7)。"""
from __future__ import annotations

from datetime import datetime, timedelta


def _now_iso():
    return datetime.now().isoformat(sep=" ", timespec="seconds")


# 13.7 兩類驗證(v7.6)【設計】
SENSOR_TYPES = ("清潔與校正", "更換探頭或送廠", "資料中斷", "現場確認", "設備故障")
RECORD_TYPES = ("附帶採樣", "人工巡查", "標準更新確認", "回報率偏低", "原因不明現場確認")
COMMON_FIELDS = ("work_order_no", "maintained_at", "personnel")
RECORD_FIELDS = {
    "現場比對": ("handheld_DO", "handheld_pH", "measured_at"),
    "附帶採樣": ("sampled_at", "BOD5", "SS", "NH3N"),
    "人工巡查": ("measured_at", "pond_DO"),
    "標準更新確認": ("confirm_result", "confirm_date"),
    "回報率偏低": ("notify_delivered", "flow_feasible"),
    # 2026-11-28 專案負責人核定改歸紀錄驗證類(待寫入 v7.10 13.7)
    "原因不明現場確認": ("confirmed_at", "site_observation", "actual_cause"),
}
FIELD_LABEL = {"work_order_no": "工單編號", "maintained_at": "維護時間", "personnel": "人員",
               "device_id": "設備或感測器編號", "handheld_DO": "手持儀 DO", "handheld_pH": "手持儀 pH",
               "measured_at": "量測時間", "sampled_at": "採樣時間", "BOD5": "BOD5", "SS": "SS", "NH3N": "氨氮",
               "pond_DO": "各池 DO 讀值", "confirm_result": "確認結果", "confirm_date": "確認日期",
               "reconfig_record": "11.3 重新設定的紀錄", "notify_delivered": "通知是否送達",
               "flow_feasible": "回報流程是否可行", "confirmed_at": "確認時間", "site_observation": "現場觀察結果",
               "actual_cause": "判定的實際原因"}


STATUS_LABEL = {"open": "未標記完成", "completed": "觀察期中", "awaiting_backfill": "待補填"}


def task_category(task):
    """sensor(感測驗證類)或 record(紀錄驗證類)。現場比對依觸發來源:R7 為感測驗證類,RV-01 為紀錄驗證類。"""
    if task["type"] == "現場比對":
        return "sensor" if "R7" in task["rules"] else "record"
    return "record" if task["type"] in RECORD_TYPES else "sensor"


def task_category_label(task):
    return "感測驗證類" if task_category(task) == "sensor" else "紀錄驗證類"


def expected_effect(task, flat_hours=None):
    """第 10 節 expected_effect 對管理任務的填法(依 13.7 類別)。"""
    if task_category(task) == "record":
        return "必填回填欄位齊全"
    fh = f"{flat_hours} 小時" if flat_hours else "數值尚未確認"
    fh2 = f"{flat_hours * 2} 小時" if flat_hours else "數值尚未確認"
    return f"觀察期(預設 flat_hours {fh},R3 任務 {fh2})內原觸發條件不再出現"


def required_fields(task):
    need = list(COMMON_FIELDS) + list(RECORD_FIELDS.get(task["type"], ()))
    if task["type"] == "標準更新確認" and (task.get("backfill") or {}).get("confirm_result") == "已修正":
        need.append("reconfig_record")
    return need

ROLE_BY_TYPE = {
    "清潔與校正": "現場維運人員", "現場比對": "現場維運人員", "現場確認": "現場維運人員",
    "附帶採樣": "現場維運人員", "人工巡查": "現場維運人員",
    "更換探頭或送廠": "設備工程師", "設備故障": "設備工程師",
    "資料中斷": "資料管理者", "標準更新確認": "資料管理者", "回報率偏低": "資料管理者",
    "原因不明現場確認": "現場維運人員",
}

# 13.3 重要性
CRITICAL = {("fishpond", "DO1"), ("fishpond", "DO2"), ("fishpond", "DO3"), ("sheep", "fan"),
            ("river", "DO"), ("river", "pH"), ("construction", "hi"), ("construction", "temp"),
            ("construction", "rh"), ("airquality", "pm25"), ("airquality", "pm10"),
            ("sheep", "adult_temp"), ("sheep", "adult_rh"), ("sheep", "adult_thi"), ("sheep", "kid_thi")}
GENERAL_PREFIX = ("EC", "SC", "ORP")

MATRIX = {("關鍵", "高"): "P1", ("關鍵", "中"): "P2", ("關鍵", "低"): "P3",
          ("重要", "高"): "P2", ("重要", "中"): "P3", ("重要", "低"): "P4",
          ("一般", "高"): "P3", ("一般", "中"): "P4", ("一般", "低"): "P4"}
P_ORDER = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}


def criticality(site_type, component):
    if (site_type, component) in CRITICAL:
        return "關鍵"
    if component and component.startswith(GENERAL_PREFIX):
        return "一般"
    return "重要"


def ved(site_type, component):
    """13.4【設計,依 VED 定義套用】"""
    c = component or ""
    if c == "採樣":
        return {"category": "送驗採樣容器與校正過的手持儀(耗材,非故障備品)", "ved": "D"}
    if c == "回報流程" or site_type == "global":
        return {"category": "不涉及備品", "ved": "D"}
    if site_type in ("fishpond", "river") and c in ("DO", "DO1", "DO2", "DO3"):
        return {"category": "DO 探頭(JNC DO485 或 UVDO-485 可作備援)", "ved": "V"}
    if site_type == "construction" and c in ("hi", "temp", "rh"):
        return {"category": "溫濕度與熱指數感測模組", "ved": "V"}
    if c.startswith(GENERAL_PREFIX):
        return {"category": f"{c} 探頭", "ved": "D"}
    if c.startswith("pH"):
        return {"category": "pH 探頭", "ved": "E"}
    if "temp" in c:
        return {"category": "溫度探頭", "ved": "E"}
    if c.startswith("pm"):
        return {"category": "PM 感測器", "ved": "E"}
    return {"category": "通訊與電源模組", "ved": "E"}


class TaskManager:
    def __init__(self, cfg, mode="live"):
        self.cfg = cfg
        self.mode = mode
        self.tasks = []
        self.open = {}            # key → task
        self.last_trigger = {}    # (site, type) → datetime(冷卻期)
        self.seq = 0
        self.keys = {}            # task_id → key(驗證 failed 後重新併入)

    def _role(self, ttype):
        role = ROLE_BY_TYPE.get(ttype, "資料管理者")
        rm = self.cfg.raw("role_map") or {}
        return {"role": role, "assignee": rm.get(role, "")}

    def open_task(self, t, site, site_type, ttype, component, rules, phenomenon, severity,
                  library_id=None, safety=False, cooldown_days=None, key=None, extra=None):
        """開立或併入任務。回傳 (task, is_new)。"""
        key = key or (site, component, ttype)
        if cooldown_days is not None and not safety:
            last = self.last_trigger.get((site, ttype))
            if last is not None and (t.date() - last.date()).days < cooldown_days:
                return None, False
        if key in self.open:
            task = self.open[key]
            task["last_trigger_at"] = t.isoformat(sep=" ")
            for r in rules:
                if r not in task["rules"]:
                    task["rules"].append(r)
            task["merged_triggers"] += 1
            sev_rank = {"低": 0, "中": 1, "高": 2}
            if sev_rank[severity] > sev_rank[task["severity"]]:
                task["severity"] = severity
                task["priority"] = self._priority(site_type, component, severity, safety)
                task["history"].append({"time": t.isoformat(sep=" "), "event": f"嚴重度升為{severity}"})
            return task, False
        self.seq += 1
        crit = criticality(site_type, component)
        task = {
            "task_id": f"WO-{self.mode[0].upper()}{self.seq:05d}",
            "mode": self.mode, "site": site, "type": ttype, "library_id": library_id,
            "component": component, "phenomenon": phenomenon, "rules": list(rules),
            "criticality": crit, "severity": severity,
            "priority": self._priority(site_type, component, severity, safety),
            "spare_parts": [ved(site_type, component)],
            "assignee_role": self._role(ttype)["role"], "assignee": self._role(ttype)["assignee"],
            "opened_at": t.isoformat(sep=" "), "status": "open", "merged_triggers": 0,
            "backfill": None, "verification": None, "history": [],
            "last_trigger_at": t.isoformat(sep=" "),
        }
        if extra:
            task.update(extra)
        task["expected_effect"] = expected_effect(task, self.cfg.get_or_none("flat_hours"))
        if task_category(task) == "record":
            # 13.7 紀錄驗證類:尚未標記完成為 pending
            task["verification"] = {"result": "pending", "category": "紀錄驗證類", "reason": "尚未標記完成"}
        self.tasks.append(task)
        self.open[key] = task
        self.keys[task["task_id"]] = key
        if cooldown_days is not None:
            self.last_trigger[(site, ttype)] = t
        return task, True

    def _priority(self, site_type, component, severity, safety):
        if safety:
            return "P1"   # 13.3 硬約束
        if site_type == "global":
            return "P3"   # 3.7 標準更新確認、10.9 回報率偏低:規格明定 P3
        return MATRIX[(criticality(site_type, component), severity)]

    # ------------------------------------------------------------ 13.6 回填與 13.7 驗證
    def find(self, task_id):
        for task in self.tasks:
            if task["task_id"] == task_id:
                return task
        raise KeyError(task_id)

    def _close_key(self, task):
        for k, v in list(self.open.items()):
            if v is task:
                del self.open[k]

    def backfill(self, task_id, fields):
        """10.6 第 3 塊「回填」:只更新回填欄位,不改變任務狀態(13.6)。"""
        if self.mode == "replay":
            raise PermissionError("回放模式不寫入維護回填紀錄(3.6、13.6)")
        task = self.find(task_id)
        if task["status"] in ("closed", "voided"):
            raise ValueError("任務已結案或作廢,不能回填")
        bf = dict(task.get("backfill") or {})
        bf.update({k: v for k, v in (fields or {}).items() if v not in (None, "")})
        task["backfill"] = bf
        task["history"].append({"time": _now_iso(), "event": "回填欄位更新"})
        if task["status"] == "awaiting_backfill":
            self._verify_record(task)
        return task

    def complete(self, task_id, t, backfill=None, completed_at=None, confirmed=True):
        """10.6 第 3 塊「標記完成」:實際完成時間須確認才能送出(v7.6)。
        感測驗證類從實際完成時間起進入觀察期;紀錄驗證類立即檢查必填欄位。"""
        if self.mode == "replay":
            raise PermissionError("回放模式不寫入維護回填紀錄(3.6、13.6)")
        if not confirmed or not (completed_at or t):
            raise ValueError("實際完成時間未確認,不能送出")
        task = self.find(task_id)
        if task["status"] in ("closed", "voided", "completed"):
            raise ValueError(f"任務狀態為 {task['status']},不能標記完成")
        done = completed_at or t
        if isinstance(done, str):
            done = datetime.fromisoformat(done)
        if backfill:
            task["backfill"] = {**(task.get("backfill") or {}), **backfill}
        task["completed_at"] = done.isoformat(sep=" ")
        task["history"].append({"time": t.isoformat(sep=" "), "event": f"標記完成(實際完成時間 {task['completed_at']})"})
        if task_category(task) == "record":
            self._verify_record(task)
        else:
            obs = self.observation_hours(task)
            task["status"] = "completed"
            task["verification"] = {"result": "pending", "category": "感測驗證類",
                                    "from": task["completed_at"],
                                    "until": (done + timedelta(hours=obs)).isoformat(sep=" ") if obs else None,
                                    "observation_hours": obs,
                                    "reason": "觀察期尚未結束" if obs else "flat_hours 尚未確認,觀察期無法設定"}
            # 觀察期中任務仍未結案:鍵保留,觀察期內再次觸發時併入原任務,不另開
        return task

    def _verify_record(self, task):
        """13.7 紀錄驗證類:必填欄位齊全為 verified;缺欄位為 unverifiable 並退回待補填,不另開任務、不判 failed。"""
        need = required_fields(task)
        bf = task.get("backfill") or {}
        missing = [k for k in need if bf.get(k) in (None, "")]
        if missing:
            task["status"] = "awaiting_backfill"
            task["verification"] = {"result": "unverifiable", "category": "紀錄驗證類", "missing": missing,
                                    "reason": "缺必填回填欄位:" + "、".join(FIELD_LABEL.get(k, k) for k in missing)
                                              + ";退回待補填,補齊後重新驗證"}
        else:
            task["status"] = "closed"
            task["closed_at"] = task.get("completed_at")
            task["verification"] = {"result": "verified", "category": "紀錄驗證類", "missing": [],
                                    "reason": "必填回填欄位齊全"}
            self._close_key(task)

    def observation_hours(self, task):
        fh = self.cfg.get_or_none("flat_hours")
        if fh is None:
            return None
        return fh * 2 if "R3" in task["rules"] else fh

    def verify(self, t, check):
        """感測驗證類的觀察期判定。check(task, hour) 回傳 "triggered"、"ok" 或 None(該小時無法依原規則判定)。"""
        min_h = self.cfg.get_or_none("anomaly_ratio_min_hours")
        fh = self.cfg.get_or_none("flat_hours")
        out = []
        for task in self.tasks:
            v = task.get("verification")
            if not v or v.get("result") != "pending" or v.get("category") != "感測驗證類" or not v.get("until"):
                continue
            r = check(task, t)
            if r == "triggered":
                v["result"] = "failed"
                v["reason"] = f"觀察期間 {t:%m/%d %H:%M} 原觸發條件再次出現"
                order = ["P1", "P2", "P3", "P4"]
                task["priority"] = order[max(0, order.index(task["priority"]) - 1)]
                task["assignee_role"] = "設備工程師"
                task["assignee"] = self._role("設備故障")["assignee"]
                task["status"] = "open"
                task["last_trigger_at"] = t.isoformat(sep=" ")
                k = self.keys.get(task["task_id"])
                if k is not None and k not in self.open:
                    self.open[k] = task
                task["history"].append({"time": t.isoformat(sep=" "), "event": "驗證 failed,優先級升一級並轉設備工程師"})
                out.append((task, "failed"))
                continue
            v.setdefault("checkable", 0)
            v.setdefault("run", 0)
            v.setdefault("max_run", 0)
            if r == "ok":
                v["checkable"] += 1
                v["run"] += 1
                v["max_run"] = max(v["max_run"], v["run"])
            else:
                v["run"] = 0
            if t.isoformat(sep=" ") >= v["until"]:
                enough = min_h is not None and v["checkable"] >= min_h
                if "R3" in task["rules"] and fh is not None:
                    enough = enough and v["max_run"] >= fh + 1
                if enough:
                    v["result"] = "verified"
                    v["reason"] = f"觀察期 {v['observation_hours']} 小時已滿,有效可判定 {v['checkable']} 小時,原觸發條件未再出現"
                    task["status"] = "closed"
                    task["closed_at"] = t.isoformat(sep=" ")
                    self._close_key(task)
                else:
                    v["result"] = "unverifiable"
                    lack = f"觀察期內可依原規則判定的小時只有 {v['checkable']} 小時(下限 {min_h})"
                    if "R3" in task["rules"] and fh is not None:
                        lack += f",最長連續 {v['max_run']} 小時(R3 需 {fh + 1} 小時)"
                    v["reason"] = "缺少必要的有效讀值:" + lack
                    v["missing"] = ["感測資料"]
                    task["status"] = "closed"
                    task["closed_at"] = t.isoformat(sep=" ")
                    self._close_key(task)
                out.append((task, v["result"]))
        return out

    def dismiss(self, task_id, reason, operator, role, t=None):
        """人工結案(不需處理)(v7.6):資料管理者或場域主管;P1 只限場域主管。結果 unverifiable,不進 L1。"""
        if self.mode == "replay":
            raise PermissionError("回放模式不接受人工結案")
        task = self.find(task_id)
        if task["status"] in ("closed", "voided"):
            raise ValueError("任務已結案或作廢")
        if not reason or not operator:
            raise ValueError("須填寫原因與操作者姓名")
        if role not in ("資料管理者", "場域主管"):
            raise PermissionError("只有資料管理者或場域主管可標為不需處理")
        if task["priority"] == "P1" and role != "場域主管":
            raise PermissionError("P1 任務只能由場域主管結案")
        t = t or datetime.now()
        task["status"] = "closed"
        task["closed_at"] = t.isoformat(sep=" ")
        task["dismissed"] = {"reason": reason, "role": role, "role_note": "角色僅供展示(本版不驗證操作身分)"}
        task["operator_log"] = {"operator": operator}      # 只寫入本機操作紀錄,不出現在匯出報告
        task["verification"] = {"result": "unverifiable", "category": task_category_label(task),
                                "reason": f"人工結案不處理:{reason}", "excluded_from_l1": True}
        task["history"].append({"time": task["closed_at"], "event": f"人工結案(不需處理,{role})"})
        self._close_key(task)
        return task

    def void(self, task_id, reason, t=None):
        """資料或歸屬更正使依據失效:未結案任務作廢(3.8.4、3.8.5、3.8.7);已結案者保留並註明。"""
        task = self.find(task_id)
        t = t or datetime.now()
        if task["status"] in ("closed",):
            task.setdefault("notes", []).append(f"所依據的資料已更正({reason})")
            return task
        task["status"] = "voided"
        task["voided_reason"] = reason
        task["verification"] = {"result": "unverifiable", "reason": reason, "excluded_from_l1": True}
        task["history"].append({"time": t.isoformat(sep=" "), "event": f"作廢:{reason}"})
        self._close_key(task)
        return task

    def open_age(self, t):
        """14.3 第 9 項:所有未結案任務與已開立天數;task_overdue_days 設定後標出逾期(不改優先級)。"""
        od = self.cfg.get_or_none("task_overdue_days") if self.cfg.has("task_overdue_days") else None
        out = []
        for task in self.tasks:
            if task["status"] in ("closed", "voided"):
                continue
            days = (t - datetime.fromisoformat(task["opened_at"])).days
            v = task.get("verification") or {}
            row = {"task_id": task["task_id"], "site": task["site"], "type": task["type"], "priority": task["priority"],
                   "status": STATUS_LABEL.get(task["status"], task["status"]), "opened_days": days,
                   "category": task_category_label(task), "result": v.get("result")}
            if v.get("missing"):
                row["missing"] = [FIELD_LABEL.get(k, k) for k in v["missing"]]
            if isinstance(od, dict) and od.get(task["priority"]) is not None:
                row["overdue"] = days > od[task["priority"]]
            obs = self.observation_hours(task)
            if (task["status"] == "open" and task_category(task) == "sensor" and obs
                    and t - datetime.fromisoformat(task["last_trigger_at"]) >= timedelta(hours=obs)):
                row["hint"] = "觸發條件已一個觀察期未出現"
            out.append(row)
        return out

    def sorted_open(self):
        """13.3 同優先級排序:labor_hours_by_task 已設定時工時少者優先(P1 除外),否則觸發時間先後。"""
        hours = (self.cfg.cost_table or {}).get("labor_hours_by_task") or {}
        use = self.cfg.cost_table.get("status") != "unset" and bool(hours)

        def k(task):
            p = P_ORDER[task["priority"]]
            if use and task["priority"] != "P1":
                return (p, hours.get(task["type"], 1e9), task["opened_at"])
            return (p, 0, task["opened_at"])
        return sorted([t for t in self.tasks if t["status"] in ("open", "awaiting_backfill")], key=k)

    def counts(self):
        c = {"P1": 0, "P2": 0, "P3": 0, "P4": 0}
        for t in self.tasks:
            if t["status"] in ("open", "awaiting_backfill", "completed"):
                c[t["priority"]] += 1
        return c
