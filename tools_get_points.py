import cv2
import sys
import os

# 支持从 config.py 导入 RTSP_URL
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RTSP_URL, FEED_ZONE_POLY


def pick_points():
    cap = cv2.VideoCapture(RTSP_URL, cv2.CAP_FFMPEG)
    cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000)
    cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000)

    ret, frame = cap.read()
    if not ret:
        print("❌ 无法读取摄像头画面，请检查RTSP地址")
        cap.release()
        return

    pts = []
    win_name = "点击投喂区四个角，按任意键退出"

    def mouse_click(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            if len(pts) >= 4:
                print(f"⚠️ 已完成4个点，按任意键确认")
                return
            pts.append((x, y))
            print(f"已记录坐标: {(x, y)} ({len(pts)}/4)")
            if len(pts) == 4:
                print(f"\n复制填入config:")
                print(f"FEED_ZONE_POLY = {pts}")

    try:
        cv2.namedWindow(win_name)
        cv2.setMouseCallback(win_name, mouse_click)
        cv2.imshow(win_name, frame)

        print("请点击投喂区域四个角（左上→右上→右下→左下）")
        print("按任意键退出（即使没点够4个）")

        while True:
            key = cv2.waitKey(100) & 0xFF
            if key != 255:  # 有按键按下
                break
            # 检测窗口是否被关闭
            if cv2.getWindowProperty(win_name, cv2.WND_PROP_VISIBLE) < 1:
                break
    finally:
        cv2.destroyAllWindows()
        cap.release()

    if len(pts) == 4:
        print(f"\n✅ 最终配置:")
        print(f"FEED_ZONE_POLY = {pts}")
    else:
        print(f"\n⚠️ 只记录了 {len(pts)} 个点，需要4个点才能构成多边形")


if __name__ == "__main__":
    pick_points()
