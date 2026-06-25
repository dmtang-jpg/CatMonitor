import cv2
import time
import os
import signal
import sys
import queue
import threading
import traceback

from modules import (
    CameraStreamer, AIProcessor, AlertManager, CatStats, cleanup_snapshots, push_notification
)
from config import (
    RTSP_URL, FEED_ZONE_POLY, MODEL_PATH, CONF_THRESH,
    TRACK_RESET_INTERVAL, ALERT_COOLDOWN, SNAP_COOLDOWN,
    SNAP_SAVE_DIR, VIS_DEBUG, NETWORK_TIMEOUT,
    SNAP_MAX_AGE_DAYS, SNAP_MAX_COUNT,
    PUSH_TOKEN, PUSH_TYPE, PUSH_TITLE,
)
import numpy as np

# 优雅退出标志
_shutdown = False


def _signal_handler(sig, frame):
    global _shutdown
    print("\n🛑 收到退出信号，正在关闭...")
    _shutdown = True


signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)


def main_loop():
    global _shutdown

    os.makedirs(SNAP_SAVE_DIR, exist_ok=True)

    streamer = CameraStreamer(RTSP_URL, NETWORK_TIMEOUT)
    streamer.start()

    ai = AIProcessor(MODEL_PATH, CONF_THRESH, TRACK_RESET_INTERVAL)
    alert_mgr = AlertManager(ALERT_COOLDOWN, SNAP_COOLDOWN)

    stats = CatStats()
    print(f"✅ 监控服务已启动，运行模式：{'可视化预览' if VIS_DEBUG else '后台静默'}")
    print(f"   {stats.summary()}")
    # 启动时清理过期抓拍
    cleanup_snapshots(SNAP_SAVE_DIR, SNAP_MAX_AGE_DAYS, SNAP_MAX_COUNT)

    # 异步抓拍线程（避免 imwrite 阻塞推理循环）
    snap_queue = queue.Queue(maxsize=10)

    def snap_writer():
        while not _shutdown:
            try:
                filename, frame_data = snap_queue.get(timeout=0.5)
                cv2.imwrite(filename, frame_data)
            except queue.Empty:
                continue
            except Exception as e:
                print(f"⚠️ 抓拍写入失败: {e}")

    writer_thread = threading.Thread(target=snap_writer, daemon=True)
    writer_thread.start()

    while not _shutdown:
        try:
            # 非阻塞取帧
            try:
                frame = streamer.frame_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            tracks = ai.process_frame(frame)

            for track in tracks:
                # BYTETracker 返回 STrack 对象或 tensor，统一提取
                if hasattr(track, 'tlbr'):
                    # STrack 对象 (ultralytics >= 8.3)
                    bbox = list(map(int, track.tlbr))
                    tid = track.track_id
                else:
                    # Tensor / ndarray (旧版)
                    bbox = [int(v) for v in track[:4]]
                    tid = int(track[4])

                if not ai.point_in_poly(bbox, FEED_ZONE_POLY):
                    continue

                # 告警和抓拍分开判断（独立冷却）
                if alert_mgr.need_alert(tid):
                    msg = f"🐱 [{time.strftime('%H:%M:%S')}] Cat-{tid} 进入投喂区"
                    print(msg)
                    stats.record_visit(tid)
                    push_notification(f"Cat-{tid} 进入投喂区\n时间: {time.strftime('%H:%M:%S')}",
                                      PUSH_TOKEN, PUSH_TYPE, PUSH_TITLE)

                if alert_mgr.need_snapshot(tid):
                    filename = os.path.join(SNAP_SAVE_DIR, f"cat_{tid}_{int(time.time())}.jpg")
                    if not snap_queue.full():
                        snap_queue.put((filename, frame.copy()))
                    print(f"📸 [{time.strftime('%H:%M:%S')}] 抓拍 Cat-{tid}")

            # 预览窗口
            if VIS_DEBUG:
                display = frame.copy()
                cv2.polylines(
                    display,
                    [np.array(FEED_ZONE_POLY, np.int32)],
                    isClosed=True,
                    color=(0, 0, 255),
                    thickness=2
                )
                cv2.imshow("Cat Monitor", display)

                # 检测窗口关闭或按 q
                key = cv2.waitKey(1) & 0xFF
                if key == ord('q') or cv2.getWindowProperty("Cat Monitor", cv2.WND_PROP_VISIBLE) < 1:
                    _shutdown = True
                    break

        except Exception as err:
            print(f"⚠️ 运行异常: {err}, 5秒后自动重启循环")
            time.sleep(5)

    # 清理
    streamer.stop()
    streamer.join(timeout=5)
    if VIS_DEBUG:
        cv2.destroyAllWindows()
    print("✅ 监控服务已停止")


if __name__ == "__main__":
    # 外层死循环：保证程序彻底崩溃后自动拉起
    while not _shutdown:
        try:
            main_loop()
            if _shutdown:
                break
        except Exception as e:
            traceback.print_exc()
            print(f"💀 致命错误: {e}, 10秒后重启服务...")
            time.sleep(10)
