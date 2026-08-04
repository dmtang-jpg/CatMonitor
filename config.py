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
RTSP_URL = os.environ.get("CAT_RTSP_URL", "rtsp://admin:YOUR_PASSWORD@192.168.1.175:554/cam/realmonitor?channel=1&subtype=1")
RTSP_BACKUP_URL = os.environ.get("CAT_RTSP_BACKUP_URL", "rtsp://admin:YOUR_PASSWORD@192.168.1.107:554/cam/realmonitor?channel=1&subtype=1")
# 跳帧计数：每2帧推理1帧（减少50% CPU）
SKIP_FRAMES = int(os.environ.get("CAT_SKIP_FRAMES", "5"))
# 全画面监控（不限制投喂区坐标，任何位置检测到猫即告警）
FEED_ZONE_POLY = [(1080, 0), (2880, 0), (2880, 1620), (1080, 1620)]  # 只监控 D~H 列（A~C列排除）

# ========== AI 推理配置 ==========
# 推理服务端点：本地为空（直接用 YOLO），或指定远程 HTTP 服务
CAT_INFERENCE_URL = os.environ.get("CAT_INFERENCE_URL", "http://114.212.122.10:8000")
MODEL_PATH = os.environ.get("CAT_MODEL_PATH", "yolov8n.pt")
CONF_THRESH = 0.7
TRACK_RESET_INTERVAL = 600  # 每10分钟重置跟踪器，防止ID漂移

# ========== 告警与抓拍 ==========
ALERT_COOLDOWN = 600    # 单只猫告警冷却(秒) - 10分钟内同一位置不重复通知
SNAP_COOLDOWN = 60      # 同一只猫最短抓拍间隔(秒)，避免刷屏
SNAP_SAVE_DIR = "snapshots"
SNAP_MAX_AGE_DAYS = 30   # 保留30天
SNAP_MAX_COUNT = 500     # 最多保留500张
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cat_visit.log")

# ========== 前过滤（防误检）==========
MIN_DET_AREA = 3000       # 最小目标面积(px)，过滤小鸟（640×360帧）
MAX_STATIC_TIME = 10       # 静止目标过滤(秒)，超过此时间连续不动则视为静物
CONFIRM_FRAMES = 5         # 连续检测确认帧数，确保有足够历史判断是否静止

# ========== 运行模式 ==========
VIS_DEBUG = os.environ.get("CAT_VIS_DEBUG", "1") == "1"  # 环境变量控制，默认开启
NETWORK_TIMEOUT = 3000  # RTSP读取超时(ms)

# ========== 通知推送（可选）==========
# 支持 PUSHPLUS / 钉钉机器人 / Bark (iOS) / feishu
# 通过 .env 文件或环境变量配置，不设则不推送
PUSH_TOKEN = os.environ.get("PUSH_TOKEN", "")
PUSH_TYPE = os.environ.get("PUSH_TYPE", "")  # pushplus / dingtalk / bark / feishu
PUSH_TITLE = os.environ.get("PUSH_TITLE", "🐱 猫猫监测")
# 飞书专用（PUSH_TYPE=feishu 时生效）
PUSH_FEISHU_APP_ID = os.environ.get("PUSH_FEISHU_APP_ID", "")
PUSH_FEISHU_APP_SECRET = os.environ.get("PUSH_FEISHU_APP_SECRET", "")
PUSH_FEISHU_CHAT_ID = os.environ.get("PUSH_FEISHU_CHAT_ID", "")
