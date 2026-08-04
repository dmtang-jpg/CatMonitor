#!/usr/bin/env python3
"""
 CatBot — 飞书摄像头监控机器人
 命令: 直播 | 截图 | 状态 | 帮助
 用 lark-oapi WebSocket 模式 (无需公网回调)
"""
import os
import sys
import json
import time
import logging
import requests as http_requests
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.event.dispatcher_handler import EventDispatcherHandler
from lark_oapi.ws.client import Client as WsClient
from lark_oapi.core.model import Config
import lark_oapi as lark

# ====== 配置 ======
FEISHU_APP_ID = os.environ.get("FEISHU_CATBOT_APP_ID", "")
FEISHU_APP_SECRET = os.environ.get("FEISHU_CATBOT_APP_SECRET", "")
STREAM_URL = os.environ.get("STREAM_URL", "http://localhost:5005/snapshot")
STREAM_PAGE = os.environ.get("STREAM_PAGE", "http://192.168.1.118:5005/")
STREAM_API = os.environ.get("STREAM_API", "http://localhost:5005/api/status")

# 白名单 open_id（为空则允许所有人）
ALLOWED_USERS = set(os.environ.get("CATBOT_ALLOW", "").split(",")) if os.environ.get("CATBOT_ALLOW") else None

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler('/tmp/catbot.log', encoding='utf-8')
    ]
)
logger = logging.getLogger(__name__)


def get_lark_client():
    """创建 Lark WebSocket 客户端（无需公网回调）"""
    config = Config(
        domain="https://open.feishu.cn",
        app_id=FEISHU_APP_ID,
        app_secret=FEISHU_APP_SECRET,
        verify=False,
        log_level=lark.LogLevel.INFO
    )
    # 使用 WebSocket 长轮询（no need for webhook）
    ws_client = WsClient(
        FEISHU_APP_ID,
        FEISHU_APP_SECRET,
        log_level=lark.LogLevel.INFO,
        domain="https://open.feishu.cn",
    )
    return ws_client


def reply_text(chat_id: str, text: str, msg_type: str = "text"):
    """回复文本消息"""
    try:
        # 用 HTTP API 发消息
        token_url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        r = http_requests.post(token_url, json={
            "app_id": FEISHU_APP_ID,
            "app_secret": FEISHU_APP_SECRET
        })
        data = r.json()
        if data.get("code") != 0:
            logger.error(f"Get token failed: {data}")
            return
        access_token = data["tenant_access_token"]

        # 发消息
        send_url = f"https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id"
        payload = {
            "receive_id": chat_id,
            "msg_type": msg_type,
            "content": json.dumps({"text": text}) if msg_type == "text" else text
        }
        r2 = http_requests.post(send_url, json=payload, headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json"
        })
        logger.info(f"Reply sent: {r2.json()}")
    except Exception as e:
        logger.error(f"Reply failed: {e}")


def reply_image(chat_id: str, img_path: str):
    """回复图片消息"""
    try:
        # 1. 获取 tenant_access_token
        token_url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        r = http_requests.post(token_url, json={
            "app_id": FEISHU_APP_ID,
            "app_secret": FEISHU_APP_SECRET
        })
        data = r.json()
        if data.get("code") != 0:
            logger.error(f"Get token failed: {data}")
            return
        access_token = data["tenant_access_token"]

        # 2. 上传图片获取 image_key
        upload_url = "https://open.feishu.cn/open-apis/im/v1/images"
        with open(img_path, "rb") as f:
            r2 = http_requests.post(upload_url,
                headers={"Authorization": f"Bearer {access_token}"},
                files={"image": ("snapshot.jpg", f, "image/jpeg")},
                data={"image_type": "message"}
            )
        upload_res = r2.json()
        logger.info(f"Upload: {upload_res}")
        if upload_res.get("code") != 0:
            reply_text(chat_id, f"图片上传失败: {upload_res.get('msg')}")
            return
        image_key = upload_res["data"]["image_key"]

        # 3. 发送图片消息
        send_url = f"https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id"
        payload = {
            "receive_id": chat_id,
            "msg_type": "image",
            "content": json.dumps({"image_key": image_key})
        }
        r3 = http_requests.post(send_url, json=payload, headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json"
        })
        logger.info(f"Image reply: {r3.json()}")
    except Exception as e:
        logger.error(f"Image reply failed: {e}")


def get_snapshot(local_path="/tmp/catbot_snapshot.jpg") -> bool:
    """从 Flask 服务截取一帧"""
    try:
        r = http_requests.get(STREAM_URL, timeout=5)
        if r.status_code == 200:
            with open(local_path, "wb") as f:
                f.write(r.content)
            return True
    except Exception as e:
        logger.error(f"Snapshot failed: {e}")
    return False


def get_status() -> str:
    """获取摄像头状态"""
    try:
        r = http_requests.get(STREAM_API, timeout=3)
        d = r.json()
        if d.get("rtsp_ok"):
            shape = d.get("frame_shape")
            res = f'{shape[1]}x{shape[0]}' if shape else '?'
            return f"✅ 在线 | 分辨率 {res} | 更新 {time.strftime('%H:%M:%S')}"
        return f"❌ 离线 | {d.get('error', 'unknown')}"
    except Exception as e:
        return f"❌ 无法连接到流服务: {e}"


def handle_command(text: str, chat_id: str, user_open_id: str):
    """处理用户命令"""
    text = text.strip().lower()
    logger.info(f"Command from {user_open_id}: {text}")

    # 白名单检查
    if ALLOWED_USERS and user_open_id not in ALLOWED_USERS:
        reply_text(chat_id, "⛔ 你没有权限使用此机器人。请联系管理员添加白名单。")
        return

    if text in ("帮助", "help", "?"):
        reply_text(chat_id,
            "🐱 CatBot 命令帮助：\n\n"
            "📺 直播 — 获取实时画面链接（浏览器打开）\n"
            "📷 截图 — 抓拍当前摄像头画面\n"
            "📊 状态 — 摄像头在线/分辨率/延迟\n"
            "❓ 帮助 — 显示此消息"
        )

    elif text in ("直播", "link", "stream"):
        reply_text(chat_id,
            f"📺 实时画面（浏览器打开）：\n"
            f"{STREAM_PAGE}\n\n"
            f"备用直链：\n"
            f"{STREAM_PAGE}stream\n\n"
            f"💡 截图回来用「截图」命令"
        )

    elif text in ("截图", "snapshot", "snap", "图"):
        if get_snapshot():
            # 同时发文本+图片
            reply_text(chat_id, f"📷 当前画面 ({time.strftime('%H:%M:%S')})")
            reply_image(chat_id, "/tmp/catbot_snapshot.jpg")
        else:
            reply_text(chat_id, "❌ 截图失败，请检查摄像头/流服务是否在线")

    elif text in ("状态", "status"):
        status_text = get_status()
        reply_text(chat_id, f"📊 {status_text}")

    elif text in ("hi", "hello", "你好", "嗨"):
        reply_text(chat_id, "喵~ 🐱 我是 CatBot，输入「帮助」查看命令")

    else:
        reply_text(chat_id, f"❓ 不明白「{text}」。发送「帮助」查看可用命令")


class MessageHandler:
    """飞书 WebSocket 消息处理器"""

    @staticmethod
    def on_message(data: P2ImMessageReceiveV1):
        """收到消息事件"""
        try:
            event_data = data.event
            message = event_data.message
            chat_id = message.chat_id
            msg_type = message.message_type

            # 只处理文本消息
            if msg_type != "text":
                return

            content = json.loads(message.content)
            text = content.get("text", "").strip()

            # 获取发送者 open_id
            sender = event_data.sender
            user_open_id = sender.open_id if sender else ""

            handle_command(text, chat_id, user_open_id)

        except Exception as e:
            logger.error(f"Handle message error: {e}", exc_info=True)


def main():
    if not FEISHU_APP_ID or not FEISHU_APP_SECRET:
        logger.error("未配置 FEISHU_CATBOT_APP_ID / FEISHU_CATBOT_APP_SECRET")
        logger.error("请设置环境变量后重试")
        sys.exit(1)

    logger.info("=== CatBot 启动 ===")
    logger.info(f"Stream URL: {STREAM_URL[:50]}...")

    # 1. 创建事件分发器
    event_dispatcher = EventDispatcherHandler.builder("", "") \
        .register_p2_im_message_receive_v1(MessageHandler.on_message) \
        .build()

    # 2. 启动 WebSocket 客户端
    ws_client = WsClient(
        FEISHU_APP_ID,
        FEISHU_APP_SECRET,
        event_handler=event_dispatcher,
        log_level=lark.LogLevel.INFO,
        domain="https://open.feishu.cn",
    )

    logger.info("CatBot 已启动，等待飞书消息...")
    logger.info("（使用 WebSocket 长轮询，无需公网回调）")
    ws_client.start()


if __name__ == "__main__":
    main()
