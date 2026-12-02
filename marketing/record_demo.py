"""Record the release ZIP in a fresh, isolated Workbench and publish landing media."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import html
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener
import wave
from zipfile import ZipFile

import edge_tts
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
VIEWPORT = {"width": 1920, "height": 1080}
DURATION = 90
SAMPLE = "整理阅读笔记"
RESULT = "已整理三段摘录和讨论问题，待核对页码。"
PROMPT = "针对示例读书会，整理三段摘录与各自的讨论问题。"
NARRATION = [
    (0.6, "日历排时间，待办记任务，AI 窗口里还要重新贴背景。"),
    (6.3, "任务交出去以后，谁在做，卡在哪儿，也得一个个去找。"),
    (12.2, "这是谷歌个人工作台，直接在 Windows 本机运行。"),
    (17.4, "打开读书会的事务卡，先把背景和交付目标写清楚。"),
    (23.2, "步骤可以放到画布上，哪些自己做，哪些交给 Agent，一眼就能看出来。"),
    (30.5, "选中要交出去的步骤，点对此派单，选好执行者，写好要求。"),
    (38.6, "演示先模拟一次派单失败。保留这份提示词，补一句要求，就能重新发送。"),
    (47.7, "派单记录里可以看到发出的终稿。读取本机 CLI 状态，核对状态和返回内容。"),
    (57.3, "结果确认后，点追加到卡片。回到进度页，就能看到这条新记录。"),
    (66.3, "可选接入谷歌日历、待办和云端硬盘。这次仅在本机操作，卡片和日志都保存在本地。"),
    (77.0, "本地一键包，前十名六十六元买断，标准版九十九元。"),
    (83.0, "需要远程代装，可以加购。购买方式和交付范围，请看商品页。"),
]
SCREENS = ("01-workbench.png", "02-dispatch.png", "03-writeback.png")


def ffmpeg(*args, cwd=None):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *map(str, args)],
        check=True, cwd=cwd,
    )


def json_at(base, path):
    with build_opener(ProxyHandler({})).open(base + path, timeout=2) as response:
        return json.load(response)


@contextmanager
def isolated_release(zip_path, temp):
    release = temp / "release"
    with ZipFile(zip_path) as archive:
        archive.extractall(release)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    if port == 18765:
        raise RuntimeError("Refusing the private instance port")
    data = release / ".workbench-test" / str(port)
    state = data / "01_state"
    state.mkdir(parents=True)
    shutil.copyfile(release / "1_state" / "ACTIVE_PROJECTS.sample.json", state / "ACTIVE_PROJECTS.json")
    base = f"http://127.0.0.1:{port}"
    env = {key: value for key, value in os.environ.items() if not key.startswith("WORKBENCH_")}
    env.update(WORKBENCH_MODE="test", WORKBENCH_GOOGLE="0", WORKBENCH_PORT=str(port))
    with (temp / "server.log").open("w+b") as log:
        server = subprocess.Popen(
            [sys.executable, "-I", "workbench/server.py"], cwd=release, env=env,
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(60):
                if server.poll() is not None:
                    log.seek(0)
                    raise RuntimeError(log.read().decode("utf-8", errors="replace"))
                try:
                    health = json_at(base, "/api/health")
                except OSError:
                    time.sleep(0.1)
                    continue
                if health != {"ok": True, "mode": "test", "port": port, "port_source": "env"}:
                    raise RuntimeError(f"Unexpected release health response: {health}")
                overview = json_at(base, "/api/overview?refresh=0")
                ids = {item["id"] for item in overview["projects"]}
                if overview["drive_sync"]["state"] != "disabled" or ids != {"DEMO-001", "DEMO-002", "DEMO-003"}:
                    raise RuntimeError("Expected three release sample cards and disabled Drive sync")
                print(f"Isolated release on port {port}, three demo cards, Drive disabled", flush=True)
                yield base, data
                return
            raise RuntimeError("Isolated release did not start")
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def local_routes(context, base):
    attempts = 0

    def handle(route):
        nonlocal attempts
        url = urlsplit(route.request.url)
        origin = f"{url.scheme}://{url.netloc}"
        path = url.path
        if origin != base:
            route.abort()
        elif path == "/api/dispatch/send":
            attempts += 1
            if attempts == 1:
                route.fulfill(status=503, json={"error": "模拟：执行端暂时离线，请重新发送"})
                return
            body = route.request.post_data_json
            response = context.request.post(base + "/api/dispatch/log", data={
                **body, "channel": "local_cli", "group_id": "demo-session",
                "group_name": "模拟会话", "source": "demo", "sync_drive": False,
            }, headers={"X-CSRF-Token": route.request.headers["x-csrf-token"]})
            if not response.ok:
                route.fulfill(status=500, json={"error": "演示派单记录写入失败"})
                return
            route.fulfill(json={
                "agent": body["lead_agent"],
                "dispatch_id": response.json()["item"]["id"],
            })
        elif path == "/api/dispatch/status":
            route.fulfill(json={
                "state": "done", "terminal_status": "exited",
                "warning": "模拟 Agent 响应", "output": RESULT,
            })
        elif path == "/api/overview" and route.request.method == "GET":
            upstream = route.fetch()
            payload = upstream.json()
            payload["dispatch_adapters"]["local_cli"]["available"] = ["Codex"]
            route.fulfill(response=upstream, json=payload)
        elif (
            route.request.method == "GET" and not path.startswith("/api/")
            or route.request.method == "GET" and path in {
                "/api/health", "/api/sync/status", "/api/dispatch/history",
            }
            or route.request.method == "POST" and path == "/api/projects/upsert"
        ):
            route.continue_()
        else:
            route.fulfill(status=403, json={"error": "此操作在演示中禁用"})

    context.route("**/*", handle)


def slate(page, heading, content):
    page.set_content(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
      <style>
        * {{box-sizing:border-box}} body {{background:#171b26;color:#fafaff;margin:0;
          font:31px/1.6 "Microsoft YaHei UI",sans-serif;}}
        main {{width:1510px;margin:130px auto 0;}}
        header {{font-size:24px;color:#b4c8ff;border-bottom:1px solid #616c87;padding-bottom:18px;}}
        h1 {{font-size:87px;line-height:1.15;letter-spacing:-2px;margin:60px 0 42px;}}
        section {{display:grid;grid-template-columns:repeat(3,1fr);gap:24px;}}
        article {{border:1px solid #68748f;background:#232a3b;border-radius:18px;padding:30px;}}
        strong {{display:block;color:#b4c8ff;margin-bottom:12px;}} p {{margin:8px 0;}}
        .price {{font-size:70px;font-weight:750;line-height:1.25;}}
      </style><main><header>谷歌个人工作台</header><h1>{html.escape(heading)}</h1>
      {content}</main></html>""")


def indicator(page, label):
    page.evaluate("""label => {
      let badge = document.getElementById('marketing-demo-indicator');
      if (!badge) {
        badge = document.createElement('aside');
        badge.id = 'marketing-demo-indicator';
        badge.style.cssText = 'position:fixed;left:32px;top:92px;z-index:99999;padding:8px 17px;'
          + 'background:#172344;color:#fff;font-size:19px;font-weight:700;border-radius:6px;pointer-events:none';
        document.body.append(badge);
      }
      badge.textContent = label;
    }""", label)


def configure_capture(page):
    page.emulate_media(reduced_motion="reduce")
    page.add_style_tag(content="""
      #project-drawer { z-index: 900; }
      #project-drawer .drawer-panel { width: 1100px; }
      #project-drawer .dtab-body { padding-bottom: 120px; }
      .meta-text, .label-hint, .text-muted { color: #4c5361 !important; }
      html { font-size: 19px; }
    """)
    page.evaluate("""() => {
      const cursor = document.createElement('div');
      cursor.style.cssText = 'width:24px;height:24px;border:3px solid #174ed6;border-radius:50%;'
        + 'background:#fff9;position:fixed;z-index:100000;pointer-events:none;transform:translate(-50%,-50%)';
      cursor.hidden = true;
      document.body.append(cursor);
      window.addEventListener('pointermove', event => {
        cursor.hidden = false;
        cursor.style.left = event.clientX + 'px';
        cursor.style.top = event.clientY + 'px';
      });
    }""")


def record(base, data, temp, channel):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        context = browser.new_context(
            viewport=VIEWPORT, record_video_dir=temp, record_video_size=VIEWPORT,
            service_workers="block",
        )
        local_routes(context, base)
        page = context.new_page()
        page.set_default_timeout(4500)
        video = page.video
        board = page.locator("#projects-grid").get_by_text(SAMPLE, exact=True)

        def until(second):
            delay = second - (time.monotonic() - start)
            if delay < -0.7:
                raise RuntimeError(f"Recording overran the {second}s cue by {-delay:.1f}s")
            page.wait_for_timeout(max(0, delay) * 1000)

        start = time.monotonic()
        slate(page, "任务散在三个地方，进展在哪儿？", """
          <section><article><strong>Google 日历</strong>周五 · 读书会</article>
          <article><strong>Google Tasks</strong>准备一页讨论提纲</article>
          <article><strong>AI 对话</strong>先贴一下这次活动的背景……</article></section>
          <p>示意场景</p>""")
        until(12)
        page.goto(base, wait_until="domcontentloaded")
        configure_capture(page)
        indicator(page, "样例数据 · 本机运行")
        expect(board).to_be_visible()
        page.screenshot(path=temp / SCREENS[0])
        until(17)
        board.click()
        expect(page.locator("#edit-background")).to_have_value("读书会需要一页讨论提纲。")
        until(23)
        page.locator("#action-canvas-shell").scroll_into_view_if_needed()
        page.locator("#btn-canvas-add-agent").click()
        page.locator("#node-text").fill("整理三段摘录和讨论问题")
        page.locator("#btn-canvas-dispatch").scroll_into_view_if_needed()
        until(30)
        page.locator("#btn-canvas-dispatch").click()
        expect(page.locator("#dispatch-scope-box")).to_be_visible()
        indicator(page, "样例数据 · Agent 响应模拟")
        page.locator("#dispatch-channel").select_option("local_cli")
        page.locator("#dispatch-prompt-text").fill(PROMPT)
        page.locator("#dispatch-scope-box").scroll_into_view_if_needed()
        page.screenshot(path=temp / SCREENS[1])
        until(39)
        send = page.locator("#btn-send-cli")
        send.click()
        expect(page.get_by_text("本机 CLI 派单失败：模拟：执行端暂时离线，请重新发送")).to_be_visible()
        until(44)
        page.locator("#dispatch-prompt-text").fill(PROMPT + " 请标记待核对的页码。")
        send.click()
        expect(page.locator("#dispatch-history-count")).to_have_text("1")
        until(48)
        history = page.locator("#dispatch-history-box")
        history.locator(":scope > summary").evaluate("(el) => el.click()")
        expect(history).to_have_attribute("open", "")
        history.locator("[data-cli-dispatch]").click()
        expect(page.get_by_label("本机 CLI 输出")).to_have_text(RESULT)
        page.get_by_label("回填进展").fill(RESULT)
        until(57)
        submit = history.locator("form button[type=submit]")
        submit.evaluate("(el) => { el.scrollIntoView({block:'center'}); el.click(); }")
        expect(page.get_by_text("已追加到卡片进展")).to_be_visible()
        page.locator('[data-dtab="progress"]').click()
        page.locator("#dtab-progress summary").filter(has_text="进展记录").evaluate("(el) => el.click()")
        expect(page.locator("#detail-completed")).to_contain_text(RESULT)
        page.locator("#detail-completed").scroll_into_view_if_needed()
        page.screenshot(path=temp / SCREENS[2])
        until(66)
        snapshot = json.loads((data / "01_state" / "ACTIVE_PROJECTS.json").read_text(encoding="utf-8"))
        recorded = (data / "05_dispatch_logs" / "dispatch_history.jsonl").read_text(encoding="utf-8")
        if RESULT not in json.dumps(snapshot, ensure_ascii=False) or "demo-session" not in recorded:
            raise RuntimeError("Expected real card writeback and dispatch history in the isolated store")
        slate(page, "卡片和派单日志保存在本机", """
          <section><article><strong>01_state/</strong>事务卡片与 Markdown 快照</article>
          <article><strong>05_dispatch_logs/</strong>派单记录和提示词终稿</article>
          <article><strong>可选同步</strong>Google 日历、Tasks、Drive</article></section>
          <p>本次演示关闭 Google 同步</p>""")
        until(76.7)
        slate(page, "谷歌个人工作台 · 本地一键包", """
          <section><article><strong>早鸟买断 · 前 10 名</strong><p class="price">¥66</p>另含一次 20 分钟限时排障</article>
          <article><strong>标准买断</strong><p class="price">¥99</p>本地一键包与安装指南</article>
          <article><strong>远程代装 · 可选</strong><p class="price">+¥69</p>一次 30 分钟内一对一协助</article></section>
          <p>购买方式与交付范围见商品页</p>""")
        until(DURATION + 0.7)
        context.close()
        browser.close()
        return video.path()


def srt_time(seconds):
    millis = round(seconds * 1000)
    minutes, remainder = divmod(millis, 60_000)
    sec, ms = divmod(remainder, 1000)
    return f"00:{minutes:02}:{sec:02},{ms:03}"


async def synthesize(temp, voice, proxy):
    limiter = asyncio.Semaphore(3)

    async def make_line(index, text):
        async with limiter:
            for attempt in range(3):
                try:
                    await asyncio.wait_for(edge_tts.Communicate(
                        text, voice, rate="+5%", proxy=proxy,
                    ).save(str(temp / f"voice-{index}.mp3")), timeout=35)
                    return
                except Exception:
                    if attempt == 2:
                        raise
                    await asyncio.sleep(2 ** attempt)

    await asyncio.gather(*(make_line(index, text) for index, (_, text) in enumerate(NARRATION)))
    rate = 48_000
    audio = bytearray(DURATION * rate * 2)
    subtitles = []
    for index, (start, sentence) in enumerate(NARRATION):
        wav = temp / f"voice-{index}.wav"
        mp3 = temp / f"voice-{index}.mp3"
        ffmpeg("-i", mp3, "-ar", rate, "-ac", 1, wav)
        with wave.open(str(wav), "rb") as sample:
            frames = sample.readframes(sample.getnframes())
        next_start = NARRATION[index + 1][0] if index + 1 < len(NARRATION) else DURATION
        window = next_start - start - 0.18
        speed = len(frames) / (rate * 2) / window
        if 1 < speed <= 1.25:
            ffmpeg("-i", mp3, "-af", f"atempo={speed:.4f}", "-ar", rate, "-ac", 1, wav)
            with wave.open(str(wav), "rb") as sample:
                frames = sample.readframes(sample.getnframes())
        end = start + len(frames) / (rate * 2)
        if end > next_start:
            raise RuntimeError(f"Narration line {index + 1} overlaps its next cue ({end:.2f}s > {next_start}s)")
        offset = round(start * rate) * 2
        audio[offset:offset + len(frames)] = frames
        subtitles.append(f"{index + 1}\n{srt_time(start)} --> {srt_time(end)}\n{sentence}\n")
    with wave.open(str(temp / "narration.wav"), "wb") as track:
        track.setparams((1, 2, rate, 0, "NONE", ""))
        track.writeframes(audio)
    (temp / "demo_90s.srt").write_text("\n".join(subtitles), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, default=ROOT / "dist" / "personal-workbench.zip")
    parser.add_argument("--output", type=Path, default=ROOT / "marketing" / "landing" / "media")
    parser.add_argument("--channel", help="Chromium channel, e.g. msedge (default: Playwright Chromium)")
    parser.add_argument("--voice", default="zh-CN-XiaoxiaoNeural")
    parser.add_argument("--tts-proxy", default=os.environ.get("HTTPS_PROXY"))
    args = parser.parse_args()
    if not args.zip.is_file() or not shutil.which("ffmpeg"):
        parser.error("Build the release ZIP first and put ffmpeg on PATH")
    with tempfile.TemporaryDirectory(prefix="workbench-marketing-") as directory, ThreadPoolExecutor(max_workers=1) as pool:
        temp = Path(directory)
        voice_job = pool.submit(lambda: asyncio.run(synthesize(temp, args.voice, args.tts_proxy)))
        with isolated_release(args.zip.resolve(), temp) as (base, data):
            video = record(base, data, temp, args.channel)
        voice_job.result()
        ffmpeg(
            "-i", video, "-i", temp / "narration.wav", "-map", "0:v", "-map", "1:a",
            "-vf", "fps=30,subtitles=demo_90s.srt:force_style='FontName=Microsoft YaHei,"
            "FontSize=16,Outline=2,Shadow=0,BorderStyle=3,BackColour=&H40171B26,MarginV=15'",
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=7",
            "-c:v", "libx264", "-preset", "fast", "-crf", 19, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-t", DURATION, "-movflags", "+faststart",
            temp / "demo_90s.mp4", cwd=temp,
        )
        args.output.mkdir(parents=True, exist_ok=True)
        for name in ("demo_90s.mp4", "demo_90s.srt", *SCREENS):
            shutil.copyfile(temp / name, args.output / name)
        print(f"Published demo and screenshots to {args.output.resolve()}")


if __name__ == "__main__":
    main()
