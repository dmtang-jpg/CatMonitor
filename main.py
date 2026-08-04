import cv2
import time
import os
import signal
import sys
import queue
import threading
import traceback

from modules import (
    CameraStreamer, remote_inference, AIProcessor, AlertManager, CatStats, CatReID, MotionFilter,
    cleanup_snapshots, push_notification, reply_feishu, reply_feishu_image,
    reply_feishu_with_snapshot
)
from config import (
    RTSP_URL, FEED_ZONE_POLY, MODEL_PATH, CONF_THRESH,
    TRACK_RESET_INTERVAL, ALERT_COOLDOWN, SNAP_COOLDOWN,
    SNAP_SAVE_DIR, VIS_DEBUG, NETWORK_TIMEOUT,
    SNAP_MAX_AGE_DAYS, SNAP_MAX_COUNT,
    PUSH_TOKEN, PUSH_TYPE, PUSH_TITLE,
    PUSH_FEISHU_APP_ID, PUSH_FEISHU_APP_SECRET, PUSH_FEISHU_CHAT_ID,
    RTSP_BACKUP_URL, SKIP_FRAMES, CAT_INFERENCE_URL,
    MIN_DET_AREA, MAX_STATIC_TIME, CONFIRM_FRAMES,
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
    global VIS_DEBUG

    os.makedirs(SNAP_SAVE_DIR, exist_ok=True)

    # ========== 主备摄像头切换 ==========
    primary_url = RTSP_URL
    backup_url = RTSP_BACKUP_URL
    active_url = primary_url
    active_label = "PRIMARY"
    
    streamer = CameraStreamer(primary_url, NETWORK_TIMEOUT)
    streamer.start()
    
    # 确认主摄像头是否在线（等待第一帧）
    got_frame = False
    for _ in range(50):  # 5秒超时
        try:
            streamer.frame_queue.get(timeout=0.1)
            got_frame = True
            break
        except queue.Empty:
            continue
    
    if not got_frame:
        # 主摄像头失败，切备用
        streamer.stop()
        streamer.join(timeout=3)
        
        if backup_url and backup_url != primary_url:
            print(f"⚠️ 主摄像头无响应，切换至备用摄像头")
            active_url = backup_url
            active_label = "BACKUP"
            streamer = CameraStreamer(backup_url, NETWORK_TIMEOUT)
            streamer.start()
            
            for _ in range(50):
                try:
                    streamer.frame_queue.get(timeout=0.1)
                    got_frame = True
                    break
                except queue.Empty:
                    continue
        
        if not got_frame:
            print("❌ 主摄像头和备用摄像头均无法连接")
            streamer.stop()
            streamer.join(timeout=3)
            return

    # 推理模式：远程 HTTP 服务（114 服务器）或本地 YOLO
    use_remote = CAT_INFERENCE_URL and CAT_INFERENCE_URL.strip()
    if use_remote:
        print(f"🔗 远程推理: {CAT_INFERENCE_URL}")
        ai = None
    else:
        print(f"🖥️ 本地推理: {MODEL_PATH}")
        ai = AIProcessor(MODEL_PATH, CONF_THRESH, TRACK_RESET_INTERVAL)
    alert_mgr = AlertManager(ALERT_COOLDOWN, SNAP_COOLDOWN)

    stats = CatStats()
    reid = CatReID()
    motion_f = MotionFilter(MIN_DET_AREA, MAX_STATIC_TIME, CONFIRM_FRAMES)
    print(f"✅ 监控服务已启动 [{active_label}] {active_url.split('@')[0]}@... {'可视化预览' if VIS_DEBUG else '后台静默'}")
    print(f"   {stats.summary()}")
    print(f"   {reid.summary()}")
    print(f"   前过滤: area>={MIN_DET_AREA}px, static<{MAX_STATIC_TIME}s, confirm>={CONFIRM_FRAMES}frames")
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

    frame_counter = 0  # 跳帧计数

    while not _shutdown:
        try:
            # 非阻塞取帧
            try:
                frame = streamer.frame_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            # 跳帧：只处理每 SKIP_FRAMES 帧
            frame_counter += 1
            if frame_counter % SKIP_FRAMES != 0:
                continue

            # 推理：远程 HTTP 或本地
            if use_remote:
                dets = remote_inference(frame, CAT_INFERENCE_URL, CONF_THRESH)
                tracks = dets
            else:
                tracks = ai.process_frame(frame)
                if tracks is None:
                    tracks = []
                elif isinstance(tracks, np.ndarray):
                    tracks = tracks.tolist() if tracks.size > 0 else []

            # 定时清理运动过滤器历史
            if frame_counter % 60 == 0:
                motion_f.cleanup()

            for track in tracks:
                # 统一处理远程 dict 和本地 STrack
                if isinstance(track, dict):
                    bbox = [int(v) for v in track['bbox']]
                    tid = track.get('track_id', 0)
                    d_conf = track.get('conf', 0)
                    name = track.get('name', '')
                elif hasattr(track, 'tlbr'):
                    bbox = list(map(int, track.tlbr))
                    tid = track.track_id
                else:
                    bbox = [int(v) for v in track[:4]]
                    tid = int(track[4])

                cx = int((bbox[0] + bbox[2]) / 2)
                cy = int((bbox[1] + bbox[3]) / 2)

                # 多边形过滤（自动适配帧尺寸与 FEED_ZONE_POLY 的坐标空间）
                h_f, w_f = frame.shape[:2]
                poly_w = max(p[0] for p in FEED_ZONE_POLY)  # 2880
                poly_h = max(p[1] for p in FEED_ZONE_POLY)  # 1620
                scale_x = w_f / poly_w
                scale_y = h_f / poly_h
                cx_poly = int(cx / scale_x) if scale_x > 0 else cx
                cy_poly = int(cy / scale_y) if scale_y > 0 else cy
                if cv2.pointPolygonTest(np.array(FEED_ZONE_POLY, dtype=np.int32),
                                        (float(cx_poly), float(cy_poly)), False) < 0:
                    continue

                # Re-ID: 识别是哪只猫
                reid_name, reid_score = "", 0.0
                if reid and hasattr(reid, 'identify'):
                    reid_name, is_new_flag, reid_score = reid.identify(frame, bbox)
                    if is_new_flag:
                        reid_name += " (新访客)"
                else:
                    reid_name = f"Unknown-{tid}"

                # 运动过滤（排除静止轮胎、小鸟）
                mf_pass, mf_reason = motion_f.check(bbox)
                if not mf_pass:
                    # 调试日志：每秒一条
                    now = time.time()
                    if not hasattr(main_loop, '_last_mf_log') or now - main_loop._last_mf_log > 5:
                        print(f"🔇 [{time.strftime('%H:%M:%S')}] 过滤: {mf_reason} @ ({cx},{cy})")
                        main_loop._last_mf_log = now
                    continue

                # 告警和抓拍分开判断（独立冷却，基于位置而非ID）
                if alert_mgr.need_alert(cx, cy):
                    msg = f"🐱 [{time.strftime('%H:%M:%S')}] {reid_name} 进入投喂区 (yolo_conf={d_conf:.2f}, reid_conf={reid_score:.2f})"
                    print(msg)
                    stats.record_visit(tid)
                    # 飞书推送（非阻塞）
                    if PUSH_FEISHU_CHAT_ID and PUSH_FEISHU_APP_ID and PUSH_FEISHU_APP_SECRET:
                        threading.Thread(
                            target=reply_feishu,
                            args=(PUSH_FEISHU_CHAT_ID,
                                  f"🐱 检测到猫进入投喂区！\n"
                                  f"名字: {reid_name}\n"
                                  f"位置: ({cx},{cy})\n"
                                  f"时间: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                                  f"{stats.summary()}\n"
                                  f"{reid.summary()}"),
                            kwargs={"app_id": PUSH_FEISHU_APP_ID,
                                     "app_secret": PUSH_FEISHU_APP_SECRET},
                            daemon=True
                        ).start()

                if alert_mgr.need_snapshot(cx, cy):
                    # 在截图标注检测框后再保存
                    frame_anno = frame.copy()
                    cv2.rectangle(frame_anno, (bbox[0], bbox[1]), (bbox[2], bbox[3]),
                                  (0, 0, 255), 3)
                    cv2.putText(frame_anno, f"{reid_name} {reid_score:.2f}",
                                (bbox[0], bbox[1]-10), cv2.FONT_HERSHEY_SIMPLEX,
                                0.6, (0, 0, 255), 2)
                    filename = os.path.join(SNAP_SAVE_DIR, f"{reid_name.replace(' ','_')}_{int(time.time())}.jpg")
                    if not snap_queue.full():
                        snap_queue.put((filename, frame_anno.copy()))
                    # 同时推送到飞书（非阻塞）
                    if PUSH_FEISHU_CHAT_ID and PUSH_FEISHU_APP_ID and PUSH_FEISHU_APP_SECRET:
                        threading.Thread(
                            target=reply_feishu_with_snapshot,
                            args=(PUSH_FEISHU_CHAT_ID, frame_anno.copy(),
                                  f"🐱 检测到猫进入投喂区！\n"
                                  f"名字: {reid_name}\n"
                                  f"位置: ({cx},{cy})\n"
                                  f"时间: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                                  f"{stats.summary()}\n"
                                  f"{reid.summary()}"),
                            kwargs={"app_id": PUSH_FEISHU_APP_ID,
                                     "app_secret": PUSH_FEISHU_APP_SECRET},
                            daemon=True
                        ).start()
                    print(f"📸 [{time.strftime('%H:%M:%S')}] 抓拍 {reid_name}")

            # 预览窗口
            if VIS_DEBUG:
                try:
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
                except cv2.error:
                    # X display 不可用时降级静默，继续运行
                    VIS_DEBUG = False
                    print("⚠️ X display 不可用，切换为静默模式")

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
    # 限制 OpenMP 线程数，降低 CPU 占用
    os.environ.setdefault('OMP_NUM_THREADS', '2')
    os.environ.setdefault('OPENBLAS_NUM_THREADS', '2')
    os.environ.setdefault('MKL_NUM_THREADS', '2')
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
