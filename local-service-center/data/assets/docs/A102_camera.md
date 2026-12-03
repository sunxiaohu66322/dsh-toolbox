# 102节点摄像头管理系统

## 概述
102 Windows节点摄像头监控系统。摄像头型号 Ultra HD 4K - RC，支持最高1080p分辨率。提供两种访问方式：HTTPS浏览器版和原生Python GUI版。

## 访问方式
- **原生GUI**: 桌面 `CameraGUI.lnk`（推荐，稳定）
- **浏览器**: `https://192.168.0.102:8899/camera.html`
- **关屏**: 桌面 `DisplayOff.bat`

## 文件清单
| 文件 | 说明 |
|------|------|
| camera_gui.py | 原生Python GUI程序（OpenCV+tkinter） |
| camera.html | HTTPS浏览器版页面 |
| camera_https_server.py | HTTPS服务器（自签名证书+自动重启） |
| run_camera_server.bat | HTTPS服务启动脚本 |
| frameserver_watchdog.bat | FrameServer看门狗脚本 |
| cert.pem / key.pem | SSL证书（10年有效） |
| 关闭显示器.bat | 关闭显示器 |

## 计划任务
| 任务名 | 触发 | 说明 |
|--------|------|------|
| CameraServer | 开机启动(SYSTEM) | HTTPS服务自启，失败自动重启 |
| FrameServerWatchdog | 开机启动(SYSTEM) | 每10秒检查FrameServer，停止则重启 |

## 踩坑记录

### FrameServer反复停止
Windows Camera Frame Server服务会自动停止，导致浏览器getUserMedia报NotReadableError。解决方案：部署看门狗任务每10秒检查并重启。

### 浏览器2x2像素bug
某些USB摄像头通过浏览器getUserMedia获取的流，video元素报告2x2分辨率。改用原生OpenCV方案彻底规避。

### USB延长线导致枚举失败
摄像头通过USB延长线连接时，设备反复断连导致驱动损坏。必须直连电脑USB口。

### OpenCV headless版缺DirectShow
opencv-python-headless不包含DirectShow后端，必须装完整版opencv-python。

### 摄像头驱动需物理重置
软件层面的禁用/启用/删除驱动无效时，必须物理拔插USB线才能恢复。

## 恢复步骤
1. 确认摄像头直连电脑USB口（不要延长线）
2. 检查设备管理器中Camera类有 Ultra HD 4K - RC (状态OK)
3. 桌面双击 CameraGUI.lnk 测试画面
4. 如有问题：`pnputil /remove-device` 删除设备 → 拔线 → 等10秒 → 插线

## 验证命令
```powershell
# 检查摄像头设备
Get-PnpDevice -Class Camera

# 检查FrameServer
sc query FrameServer

# 检查HTTPS服务
netstat -ano | findstr 8899

# OpenCV测试
python -c "import cv2; cap=cv2.VideoCapture(0,cv2.CAP_DSHOW); ret,f=cap.read(); print(f.shape if ret else 'FAIL'); cap.release()"
```
