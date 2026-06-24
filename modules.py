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
