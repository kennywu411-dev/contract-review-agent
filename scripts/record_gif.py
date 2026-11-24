"""录 README 用的演示动图：无头 Chrome 自动操作界面，用 CDP 录屏，再用 ffmpeg 合成 MP4 和 GIF。

流程：挑一份示例合同 → 多 Agent 并行审查 → 金额汇总和谈判优先级 → 逐条采纳 → 换一份甲乙方留空的
合同 → 先反问立场 → 补全后给出意见 → 评测页。顺手截 docs/demo/review.png。

在回放模式下录，不调模型、不花钱，画面里的意见、依据、金额、耗时、花费都是录制时的真实输出：
  CRA_MODE=replay CRA_REPLAY_SPEED=3 uv run cra serve --port 8000
  uv run python scripts/record_gif.py --base http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "demo"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9335
W, H = 1440, 900

SHOT_DIR = OUT


class Recorder:
    """最小的 CDP 客户端：一个后台任务读消息，命令按 id 配对，录屏帧单独收集并立即确认。"""

    def __init__(self, ws, frame_dir: Path):
        self.ws = ws
        self.n = 0
        self.pending: dict[int, asyncio.Future] = {}
        self.frames: list[tuple[float, Path]] = []
        self.frame_dir = frame_dir
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self.pending:
                self.pending.pop(msg["id"]).set_result(msg)
            elif msg.get("method") == "Page.screencastFrame":
                p = msg["params"]
                path = self.frame_dir / f"{len(self.frames):05d}.jpg"
                path.write_bytes(base64.b64decode(p["data"]))
                self.frames.append((p["metadata"]["timestamp"], path))
                await self.ws.send(
                    json.dumps(
                        {
                            "id": 0,
                            "method": "Page.screencastFrameAck",
                            "params": {"sessionId": p["sessionId"]},
                        }
                    )
                )

    async def call(self, method: str, **params):
        self.n += 1
        fut = asyncio.get_running_loop().create_future()
        self.pending[self.n] = fut
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        msg = await fut
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error']}")
        return msg.get("result", {})

    async def js(self, expr: str):
        r = await self.call(
            "Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True
        )
        if "exceptionDetails" in r:
            raise RuntimeError(f"页面脚本出错：{r['exceptionDetails'].get('text')} {expr[:80]}")
        return r.get("result", {}).get("value")

    async def wait_for(self, expr: str, timeout: float = 90):
        start = time.time()
        while time.time() - start < timeout:
            if await self.js(expr):
                return
            await asyncio.sleep(0.3)
        raise TimeoutError(expr)


async def click(rec: Recorder, expr: str, wait: float = 0.6):
    """用真实鼠标事件点击 expr 选中的元素（base-ui 的下拉框只认指针事件）。"""
    await rec.wait_for(f"!!({expr})")
    box = await rec.js(
        f"(() => {{ const e = {expr}; e.scrollIntoView({{block: 'center'}}); "
        "const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()"
    )
    x, y = box
    await rec.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
    await asyncio.sleep(0.25)
    for kind in ("mousePressed", "mouseReleased"):
        await rec.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
    await asyncio.sleep(wait)


def by_text(text: str, tag: str = "button") -> str:
    return f"[...document.querySelectorAll('{tag}')].find(e => e.innerText.includes({text!r}))"


async def pick(rec: Recorder, label: str, option: str):
    await click(rec, f"document.querySelector('[aria-label=\"{label}\"]')", 0.5)
    await click(rec, by_text(option, "[role=option]"), 1.0)


async def type_question(rec: Recorder, text: str):
    await rec.js("document.querySelector('textarea#q').focus()")
    for ch in text:  # 逐字输入，看起来像真人在打字
        await rec.call("Input.insertText", text=ch)
        await asyncio.sleep(0.06)
    await asyncio.sleep(0.5)
    await rec.js("document.querySelector('button[aria-label=\"发送\"]').click()")


async def wait_done(rec: Recorder, n: int):
    """等第 n 轮结束（底部出现耗时和花费那一行，带"回放"）。"""
    await rec.wait_for(
        f"[...document.querySelectorAll('main[aria-label=\"审查意见\"] p.font-mono')]"
        f".filter(e => e.innerText.includes('$')).length >= {n}",
        timeout=180,
    )


SCROLLER = "document.querySelector('main[aria-label=\"审查意见\"] > div')"


async def scroll_chat(rec: Recorder, to: str, seconds: float = 1.5):
    """用真实滚轮事件平滑滚到让 to 选中的元素出现在顶部附近。

    直接改 scrollTop 时无头 Chrome 不会重绘新露出来的区域。
    """
    delta = await rec.js(
        f"(() => {{ const s = {SCROLLER}, e = {to}; if (!s || !e) return null; "
        "return e.getBoundingClientRect().top - s.getBoundingClientRect().top - 16; })()"
    )
    if not delta:
        return
    steps = max(1, int(seconds * 30))
    for _ in range(steps):
        await rec.call(
            "Input.dispatchMouseEvent",
            type="mouseWheel",
            x=W * 0.72,
            y=H * 0.5,
            deltaX=0,
            deltaY=delta / steps,
        )
        await asyncio.sleep(seconds / steps)


async def smooth_scroll(rec: Recorder, total: int, seconds: float):
    steps = int(seconds * 20)
    for _ in range(steps):
        await rec.js(f"window.scrollBy(0, {total / steps})")
        await asyncio.sleep(seconds / steps)


async def shot(rec: Recorder, name: str):
    await asyncio.sleep(0.8)  # 刚滚动完时下方还没绘制（content-visibility: auto）
    r = await rec.call("Page.captureScreenshot", format="png")
    (SHOT_DIR / name).write_bytes(base64.b64decode(r["data"]))
    print(f"已保存 docs/demo/{name}")


async def scenario(rec: Recorder, base: str):
    # 1. 挑金额测算那份：多 Agent 并行审查 → 金额汇总 → 逐条意见，采纳两条
    await click(rec, by_text("4 行标的采购合同"), 0.2)
    await wait_done(rec, 1)
    await asyncio.sleep(1.5)
    await scroll_chat(rec, by_text("按现在的条款签", "p"), 1.5)
    await asyncio.sleep(3)
    await shot(rec, "review.png")
    await scroll_chat(rec, "document.querySelector('article')", 1.5)
    await asyncio.sleep(1.5)
    await click(rec, by_text("采纳"), 1.0)
    await scroll_chat(rec, "document.querySelectorAll('article')[1]", 1.2)
    second = "[...document.querySelectorAll('article')][1]"
    await click(rec, f"{second}.querySelector('button[aria-pressed]')", 1.2)
    await asyncio.sleep(1.5)

    # 2. 甲乙方留空的合同：先反问立场，补全后再审
    await click(rec, by_text("换一份合同"), 1.0)
    await click(rec, by_text("甲乙方留空"), 0.2)
    await rec.wait_for(f"!!({by_text('我方是甲方')})", timeout=120)
    await asyncio.sleep(2)
    await click(rec, by_text("我方是甲方"), 0.2)
    await wait_done(rec, 2)
    await asyncio.sleep(1)
    await scroll_chat(rec, by_text("条意见", "span"), 1.5)
    await asyncio.sleep(3)

    # 3. 评测页
    await click(rec, "document.querySelector('a[href=\"/eval/\"]')", 2.5)
    await asyncio.sleep(2)


async def record(base: str, frame_dir: Path) -> list[tuple[float, Path]]:
    profile = tempfile.mkdtemp(prefix="cra-chrome-")
    proc = subprocess.Popen(
        [
            CHROME,
            "--headless=new",
            f"--remote-debugging-port={PORT}",
            f"--user-data-dir={profile}",
            "--hide-scrollbars",
            "--no-first-run",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://localhost:{PORT}/json/version")
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError(f"Chrome 调试端口 {PORT} 10 秒内没起来")
        targets = json.loads(urllib.request.urlopen(f"http://localhost:{PORT}/json").read())
        ws_url = next(t["webSocketDebuggerUrl"] for t in targets if t["type"] == "page")
        async with websockets.connect(ws_url, max_size=64 * 2**20) as ws:
            rec = Recorder(ws, frame_dir)
            await rec.call("Page.enable")
            await rec.call("Runtime.enable")
            await rec.call(
                "Emulation.setDeviceMetricsOverride",
                width=W,
                height=H,
                deviceScaleFactor=1,
                mobile=False,
            )
            await rec.call("Page.navigate", url=base)
            await asyncio.sleep(2)
            await rec.js("localStorage.setItem('cra-theme', 'dark')")
            await rec.call("Page.navigate", url=base)
            await rec.wait_for(f"!!({by_text('4 行标的采购合同')})")
            await asyncio.sleep(1)

            await rec.call(
                "Page.startScreencast", format="jpeg", quality=85, maxWidth=W, maxHeight=H
            )
            await asyncio.sleep(1.5)
            await scenario(rec, base)
            await rec.call("Page.stopScreencast")
            rec.reader.cancel()
            return rec.frames
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(profile, ignore_errors=True)


def encode(frames: list[tuple[float, Path]], name: str, work: Path) -> None:
    """录屏帧只在画面变化时产生，间隔不均匀：用 concat 清单按真实时间戳给每帧设时长。"""
    lines = []
    for (t, path), (t_next, _) in zip(
        frames, frames[1:] + [(frames[-1][0] + 1.0, None)], strict=True
    ):
        lines += [f"file '{path}'", f"duration {max(t_next - t, 0.001):.3f}"]
    lines.append(f"file '{frames[-1][1]}'")
    listing = work / "frames.txt"
    listing.write_text("\n".join(lines))
    mp4, gif = OUT / f"{name}.mp4", OUT / f"{name}.gif"
    common = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(listing),
    ]
    subprocess.run(
        common
        + [
            "-vf",
            "fps=30,scale=1280:-2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            "28",
            "-movflags",
            "+faststart",
            str(mp4),
        ],
        check=True,
    )
    subprocess.run(
        common
        + [
            "-vf",
            "fps=6,scale=880:-1:flags=lanczos,split[a][b];"
            "[a]palettegen=max_colors=64:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=3",
            str(gif),
        ],
        check=True,
    )
    for f in (mp4, gif):
        print(f"已保存 {f.relative_to(ROOT)}（{f.stat().st_size / 2**20:.1f} MB）")


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--base", default="http://127.0.0.1:8000")
    p.add_argument("--name", default="contract-review-demo", help="输出文件名（不含扩展名）")
    args = p.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="cra-demo-"))
    try:
        frames = asyncio.run(record(args.base, work))
        print(f"录到 {len(frames)} 帧，{frames[-1][0] - frames[0][0]:.1f} 秒")
        encode(frames, args.name, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
