#!/usr/bin/env python3
"""
B站 RTMP 推流脚本
从大华摄像头 RTSP 子码流（640×360）拉流，推送到 B站

用法:
  python3 bili_stream.py --rtmp <RTMP_URL> --key <PUSH_KEY>
  python3 bili_stream.py  # 先从 /tmp/bilibili_stream.json 读取配置

e.g.,
  python3 bili_stream.py --rtmp "rtmp://live-push.bilivc.com/live-bvc/" --key "xxxxx?live_type=normal&xx"
"""
import subprocess
import subprocess
import argparse
import json
import sys
import signal
import time
import os

# 默认配置
DEFAULT_RTSP_URL = "rtsp://admin:YOUR_PASSWORD@192.168.1.175:554/cam/realmonitor?channel=1&subtype=1"
CONFIG_FILE = "/tmp/bilibili_stream.json"
PID_FILE = "/tmp/bili_stream.pid"


def load_config():
    """从配置文件加载"""
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'r') as f:
            return json.load(f)
    return {}


def stream(rtmp_url=None, stream_key=None):
    """开始推流"""
    
    if rtmp_url is None:
        cfg = load_config()
        rtmp_url = cfg.get('rtmp_url')
        stream_key = cfg.get('stream_key')
    
    if not rtmp_url or not stream_key:
        print("❌ 缺少 RTMP URL 或推流码")
        print("用法: python3 bili_stream.py --rtmp <URL> --key <KEY>")
        print("或先写入 /tmp/bilibili_stream.json: {\"rtmp_url\":\"...\", \"stream_key\":\"...\"}")
        sys.exit(1)
    
    # 拼接完整 RTMP URL（含推流码）
    full_url = rtmp_url
    if "?" in stream_key:
        # stream_key 是完整 query string 形式（B站新格式）
        full_url = f"{rtmp_url}{stream_key}"
    else:
        full_url = f"{rtmp_url}{stream_key}"
    
    print(f"🎯 Target: {rtmp_url}{stream_key[:20]}...")
    
    # ffmpeg 命令
    cmd = [
        'ffmpeg',
        '-rtsp_transport', 'tcp',
        '-i', DEFAULT_RTSP_URL,
        '-c:v', 'libx264',
        '-preset', 'fast',
        '-tune', 'zerolatency',
        '-b:v', '500k',
        '-maxrate', '600k',
        '-bufsize', '1200k',
        '-s', '640x360',
        '-r', '15',
        '-c:a', 'aac',
        '-b:a', '64k',
        '-ar', '22050',
        '-f', 'flv',
        '-y', # 覆盖输出
        full_url
    ]
    
    print(f"🔄 Starting stream...")
    print(f"   Source: {DEFAULT_RTSP_URL.split(':')[0]}:***@... (子码流 640×360)")
    print(f"   Cmd: ffmpeg {' '.join(cmd[:5])} ... {' '.join(cmd[-3:])}")
    
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=1,
        text=True
    )
    
    # 保存 PID
    with open(PID_FILE, 'w') as f:
        f.write(str(proc.pid))
    
    print(f"✅ PID: {proc.pid} - Stream running")
    print("   日志 >> /tmp/bili_stream.log")
    
    # 重定向后续输出到日志
    log_file = open("/tmp/bili_stream.log", "w", buffering=1)
    
    try:
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            # 打印进度信息（不显示每一行 stats）
            if 'fps=' in line or 'time=' in line or 'speed=' in line:
                print(f"\r   📡 {line.strip()[:80]:<80}", end='', flush=True)
            elif 'error' in line.lower():
                print(f"\n❌ {line.strip()}")
            else:
                log_file.write(line)
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print(f"\n⚠️ Stream output error: {e}")
    
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except:
        proc.kill()
    
    log_file.close()
    
    if os.path.exists(PID_FILE):
        os.unlink(PID_FILE)
    
    print(f"\n📹 Stream ended (exit: {proc.returncode})")


def status():
    """检查推流状态"""
    if os.path.exists(PID_FILE):
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        try:
            os.kill(pid, 0)
            print(f"📡 Stream running (PID {pid})")
            return
        except ProcessLookupError:
            pass
    print("📹 Stream not running")


def stop():
    """停止推流"""
    if os.path.exists(PID_FILE):
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"⏹️ Stopped PID {pid}")
        except ProcessLookupError:
            print(f"Process {pid} not found")
        if os.path.exists(PID_FILE):
            os.unlink(PID_FILE)
    else:
        print("📹 Stream not running")
    
    # 同时杀掉 ffmpeg 相关进程
    os.system("pkill -f 'ffmpeg.*rtsp.*192.168.1.175' 2>/dev/null")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='B站 RTMP 推流')
    parser.add_argument('--rtmp', help='RTMP URL (e.g., rtmp://live-push.bilivc.com/live-bvc/)')
    parser.add_argument('--key', help='推流码')
    parser.add_argument('--status', action='store_true', help='查看状态')
    parser.add_argument('--stop', action='store_true', help='停止推流')
    args = parser.parse_args()
    
    if args.stop:
        stop()
    elif args.status:
        status()
    else:
        # 忽略根logger不输出
        stream(args.rtmp, args.key)
