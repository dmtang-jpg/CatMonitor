# CatMonitor — 猫咪投喂区监控系统

基于 YOLOv8 + BYTETracker 的实时猫咪检测系统，通过 RTSP 摄像头识别进入投喂区域的猫，支持告警通知、抓拍存档和访问统计。

---

## ✨ 功能特性

- 🐱 **猫检测** — YOLOv8n 实时检测，COCO class 15 (cat) 专用
- 🔄 **目标跟踪** — BYTETracker 多目标跟踪，独立 ID 标识每只猫
- 🎯 **区域判定** — 可自定义多边形投喂区，进入区域才触发
- 📸 **自动抓拍** — 访问时自动保存快照，独立时间冷却（默认60秒/只）
- 📊 **统计日志** — 总访问次数、每日访问次数，JSON 持久化
- 📲 **推送通知** — 支持 PushPlus / 钉钉机器人 / Bark (iOS)
- 🛡️ **断流重连** — RTSP 断流3秒自动重连
- 🧹 **自动清理** — 过期快照 + 数量上限双重控制
- 🖥️ **可视化预览** — 可调窗口实时查看检测框
- 🔁 **死循环守护** — 致命错误 10 秒后自动重启服务

---

## 📋 系统要求

| 项目 | 最低配置 |
|------|-----------|
| Python | 3.8+ |
| 内存 | 2GB（推理建议 4GB） |
| 网络 | 低延迟局域网（RTSP摄像头） |
| GPU | 可选（无 GPU 自动用 CPU 推理） |
| OS | Linux / Windows / macOS |

---

## 🔧 安装步骤

### 1. 克隆/解压项目

```bash
# 解压到任意目录
cd CatMonitor/
```

> ⚠️ `yolov8n.pt` 模型文件可由 `config.py` 自动从 ultralytics 下载，无需额外放置。
> 如无法自动下载，可从 [Ultralytics Releases](https://github.com/ultralytics/assets/releases) 下载 `yolov8n.pt` 放到项目根目录。

### 2. 创建虚拟环境（推荐）

```bash
python3 -m venv venv
source venv/bin/activate  # Linux/macOS
# 或 Windows: venv\Scripts\activate
```

### 3. 安装依赖

```bash
pip install ultralytics opencv-python numpy requests python-dotenv
```

### 4. 配置摄像头 RTSP 地址

通过 `.env` 文件或环境变量设置：

```bash
# 复制模板
cp .env.example .env

# 编辑 .env，填写摄像头真实地址
nano .env
```

`.env` 文件内容示例：
```env
# 摄像头 RTSP 地址（必填！替换下方内容）
CAT_RTSP_URL=rtsp://admin:your_password@192.168.1.105:554/cam/realmonitor?channel=1&subtype=0

# 调试模式: 1=显示预览窗口, 0=后台静默
CAT_VIS_DEBUG=0

# 通知推送（可选）
PUSH_TYPE=pushplus
PUSH_TOKEN=your_token_here
PUSH_TITLE=🐱 猫猫监测
```

### 5. 标定投喂区域（首次运行必做）

投喂区是自定义多边形区域，猫进入该区域才会触发告警和抓拍。

```bash
python tools_get_points.py
```

操作步骤：
1. 程序打开摄像头画面，显示一帧截图
2. 按 **左上→右上→右下→左下** 顺序点击投喂区 4 个角
3. 控制台自动输出坐标配置，复制到 `config.py`

```python
# 复制输出的多边形坐标到 config.py
FEED_ZONE_POLY = [(150, 300), (700, 300), (700, 900), (150, 900)]
```

> ⚠️ 坐标基于摄像头分辨率（默认1920×1080），分辨率变化需重新标定。
> 建议点击角时多留余量，避免边缘漏检。

---

## 🚀 启动运行

### 正常模式（后台静默）

```bash
python main.py
```

### 可视化模式（带检测窗口）

```bash
# 临时启用
CAT_VIS_DEBUG=1 python main.py

# 或修改 config.py 中 VIS_DEBUG = True
```

### 后台运行（Linux）

```bash
nohup python main.py > cat_monitor.log 2>&1 &
# 查看日志
tail -f cat_monitor.log
```

### 开机自启（systemd）

创建 `/etc/systemd/system/cat-monitor.service`：

```ini
[Unit]
Description=Cat Monitor Service
After=network.target

[Service]
Type=simple
User=your_username
ExecStart=/path/to/CatMonitor/venv/bin/python /path/to/CatMonitor/main.py
WorkingDirectory=/path/to/CatMonitor
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable cat-monitor
sudo systemctl start cat-monitor
sudo systemctl status cat-monitor
```

---

## 📁 文件说明

| 文件 | 说明 |
|------|------|
| `main.py` | 主程序入口，启动监控循环 |
| `config.py` | 全局配置（RTSP地址/AI参数/告警阈值/运行模式） |
| `modules.py` | 核心模块（摄像头拉流/AI推理/告警管理/统计/推送/清理） |
| `tools_get_points.py` | 投喂区标点工具（交互式选取坐标） |
| `.env.example` | 环境变量模板 |
| `snapshots/` | 猫访问抓拍存储目录（自动创建，最多保留500张） |
| `cat_visit.log` | 运行日志（告警和抓拍记录） |
| `cat_stats.json` | 访问统计数据（JSON持久化） |

---

## ⚙️ 高级配置

### 调整告警频率

编辑 `config.py`：

```python
ALERT_COOLDOWN = 300    # 同一只猫告警冷却(秒)，默认5分钟
SNAP_COOLDOWN = 60      # 同一只猫抓拍间隔(秒)，默认1分钟
```

### 调整模型置信度

```python
CONF_THRESH = 0.4       # 检测置信度阈值（越低越灵敏，越高越严格）
```

### 调整跟踪器重置间隔

```python
TRACK_RESET_INTERVAL = 600  # 跟踪器重置间隔(秒)，防止ID漂移
```

### 快照保留策略

```python
SNAP_MAX_AGE_DAYS = 30   # 最大保留天数
SNAP_MAX_COUNT = 500     # 最大保留张数
```

### 通知推送

支持三种推送方式，选其一配置：

| 平台 | PUSH_TYPE | 说明 |
|------|-----------|------|
| PushPlus | `pushplus` | 微信推送，免费额度 |
| 钉钉机器人 | `dingtalk` | Webhook 机器人 |
| Bark (iOS) | `bark` | Apple 推送，需安装 Bark App |

---

## 🔍 输出说明

### 实时控制台

```
✅ 监控服务已启动，运行模式：后台静模
   📊 总访问: 42 次 | 今日: 3 次
🐱 [14:23:05] Cat-1 进入投喂区
📸 [14:23:05] 抓拍 Cat-1
🐱 [14:23:40] Cat-3 进入投喂区
📸 [14:23:40] 抓拍 Cat-3
```

### 日志文件 `cat_visit.log`

```
2024-01-15 14:23:05 - Cat-1 enter feeding zone
2024-01-15 14:23:40 - Cat-3 enter feeding zone
2024-01-15 15:01:12 - Cat-1 enter feeding zone
```

### 统计数据 `cat_stats.json`

```json
{
  "visits": [
    {"tid": 1, "time": 1705302185.123, "date": "2024-01-15"},
    {"tid": 3, "time": 1705302220.456, "date": "2024-01-15"}
  ],
  "daily": {
    "2024-01-15": 2
  }
}
```

---

## 🛠️ 故障排查

| 问题 | 排查步骤 |
|------|----------|
| `❌ 无法读取摄像头画面` | ① 检查 RTSP 地址 ② `ffplay rtsp://...` 能否播放 ③ 检查防火墙/端口 |
| `❌ 缺少 ultralytics` | `pip install ultralytics` |
| `⚠️ X display 不可用` | CAT_VIS_DEBUG=0 后台静默模式 |
| `⚠️ 摄像头断流` | 正常重连机制，无需处理 |
| 误检多/漏检多 | 调整 CONF_THRESH（升高减少误检） |
| 抓拍目录膨胀 | 检查 SNAP_MAX_AGE_DAYS 和 SNAP_MAX_COUNT |

---

## 🔐 安全说明

- 摄像头密码通过 `.env` 文件读取，不上传到日志
- `.env` 已在 `.gitignore` 中，不会被 git 跟踪
- RTSP 建议使用带密码的摄像头，避免未授权访问

---

## 📜 许可

内部使用，无开源许可限制。

---

## 📮 反馈

如有 bug 或改进建议，欢迎反馈。
