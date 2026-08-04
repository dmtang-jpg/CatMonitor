#!/usr/bin/env python3
"""
 轻量 Flask 视频流代理
 把 RTSP 流转成 MJPEG HTTP 流，方便浏览器直接看
 同时提供：
   /stream   — MJPEG 实时流
   /snapshot — 单帧 JPEG
   /         — 状态页
"""
import os
import time
import threading
import cv2
from flask import Flask, Response, send_file, jsonify, render_template_string

# 配置
RTSP_URL = os.environ.get('CAT_RTSP_URL',
    'rtsp://admin:YOUR_PASSWORD@192.168.1.107:554/cam/realmonitor?channel=1&subtype=0')
HTTP_PORT = int(os.environ.get('STREAM_PORT', 5005))
HTTP_HOST = '0.0.0.0'  # 监听所有接口（方便外部访问）

app = Flask(__name__)

# 全局帧缓冲 + 锁
frame_lock = threading.Lock()
latest_frame = None
frame_timestamp = 0
stream_ok = False
stream_err = None

# 背景拉流线程
def grab_frames():
    global latest_frame, frame_timestamp, stream_ok, stream_err
    cap = None
    while True:
        cap = cv2.VideoCapture(RTSP_URL)
        if not cap.isOpened():
            # 脱敏：状态接口里不暴露 RTSP 账号密码
            stream_err = 'Cannot open RTSP: ' + (RTSP_URL.split('@')[-1] if '@' in RTSP_URL else RTSP_URL)
            print(f'❌ {stream_err}，5秒后重试...')
            time.sleep(5)
            continue
        print(f'✅ RTSP stream opened')
        stream_ok = True
        break

    while True:
        try:
            ret, frame = cap.read()
            if not ret:
                stream_err = 'Frame read failed'
                time.sleep(1)
                # 尝试重连
                cap.release()
                cap = cv2.VideoCapture(RTSP_URL)
                continue
            with frame_lock:
                latest_frame = frame
                frame_timestamp = time.time()
        except Exception as e:
            stream_err = str(e)
            time.sleep(1)


@app.route('/')
def index():
    html = '''
    <!doctype html>
    <html lang="zh">
    <head>
        <meta charset="utf-8">
        <title>🐱 Cat Monitor 实时画面</title>
        <style>
            body { margin:0; background:#1a1a1a; color:#eee; font-family:sans-serif; display:flex; flex-direction:column; align-items:center; height:100vh; }
            h1 { margin: 12px; font-size: 18px; }
            .container { flex:1; display:flex; align-items:center; justify-content:center; width:100%; overflow:hidden; }
            img { max-width:100%; max-height:calc(100vh - 100px); object-fit:contain; }
            .info { padding:6px; font-size:12px; color:#999; }
        </style>
    </head>
    <body>
        <h1>🐱 Cat Monitor — {{ status }}</h1>
        <div class="container">
            <img id="stream" src="/stream" alt="RTSP stream" />
        </div>
        <div class="info">
            RTSP: {{ url }}
            <br>FPS: ~10 | 分辨率: {{ shape or 'unknown' }}
            <br>更新时间: <span id="ts">-</span>
        </div>
        <script>
            // reload image every 3s just in case
            setInterval(() => {
                const img = document.getElementById('stream');
                if (img.naturalWidth === 0) location.reload();
                document.getElementById('ts').textContent = new Date().toLocaleString();
            }, 3000);
        </script>
    </body>
    </html>
    '''
    # 获取一帧获取形状
    shape = None
    with frame_lock:
        if latest_frame is not None:
            shape = f'{latest_frame.shape[1]}x{latest_frame.shape[0]}'
    return render_template_string(html,
        status='在线' if stream_ok else '连接中',
        url=RTSP_URL.split('@')[-1] if '@' in RTSP_URL else RTSP_URL,
        shape=shape
    )


@app.route('/stream')
def stream_mjpeg():
    """ MJPEG 流 — 浏览器可以直接 <img src='/stream'> """
    def generate():
        boundary = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'
        while True:
            with frame_lock:
                frame = latest_frame
            if frame is None:
                time.sleep(0.1)
                continue
            ok, buf = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if not ok:
                continue
            yield boundary + buf.tobytes() + b'\r\n'
            time.sleep(0.1)  # ~10fps
    return Response(generate(), mimetype='multipart/x-mixed-replace; boundary=frame',
                    headers={'Cache-Control': 'no-cache'})


@app.route('/snapshot')
def snapshot():
    """ 返回最新 JPEG 帧 — 用于飞书图片消息推送 """
    with frame_lock:
        frame = latest_frame
    if frame is None:
        return 'No frame', 503
    ok, buf = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        return 'Encode failed', 500
    import io
    return Response(io.BytesIO(buf.tobytes()), mimetype='image/jpeg',
                    headers={'Cache-Control': 'no-store'})


@app.route('/api/status')
def api_status():
    with frame_lock:
        shape = latest_frame.shape[:2] if latest_frame is not None else None
    return jsonify({
        'rtsp_ok': stream_ok,
        'error': stream_err,
        'has_frame': latest_frame is not None,
        'frame_shape': shape,
        'frame_timestamp': frame_timestamp,
        'now': time.time()
    })


if __name__ == '__main__':
    # 启动后台拉流
    t = threading.Thread(target=grab_frames, daemon=True)
    t.start()
    app.run(host=HTTP_HOST, port=HTTP_PORT, threaded=True, debug=False)
