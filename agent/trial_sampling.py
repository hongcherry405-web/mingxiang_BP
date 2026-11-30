"""暫存邀請上傳產生的工單與控制類決策，供展示回填。"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from math import isfinite
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from .engine import ADVISED_OUTCOME, REPORT_FIELDS, Agent
from .river import rpi
from .workorders import FIELD_LABEL, RECORD_FIELDS, STATUS_LABEL, TaskManager, required_fields

SAMPLING_TYPE = "附帶採樣"
FIELDS = RECORD_FIELDS[SAMPLING_TYPE]
SESSION_LIMIT = 8
TAIPEI = timezone(timedelta(hours=8))
MAINTENANCE_FIELDS = {
    "device_id": FIELD_LABEL["device_id"], "clean_before": "清潔前讀值", "clean_after": "清潔後讀值",
    "calibration_before": "校正前讀值", "calibration_after": "校正後讀值",
    "reference_reading": "參考儀器讀值", "parts_replaced": "是否更換零件",
    "skipped_reason": "未執行或未取得讀值的原因",
}
SESSION_SECONDS = 3600


class TrialSampling:
    def __init__(self):
        self.sessions = {}
        self.lock = Lock()

    def _prune(self, now):
        expired = [key for key, (expires, _, _, _) in self.sessions.items() if expires <= now]
        for key in expired:
            del self.sessions[key]

    def start(self, run, result):
        eligible = [task for task in run.tasks.tasks
                    if task["status"] not in ("closed", "voided") and task["site"] == result["site"]]
        controls = [decision for decision in run.decisions if decision["site"] == result["site"]
                    and decision["kind"] == "control" and decision["status"] != "voided"]
        if not (eligible or controls):
            return None
        # 使用獨立記憶體，展示回填不改寫正式或回放資料。
        trial = TaskManager(run.cfg)
        trial.tasks = deepcopy(eligible)
        reports = Agent(run.cfg, data={}, mode="replay", external=run.ext, standards=run.standards)
        reports.decisions = deepcopy(controls)
        # 沿用分析當下已判定的 DO 品質。只暫存採樣配對所需欄位。
        do_by_hour = {
            hour: (row["raw"] if row["q"] == "有效" else None, row["q"])
            for hour, row in zip(result["hours"], result["river"] or []) if row is not None
        }
        key = token_urlsafe(32)
        with self.lock:
            now = monotonic()
            self._prune(now)
            if len(self.sessions) >= SESSION_LIMIT:
                del self.sessions[next(iter(self.sessions))]
            self.sessions[key] = (now + SESSION_SECONDS, trial, do_by_hour, reports)
        return key

    def save(self, body):
        session, task_id, values = (body.get(key) for key in ("session", "task_id", "fields"))
        if (not isinstance(session, str) or len(session) != 43
                or not isinstance(task_id, str)
                or not isinstance(values, dict) or set(values) != set(FIELDS)):
            raise ValueError("請填妥採樣時間及三項數值")
        sampled_at = values[FIELDS[0]]
        if not isinstance(sampled_at, str) or len(sampled_at) != 16:
            raise ValueError("採樣時間格式不正確")
        try:
            sample = datetime.strptime(sampled_at, "%Y-%m-%dT%H:%M")
        except ValueError:
            raise ValueError("採樣時間格式不正確") from None
        fields = {"sampled_at": sample.isoformat(timespec="minutes")}
        for field in FIELDS[1:]:
            value = values[field]
            if type(value) not in (float, int) or value < 0 or not isfinite(value):
                raise ValueError("採樣數值須為非負的有限數值")
            fields[field] = value
        with self.lock:
            _, tasks, do_by_hour, _ = self._session(session)
            try:
                if tasks.find(task_id)["type"] != SAMPLING_TYPE:
                    raise KeyError(task_id)
                task = tasks.backfill(task_id, fields)
            except KeyError:
                raise KeyError("找不到這筆可回填的附帶採樣工單") from None
            task["history"] = task["history"][-1:]
            hour = sample.replace(minute=0).isoformat(sep=" ", timespec="minutes")
            do, quality = do_by_hour.get(hour, (None, "沒有該小時的現場資料"))
            index = rpi(do, fields["BOD5"], fields["SS"], fields["NH3N"],
                        note="（單次採樣值，非長期平均）")
            return {"task_id": task_id, "fields": {k: task["backfill"][k] for k in FIELDS},
                    "status": task["status"], "status_label": STATUS_LABEL.get(task["status"], "已結案"),
                    "verification": task.get("verification"),
                    "rpi": index, "do_hour": hour, "do_value": do, "do_quality": quality,
                    "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def _session(self, key):
        self._prune(monotonic())
        if not isinstance(key, str) or key not in self.sessions:
            raise KeyError("回填工作階段已失效，請重新匯入資料")
        return self.sessions[key]

    def save_task(self, body):
        task_id = body.get("task_id")
        values = body.get("fields")
        if not isinstance(task_id, str) or not isinstance(values, dict):
            raise ValueError("工單回填格式不正確")
        with self.lock:
            _, tasks, _, _ = self._session(body.get("session"))
            try:
                task = tasks.find(task_id)
            except KeyError:
                raise KeyError("找不到這筆可回填的工單") from None
            allowed = set(required_fields(task)) | MAINTENANCE_FIELDS.keys()
            if task["type"] == "標準更新確認":
                allowed.add("reconfig_record")
            # 採樣數值必須走專用驗證與 RPI 計算。
            if task["type"] == SAMPLING_TYPE:
                allowed = allowed - set(FIELDS)
            if set(values) - allowed:
                raise ValueError("含有不支援的回填欄位")
            fields = clean_text(values)
            for name in ("maintained_at", "measured_at", "confirmed_at"):
                if name in fields:
                    fields[name] = local_timestamp(fields[name]).isoformat(timespec="minutes")
            if "confirm_date" in fields:
                fields["confirm_date"] = datetime.strptime(fields["confirm_date"], "%Y-%m-%d").date().isoformat()
            op = body.get("op")
            if op == "complete":
                now = datetime.now(TAIPEI).replace(tzinfo=None)
                done = local_timestamp(body.get("completed_at"))
                if done > now or body.get("confirmed") is not True:
                    raise ValueError("請確認實際完成時間，時間不得晚於現在")
                task = tasks.complete(task_id, now, fields, completed_at=done)
            elif op == "backfill":
                if not fields:
                    raise ValueError("請至少填寫一項")
                task = tasks.backfill(task_id, fields)
            else:
                raise ValueError("不支援的工單操作")
            task["history"] = task["history"][-1:]
            return {"task_id": task_id, "fields": {k: v for k, v in task["backfill"].items()
                                                  if k not in FIELDS} if task.get("backfill") else {},
                    "status": task["status"], "status_label": STATUS_LABEL.get(task["status"], "已結案"),
                    "verification": task.get("verification")}

    def save_report(self, body):
        decision_id = body.get("decision_id")
        values = body.get("fields")
        if not isinstance(decision_id, str) or not isinstance(values, dict) or values.keys() - set(REPORT_FIELDS):
            raise ValueError("執行回報格式不正確")
        fields = clean_text(values)
        outcome = fields.get("as_advised")
        if not fields.get("executor") or outcome not in ADVISED_OUTCOME:
            raise ValueError("請填寫回報人並選擇執行結果")
        now = datetime.now(TAIPEI).replace(tzinfo=None)
        if outcome != "未執行":
            if body.get("confirmed") is not True or not fields.get("action_taken"):
                raise ValueError("請確認實際執行時間並填寫執行內容")
            fields["executed_at"] = local_timestamp(fields.get("executed_at")).isoformat(timespec="minutes")
        with self.lock:
            _, _, _, reports = self._session(body.get("session"))
            decision = next((d for d in reports.decisions if d["decision_id"] == decision_id), None)
            if decision is None:
                raise KeyError("找不到這筆可回報的控制類決策")
            if decision["execution_report"].get("reported"):
                raise ValueError("這筆決策已完成試用回報")
            result = reports.report(decision_id, fields, now=now, demonstration=True)
            if not result["accepted"]:
                raise ValueError(result.get("note") or f"回報未通過規則 {result.get('failed_rules', [])}")
            report = decision["execution_report"]
            return {**result, "report": {key: report.get(key) for key in ("as_advised", "reported_at", "late_report")}}


def clean_text(fields):
    if any(not isinstance(value, str) or len(value) > 300 for value in fields.values()):
        raise ValueError("每個欄位須為不超過 300 字的文字")
    return {key: value.strip() for key, value in fields.items() if value.strip()}


def local_timestamp(value):
    if not isinstance(value, str) or len(value) != 16:
        raise ValueError("請填寫有效的台灣日期與時間")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M")
