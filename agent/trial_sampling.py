"""暫存邀請上傳產生的採樣工單，供展示回填。"""
from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from .river import rpi
from .workorders import RECORD_FIELDS, TaskManager

SAMPLING_TYPE = "附帶採樣"
FIELDS = RECORD_FIELDS[SAMPLING_TYPE]
SESSION_LIMIT = 32
SESSION_SECONDS = 3600


class TrialSampling:
    def __init__(self):
        self.sessions = {}
        self.lock = Lock()

    def _prune(self, now):
        expired = [key for key, (expires, _, _) in self.sessions.items() if expires <= now]
        for key in expired:
            del self.sessions[key]

    def start(self, tasks, result):
        eligible = [task for task in tasks.tasks
                    if task["type"] == SAMPLING_TYPE and task["status"] == "open"
                    and task["site"] == result["site"]]
        if not eligible:
            return None
        # 以獨立的任務管理器進行回填，不修改回放任務。
        trial = TaskManager(tasks.cfg)
        trial.tasks = deepcopy(eligible)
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
            self.sessions[key] = (now + SESSION_SECONDS, trial, do_by_hour)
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
            self._prune(monotonic())
            if session not in self.sessions:
                raise KeyError("回填工作階段已失效，請重新匯入資料")
            _, tasks, do_by_hour = self.sessions[session]
            try:
                task = tasks.backfill(task_id, fields)
            except KeyError:
                raise KeyError("找不到這筆可回填的附帶採樣工單") from None
            task["history"] = task["history"][-1:]
            hour = sample.replace(minute=0).isoformat(sep=" ", timespec="minutes")
            do, quality = do_by_hour.get(hour, (None, "沒有該小時的現場資料"))
            index = rpi(do, fields["BOD5"], fields["SS"], fields["NH3N"],
                        note="（單次採樣值，非長期平均）")
            return {"task_id": task_id, "fields": task["backfill"].copy(),
                    "rpi": index, "do_hour": hour, "do_value": do, "do_quality": quality,
                    "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
