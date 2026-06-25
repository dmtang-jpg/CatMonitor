import os
import sys

# ========== 环境变量加载（.env 支持） ==========
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # 无 python-dotenv 也可运行，仅从环境变量读取

# ========== 依赖检查 ==========
try:
    from ultralytics import YOLO
except ImportError:
    print("❌ 缺少 ultralytics，请安装: pip install ultralytics")
    sys.exit(1)

# ========== 摄像头配置 ==========
# 优先从环境变量 CAT_RTSP_URL 读取，避免密码硬编码
RTSP_URL = os.environ.get("CAT_RTSP_URL", "rtsp://admin:密码@192.168.1.105:554/cam/realmonitor?channel=1&subtype=0")
FEED_ZONE_POLY = [(150, 300), (700, 300), (700, 900), (150, 900)]

# ========== AI参数 ==========
MODEL_PATH = os.environ.get("CAT_MODEL_PATH", "yolov8n.pt")
CONF_THRESH = 0.4
TRACK_RESET_INTERVAL = 600  # 每10分钟重置跟踪器，防止ID漂移

# ========== 告警与抓拍 ==========
ALERT_COOLDOWN = 300    # 单只猫告警冷却(秒)
SNAP_COOLDOWN = 60      # 同一只猫最短抓拍间隔(秒)，避免刷屏
SNAP_SAVE_DIR = "snapshots"
SNAP_MAX_AGE_DAYS = 30   # 保留30天
SNAP_MAX_COUNT = 500     # 最多保留500张
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cat_visit.log")

# ========== 运行模式 ==========
VIS_DEBUG = os.environ.get("CAT_VIS_DEBUG", "1") == "1"  # 环境变量控制，默认开启
NETWORK_TIMEOUT = 3000  # RTSP读取超时(ms)

# ========== 通知推送（可选）==========
# 支持 PUSHPLUS / 钉钉机器人 / Bark (iOS)
# 通过 .env 文件或环境变量配置，不设则不推送
PUSH_TOKEN = os.environ.get("PUSH_TOKEN", "")
PUSH_TYPE = os.environ.get("PUSH_TYPE", "")  # pushplus / dingtalk / bark
PUSH_TITLE = os.environ.get("PUSH_TITLE", "🐱 猫猫监测")
