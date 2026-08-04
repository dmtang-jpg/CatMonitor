import cv2
import threading
import queue
import time
import logging
import os
import json
import requests
import numpy as np
from ultralytics import YOLO
from ultralytics.trackers import BYTETracker

# 飞书 API 会话
LARK_SESS = requests.Session()
LARK_SESS.headers.update({"Content-Type": "application/json"})

# 导入配置中的飞书凭据（延迟导入避免循环）
try:
    from config import PUSH_FEISHU_APP_ID, PUSH_FEISHU_APP_SECRET, PUSH_FEISHU_CHAT_ID, PUSH_TYPE
except ImportError:
    PUSH_FEISHU_APP_ID = PUSH_FEISHU_APP_SECRET = PUSH_FEISHU_CHAT_ID = ""
    PUSH_TYPE = ""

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
                # 断流提示限频（每 60 秒最多一条），避免 3 秒一次把日志写到数百 MB
                now = time.time()
                if now - getattr(self, "_last_warn_ts", 0) > 60:
                    self._last_warn_ts = now
                    logger.warning("摄像头断流，3秒后重连...")
                time.sleep(3)

    def stop(self):
        self.running = False


def remote_inference(frame, url, conf=0.4, timeout=5):
    """发送帧到远程 HTTP 服务推理+追踪，返回 detections 列表"""
    try:
        _, buf = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 60])
        files = {'file': ('frame.jpg', buf.tobytes(), 'image/jpeg')}
        r = requests.post(f"{url}/track", files=files, timeout=timeout, headers={})
        r.raise_for_status()
        data = r.json()
        results = []
        for d in data.get('tracks', []):
            if d.get('conf', 0) >= conf:
                results.append({
                    'bbox': d['bbox'],
                    'conf': d['conf'],
                    'cls': d.get('cls', 0),
                    'name': d.get('name', ''),
                    'track_id': d.get('track_id', 0)
                })
        return results
    except Exception as e:
        logger.warning(f"remote inference failed: {e}")
        return []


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
        args.track_thresh = 0.5      # 兼容性别名
        args.track_high_thresh = 0.5  # BYTETracker._split_detections
        args.track_low_thresh = 0.1   # BYTETracker._split_detections
        args.track_buffer = 30
        args.match_thresh = 0.8
        args.mot20 = False
        args.fuse_score = True      # BYTETracker.get_dists
        args.new_track_thresh = 0.5  # BYTETracker.init_track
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
        boxes = results[0].boxes
        if boxes is None or len(boxes) == 0:
            return []
        
        # Pass Boxes object directly to BYTETracker
        # BYTETracker.update() internally uses: results.conf, results.cls, results[mask]
        tracks = self.tracker.update(boxes, frame)
        # Ensure we always return a list (BYTETracker may return numpy array)
        if tracks is None:
            return []
        if hasattr(tracks, '__len__'):
            return list(tracks)
        return tracks

    def point_in_poly(self, box, poly):
        cx = int((box[0] + box[2]) / 2)
        cy = int((box[1] + box[3]) / 2)
        return cv2.pointPolygonTest(np.array(poly, np.int32), (float(cx), float(cy)), False) >= 0


class AlertManager:
    """位置告警 + 抓拍双重冷却，基于猫在画面中的位置（(cx, cy) 坐标）做短期记忆，
    即使 tracker 重置导致 ID 变化，同一位置的猫也不会重复通知。"""

    def __init__(self, alert_cd, snap_cd):
        self.alert_cd = alert_cd
        self.snap_cd = snap_cd
        # 记录 (cx, cy) → 最近一次时间
        self.last_alert_pos = {}   # 告警位置记忆
        self.last_snap_pos = {}    # 抓拍位置记忆
        self.pos_threshold = 120   # 两个位置距离 < 120px 视为同一只猫

    def _match_pos(self, cx, cy, pos_dict):
        """找 pos_dict 中距离 (cx,cy) 最近的位置 key，返回 key 或 None"""
        best_key, best_dist = None, float('inf')
        for (px, py) in pos_dict:
            dist = ((px - cx)**2 + (py - cy)**2) ** 0.5
            if dist < self.pos_threshold and dist < best_dist:
                best_key, best_dist = (px, py), dist
        return best_key

    def need_alert(self, cx, cy):
        """告警冷却：基于位置记忆，超过冷却时间才再次告警"""
        now = time.time()
        matched = self._match_pos(cx, cy, self.last_alert_pos)
        if matched is None or now - self.last_alert_pos[matched] > self.alert_cd:
            # 新位置或冷却过期 → 更新记录
            if matched is None:
                self.last_alert_pos[(cx, cy)] = now
            else:
                self.last_alert_pos[matched] = now
            logger.info(f"Cat at ({cx},{cy}) enter feeding zone")
            return True
        return False

    def need_snapshot(self, cx, cy):
        """抓拍冷却：独立于告警，避免刷屏"""
        now = time.time()
        matched = self._match_pos(cx, cy, self.last_snap_pos)
        if matched is None or now - self.last_snap_pos[matched] > self.snap_cd:
            if matched is None:
                self.last_snap_pos[(cx, cy)] = now
            else:
                self.last_snap_pos[matched] = now
            return True
        return False


class CatReID:
    """猫外观特征识别（Re-ID）— CNN特征提取 + 已知猫特征库比对"""

    DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cat_reid")
    FEATURES_DB = os.path.join(DB_DIR, "features.json")

    def __init__(self, model="resnet18"):
        self.known = {}    # {name: [feat1, feat2, ...]}  多次特征取平均
        self.dim = 512
        self.model_name = model
        self.model, self.preprocess = self._load_model(model)
        self._load_db()

    def _load_model(self, name):
        import torch
        from torchvision import models, transforms
        from PIL import Image
        if name == "resnet18":
            resnet = models.resnet18(weights=models.ResNet18_Weights.IMAGENET1K_V1)
            model = torch.nn.Sequential(*list(resnet.children())[:-1])
        else:
            raise ValueError(f"不支持的模型: {name}")
        model.eval()
        preprocess = transforms.Compose([
            transforms.Resize((224, 224)),
            transforms.ToTensor(),
            transforms.Normalize(mean=[0.485, 0.456, 0.406],
                                  std=[0.229, 0.224, 0.225]),
        ])
        return model, preprocess

    def extract(self, frame, bbox):
        """从 frame 里裁切 bbox 区域的特征向量"""
        import torch, cv2
        from PIL import Image
        x1, y1, x2, y2 = bbox
        h, w = frame.shape[:2]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        img_rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        pil = Image.fromarray(img_rgb)
        tensor = self.preprocess(pil).unsqueeze(0)
        with torch.no_grad():
            feat = self.model(tensor)
        return feat.squeeze().numpy()

    def _cosine_sim(self, a, b):
        """余弦相似度 [-1, 1]"""
        return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))

    def identify(self, frame, bbox, threshold=0.65):
        """识别一只猫：返回 (name, is_new, confidence)
        - name: 已知名 或 "Unknown-N"
        - is_new: 是否是新出现的猫（之前从未见过）
        - confidence: 匹配度最高分"""
        feat = self.extract(frame, bbox)
        if feat is None:
            return ("", True, 0.0)

        if not self.known:
            # 第一只猫：自动注册为 "Cat-A"
            name = self._next_default_name()
            self.register(name, feat)
            return (name, True, 1.0)

        # 和每个已知猫计算最大相似度
        best_name, best_score = None, -1
        for name, feat_list in self.known.items():
            # 取该猫所有特征的平均
            avg = np.mean(feat_list, axis=0)
            sim = self._cosine_sim(feat, avg)
            if sim > best_score:
                best_name, best_score = name, sim

        if best_score >= threshold:
            # 匹配成功：追加特征（最多保留 20 个）
            if len(self.known[best_name]) < 20:
                self.known[best_name].append(feat.tolist())
                self._save_db()
            return (best_name, False, best_score)
        else:
            # 未匹配：新猫
            name = self._next_default_name()
            self.register(name, feat)
            return (name, True, best_score)

    def register(self, name, feature_or_bbox=None, frame=None):
        """注册一只新猫"""
        if isinstance(feature_or_bbox, np.ndarray):
            feat = feature_or_bbox
        elif feature_or_bbox is not None and frame is not None:
            feat = self.extract(frame, feature_or_bbox)
            if feat is None:
                return
        else:
            return
        self.known[name] = [feat.tolist()]
        self._save_db()

    def _next_default_name(self):
        """自动分配默认名 Cat-A, Cat-B, ..."""
        import string
        existing = set(self.known.keys())
        for c in string.ascii_uppercase:
            if f"Cat-{c}" not in existing:
                return f"Cat-{c}"
        return f"Cat-X{len(self.known)}"

    def _load_db(self):
        """从文件加载已知猫特征"""
        import json
        try:
            with open(self.FEATURES_DB) as f:
                data = json.load(f)
                self.known = data.get("known", {})
        except (FileNotFoundError, json.JSONDecodeError):
            self.known = {}

    def _save_db(self):
        """持久化到文件"""
        import json
        os.makedirs(self.DB_DIR, exist_ok=True)
        with open(self.FEATURES_DB, "w") as f:
            json.dump({"known": self.known}, f, ensure_ascii=False, indent=2)

    def summary(self):
        names = sorted(self.known.keys())
        return f"已知猫咪: {', '.join(names)} ({len(names)}只)"


class MotionFilter:
    """运动过滤：排除静止物（轮胎）和小物体（鸟）"""

    def __init__(self, min_area=3000, max_static=30, confirm_frames=3):
        self.min_area = min_area        # 最小像素面积（640×360帧）
        self.max_static = max_static    # 同一位置最长静止秒数
        self.confirm_frames = confirm_frames  # 确认帧数
        self._history = {}  # {pos_key: {'first': t, 'last': t, 'bbox_sum': [x1,y1,x2,y2], 'count': n}}

    def _pos_key(self, cx, cy):
        """离散化位置（容忍 15px 抖动）"""
        return (int(cx / 15), int(cy / 15))

    def check(self, bbox, now=None):
        """
        检查检测是否有效
        Returns: (pass: bool, reason: str)
        """
        if now is None:
            now = time.time()

        # 1) 尺寸过滤
        area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
        if area < self.min_area:
            return False, f"too_small({area}px)"

        cx = (bbox[0] + bbox[2]) / 2
        cy = (bbox[1] + bbox[3]) / 2
        key = self._pos_key(cx, cy)

        # 2) 更新历史
        if key in self._history:
            h = self._history[key]
            h['last'] = now
            h['count'] += 1
            # 累计 bbox 用于检测位移
            h['bbox_sum'] = [h['bbox_sum'][i] + bbox[i] for i in range(4)]
        else:
            self._history[key] = {
                'first': now, 'last': now, 'count': 1,
                'bbox_sum': list(bbox)
            }

        # 3) 帧数确认（防飞鸟一闪而过）
        if self._history[key]['count'] < self.confirm_frames:
            return False, f"unconfirmed({self._history[key]['count']}/{self.confirm_frames})"

        # 4) 运动过滤 — 计算最近 N 帧的平均位置变化
        h = self._history[key]
        avg_bbox = [s / h['count'] for s in h['bbox_sum']]
        avg_cx = (avg_bbox[0] + avg_bbox[2]) / 2
        avg_cy = (avg_bbox[1] + avg_bbox[3]) / 2
        dx = abs(cx - avg_cx)
        dy = abs(cy - avg_cy)
        elapsed = now - h['first']

        if elapsed > 5 and (dx + dy) < 5:
            return False, f"static({elapsed:.0f}s, d={dx+dy:.0f}px)"

        return True, f"ok(a={area}, c={h['count']}, t={elapsed:.0f}s)"

    def cleanup(self, max_age=300):
        """清理过期记录（默认 5 分钟无更新的清除）"""
        now = time.time()
        stale = [k for k, h in self._history.items() if now - h['last'] > max_age]
        for k in stale:
            del self._history[k]


class CatStats:
    """猫来访统计 — JSON 持久化，追踪每日/每周访问次数。"""

    def __init__(self, db_path=None):
        if db_path is None:
            db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cat_stats.json")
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
        deleted = files.pop(0)
        try:
            os.remove(deleted)
            logger.info(f"清理旧抓拍: {deleted}")
        except OSError as e:
            logger.warning(f"清理失败 {deleted}: {e}")
    # 按时间清理
    for f in files:
        try:
            if os.path.getctime(f) < now - max_age_days * 86400:
                os.remove(f)
                logger.info(f"清理过期抓拍: {f}")
        except OSError as e:
            logger.warning(f"清理失败 {f}: {e}")


def get_feishu_token(app_id: str, app_secret: str) -> str:
    """获取飞书 tenant_access_token"""
    r = LARK_SESS.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": app_id, "app_secret": app_secret},
        timeout=5
    ).json()
    return r.get("tenant_access_token", "")


def reply_feishu(chat_id: str, text: str,
                 app_id: str = "", app_secret: str = ""):
    """飞书机器人回复文本消息"""
    if not app_id:
        app_id = PUSH_FEISHU_APP_ID
    if not app_secret:
        app_secret = PUSH_FEISHU_APP_SECRET
    if not chat_id or not app_id or not app_secret:
        logger.error(f"飞书回复缺少参数: chat_id={chat_id}, app_id={app_id}")
        return False
    token = get_feishu_token(app_id, app_secret)
    if not token:
        return False
    r = LARK_SESS.post(
        "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
        json={"receive_id": chat_id, "msg_type": "text",
              "content": json.dumps({"text": text})},
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
        timeout=5
    )
    return r.ok and r.json().get("code") == 0


def reply_feishu_with_snapshot(chat_id: str, frame, text: str,
                                app_id: str = "", app_secret: str = ""):
    """飞书机器人回复：抓拍帧 → 上传图片 → 发文字+图片消息"""
    import cv2
    import tempfile
    
    if not app_id:
        app_id = PUSH_FEISHU_APP_ID
    if not app_secret:
        app_secret = PUSH_FEISHU_APP_SECRET
    token = get_feishu_token(app_id, app_secret)
    if not token:
        return False
    
    # 保存临时文件（压缩到 1080p, JPEG q=70）
    tmp_path = tempfile.mktemp(suffix=".jpg")
    h, w = frame.shape[:2]
    if w > 1920:
        scale = 1920 / w
        frame = cv2.resize(frame, (1920, int(h * scale)))
    cv2.imwrite(tmp_path, frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
    
    try:
        # 上传图片（用独立 Session 避免全局 Content-Type 干扰）
        with open(tmp_path, "rb") as f:
            upload = requests.post(
                "https://open.feishu.cn/open-apis/im/v1/images",
                headers={"Authorization": f"Bearer {token}"},
                files={"image": ("snapshot.jpg", f, "image/jpeg")},
                data={"image_type": "message"}, timeout=10
            ).json()
        if upload.get("code") != 0:
            logger.error(f"图片上传失败: {upload}")
            return False
        image_key = upload["data"]["image_key"]
        
        # 发文字
        r1 = LARK_SESS.post(
            "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
            json={"receive_id": chat_id, "msg_type": "text",
                  "content": json.dumps({"text": text})},
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"}, timeout=5
        )
        ok_text = r1.ok and r1.json().get("code") == 0
        
        # 发图片
        r2 = LARK_SESS.post(
            "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
            json={"receive_id": chat_id, "msg_type": "image",
                  "content": json.dumps({"image_key": image_key})},
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"}, timeout=5
        )
        ok_img = r2.ok and r2.json().get("code") == 0
        
        logger.info(f"飞书推送: text={ok_text} img={ok_img}")
        return ok_text and ok_img
    except Exception as e:
        logger.error(f"reply_feishu_with_snapshot 异常: {e}")
        return False
    finally:
        # 清理临时文件
        try: os.remove(tmp_path)
        except: pass


def reply_feishu_image(chat_id: str, jpeg_path: str,
                       app_id: str = "", app_secret: str = ""):
    """飞书机器人回复图片消息"""
    if not app_id:
        app_id = PUSH_FEISHU_APP_ID
    if not app_secret:
        app_secret = PUSH_FEISHU_APP_SECRET
    token = get_feishu_token(app_id, app_secret)
    if not token:
        return False
    with open(jpeg_path, "rb") as f:
        upload = requests.post(
            "https://open.feishu.cn/open-apis/im/v1/images",
            headers={"Authorization": f"Bearer {token}"},
            files={"image": ("snap.jpg", f, "image/jpeg")},
            data={"image_type": "message"}, timeout=10
        ).json()
    if upload.get("code") != 0:
        logger.error(f"飞书图片上传失败: {upload}")
        return False
    image_key = upload["data"]["image_key"]
    r = LARK_SESS.post(
        "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
        json={"receive_id": chat_id, "msg_type": "image",
              "content": json.dumps({"image_key": image_key})},
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"}, timeout=5
    )
    return r.ok and r.json().get("code") == 0


def push_notification(message: str, token: str = "", ptype: str = "",
                      title: str = "🐱 猫猫监测"):
    """发送通知推送（支持 pushplus / dingtalk / bark / feishu）"""
    if ptype == "feishu" or (ptype == "" and PUSH_TYPE == "feishu"):
        # 飞书模式：PUSH_TOKEN=chat_id, PUSH_FEISHU_APP_ID=app_id
        chat = token or PUSH_FEISHU_CHAT_ID
        if reply_feishu(chat, message):
            logger.info("飞书推送成功")
        else:
            logger.warning("飞书推送失败")
        return
    if not token:
        return
    try:
        if ptype == "pushplus":
            r = requests.post("https://www.pushplus.plus/send",
                json={"token": token, "title": title, "content": message}, timeout=5)
            logger.info("PUSHPLUS " + ("ok" if r.ok else f"fail {r.status_code}"))
        elif ptype == "dingtalk":
            r = requests.post(
                "https://oapi.dingtalk.com/robot/send?access_token=" + token,
                json={"msgtype": "text", "text": {"content": f"{title}\n{message}"}},
                timeout=5)
            logger.info("钉钉 " + ("ok" if r.ok else f"fail {r.status_code}"))
        elif ptype == "bark":
            import urllib.parse
            r = requests.get(
                f"https://api.day.app/{token}/{urllib.parse.quote(title)}?"
                f"body={urllib.parse.quote(message)}", timeout=5)
            logger.info("Bark " + ("ok" if r.ok else f"fail {r.status_code}"))
        elif ptype == "feishu" or (not ptype and PUSH_TYPE == "feishu"):
            chat = token or PUSH_FEISHU_CHAT_ID
            reply_feishu(chat, message)
    except Exception as e:
        logger.warning(f"推送失败: {e}")
