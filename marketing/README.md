# 商品页与 90 秒演示

直接打开 `landing/index.html`，或者将整个 `landing/` 目录发布到静态托管。视频和封面使用相对路径。微信、支付宝和退款细则待正式发售时补入。

## 重新生成媒体

需要 Python、带 `libass` 与 `libx264` 的 FFmpeg，以及微软雅黑。Windows Python 3.9 可用以下命令安装演示依赖并复用已安装的 Edge。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build_release.ps1
python -m pip install --only-binary=:all: "greenlet>=3.1.1,<4" "playwright==1.60.0" "edge-tts==7.3.1"
python marketing/record_demo.py --channel msedge
```

也可以用 `python -m playwright install chromium` 安装 Chromium，再省略 `--channel`。配音会将本脚本中的旁白发送给 Edge TTS。可用 `--tts-proxy` 指定 HTTPS 代理。

脚本从发布 ZIP 解包到临时目录，在独立回环端口以测试模式启动，检查三张样例卡与 Drive 禁用状态。录屏使用独立浏览器上下文，Google 同步关闭，Agent 的失败、重发和会话响应在浏览器侧模拟。派单日志与进展回填实际写入临时数据目录，录制后退出进程并清理目录。

产出位于 `landing/media/`。MP4 包含 1080p 画面、普通话配音与烧录中文字幕，SRT 用于后续剪辑。三张 PNG 分别展示样例看板、选步骤派单与结果回填。
