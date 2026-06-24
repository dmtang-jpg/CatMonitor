import os
import sys

# ========== 依赖检查 ==========
try:
    from ultralytics import YOLO
except ImportError:
    print("❌ 缺少 ultralytics，请安装: pip install ultralytics")
    sys.exit(1)

# ========== 摄像头配置 ==========
RTSP_URL = os.environ.get("CAT_RTSP_URL", "rtsp://admin:密码@192.168.1.105:554/cam/realmonitor?channel=1&subtype=0")
FEED_ZONE_POLY = [(150, 300), (700, 300), (700, 900), (150, 900)]

# ========== AI参数 ==========
MODEL_PATH = "yolov8n.pt"
CONF_THRESH = 0.4
TRACK_RESET_INTERVAL = 600  # 每10分钟重置跟踪器，防止ID漂移

# ========== 告警与抓拍 ==========
ALERT_COOLDOWN = 300    # 单只猫告警冷却(秒)
SNAP_COOLDOWN = 60      # 同一只猫最短抓拍间隔(秒)，避免刷屏
SNAP_SAVE_DIR = "snapshots"
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cat_visit.log")

# ========== 运行模式 ==========
VIS_DEBUG = True  # False = 后台静默无窗口
NETWORK_TIMEOUT = 3000  # RTSP读取超时(ms)
