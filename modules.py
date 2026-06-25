import cv2
import threading
import queue
import time
import logging
import os
import numpy as np
from ultralytics import YOLO
from ultralytics.trackers import BYTETracker

# 日志初始化 — 使用脚本所在目录的绝对路径
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(SCRIPT_DIR, "cat_visit.log")
logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger(__name__)


class CameraStreamer(threading.Thread):
    """独立线程拉流，丢弃旧帧，断流自动重连，带超时防卡死"""

    def __init__(self, rtsp_url, timeout_ms):
        super().__init__(daemon=True)
        self.rtsp_url = rtsp_url
        self.timeout_ms = timeout_ms
        self.frame_queue = queue.Queue(maxsize=3)
        self.running = True

    def run(self):
        while self.running:
            cap = cv2.VideoCapture(self.rtsp_url, cv2.CAP_FFMPEG)
            cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, self.timeout_ms)
            cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, self.timeout_ms)

            while self.running and cap.isOpened():
                ret, frame = cap.read()
                if not ret:
                    break
                # 始终只保留最新一帧
                if not self.frame_queue.empty():
                    try:
                        self.frame_queue.get_nowait()
                    except queue.Empty:
                        pass
                self.frame_queue.put(frame)

            # 运行结束或断流时安全释放
            cap.release()
            if self.running:
                logger.warning("摄像头断流，3秒后重连...")
                time.sleep(3)

    def stop(self):
        self.running = False


class AIProcessor:
    """推理+跟踪，定时重置BYTETracker解决ID跳变"""

    def __init__(self, model_path, conf, track_reset_sec):
        self.model = YOLO(model_path)
        self.conf = conf
        self.track_reset_sec = track_reset_sec
        self.last_reset = time.time()
        self._new_tracker()

    def _new_tracker(self):
        """初始化 BYTETracker — 使用 SimpleNamespace 兼容新版 ultralytics API。"""
        from types import SimpleNamespace
        args = SimpleNamespace()
        args.track_thresh = 0.5
        args.track_buffer = 30
        args.match_thresh = 0.8
        args.mot20 = False
        self.tracker = BYTETracker(args)
        self.last_reset = time.time()

    def process_frame(self, frame):
        # 定时重置跟踪器
        if time.time() - self.last_reset > self.track_reset_sec:
            self._new_tracker()
            logger.info(f"跟踪器已重置 (间隔 {self.track_reset_sec}s)")

        results = self.model.predict(
            frame,
            conf=self.conf,
            classes=[15],  # COCO class 15 = cat
            verbose=False
        )
        dets = results[0].boxes  # 保持为 torch tensor（BYTETracker 所需格式）
        tracks = self.tracker.update(dets, frame)  # 返回 list[STrack] 或 Tensor
        return tracks

    def point_in_poly(self, box, poly):
        cx = int((box[0] + box[2]) / 2)
        cy = int((box[1] + box[3]) / 2)
        return cv2.pointPolygonTest(np.array(poly, np.int32), (cx, cy), False) >= 0


class AlertManager:
    """独立ID告警 + 抓拍双重冷却，杜绝重复刷屏"""

    def __init__(self, alert_cd, snap_cd):
        self.alert_cd = alert_cd
        self.snap_cd = snap_cd
        self.last_alert = dict()
        self.last_snap = dict()

    def need_alert(self, tid):
        """告警冷却：每只猫独立计算，超过冷却时间才再次告警"""
        now = time.time()
        if tid not in self.last_alert or now - self.last_alert[tid] > self.alert_cd:
            self.last_alert[tid] = now
            logger.info(f"Cat-{tid} enter feeding zone")
            return True
        return False

    def need_snapshot(self, tid):
        """抓拍冷却：独立于告警，避免刷屏"""
        now = time.time()
        if tid not in self.last_snap or now - self.last_snap[tid] > self.snap_cd:
            self.last_snap[tid] = now
            return True
        return False


class CatStats:
    """猫来访统计 — JSON 持久化，追踪每日/每周访问次数。"""

    def __init__(self, db_path="cat_stats.json"):
        self.db_path = db_path
        self.data = {"visits": [], "daily": {}}
        self._load()

    def record_visit(self, tid):
        now = time.time()
        today = time.strftime("%Y-%m-%d")
        entry = {"tid": tid, "time": now, "date": today}
        self.data.setdefault("visits", []).append(entry)
        # 按日汇总
        self.data.setdefault("daily", {})
        self.data["daily"][today] = self.data["daily"].get(today, 0) + 1
        self._save()

    def summary(self) -> str:
        today = time.strftime("%Y-%m-%d")
        total = len(self.data.get("visits", []))
        today_count = self.data.get("daily", {}).get(today, 0)
        return f"📊 总访问: {total} 次 | 今日: {today_count} 次"

    def _load(self):
        import json
        try:
            with open(self.db_path) as f:
                self.data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self.data = {"visits": [], "daily": {}}

    def _save(self):
        import json
        with open(self.db_path, "w") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)


def cleanup_snapshots(save_dir: str, max_age_days: int = 30, max_count: int = 500):
    """清理过期抓拍，控制目录大小。"""
    import glob
    now = time.time()
    files = sorted(glob.glob(os.path.join(save_dir, "*.jpg")), key=os.path.getctime)
    # 按数量清理
    while len(files) > max_count:
        os.remove(files[0])
        files.pop(0)
        logger.info(f"清理旧抓拍: {files[0]}")
    # 按时间清理
    for f in files:
        if os.path.getctime(f) < now - max_age_days * 86400:
            os.remove(f)
            logger.info(f"清理过期抓拍: {f}")


def push_notification(message: str, token: str = "", ptype: str = "",
                      title: str = "🐱 猫猫监测"):
    """发送通知推送（支持 PUSHPLUS / 钉钉机器人 / Bark）。"""
    if not token:
        return  # 未配置，静默跳过
    try:
        import requests
        if ptype == "pushplus":
            requests.post("https://www.pushplus.plus/send",
                          json={"token": token, "title": title, "content": message}, timeout=5)
            logger.info("PUSHPLUS 推送成功")
        elif ptype == "dingtalk":
            requests.post(f"https://oapi.dingtalk.com/robot/send?access_token={token}",
                          json={"msgtype": "text", "text": {"content": f"{title}\n{message}"}},
                          timeout=5)
            logger.info("钉钉推送成功")
        elif ptype == "bark":
            import urllib.parse
            requests.get(f"https://api.day.app/{token}/{urllib.parse.quote(title)}?"
                         f"body={urllib.parse.quote(message)}", timeout=5)
            logger.info("Bark 推送成功")
    except Exception as e:
        logger.warning(f"推送失败: {e}")
