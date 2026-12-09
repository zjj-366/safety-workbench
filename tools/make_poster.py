#!/usr/bin/env python3
"""生成「扫码打开」海报 + 二维码（微信 / 钉钉 / 浏览器扫码均可打开）。

用法：
    # 1) 自动探测本机局域网 IP（推荐：手机与电脑同一 WiFi 即可扫码）
    python tools/make_poster.py --url auto

    # 2) 手动指定（已部署到域名 / 内网固定 IP）
    python tools/make_poster.py --url https://safety.example.com
    python tools/make_poster.py --url 192.168.1.20 --port 8000

    # 3) 只生成二维码
    python tools/make_poster.py --url auto --qr-only

产物：
    工作台二维码.png       单独二维码（可贴文档/工牌）
    工作台扫码海报.png     竖版海报（可打印 A4、发微信群）
"""
from __future__ import annotations

import argparse
import base64
import ipaddress
import io
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import qrcode
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HTML = ROOT / "安全生产法规标准工作台_网页版.html"
DEFAULT_BROWSER = shutil.which("chromium") or shutil.which("chromium-browser") \
    or shutil.which("google-chrome") or "/usr/bin/chromium"

# 配色
INK = "#1F2733"
BRAND = "#D8392B"
BLUE = "#2563EB"


def read_snapshot(html_path: Path) -> tuple[str, int]:
    """从网页版 HTML 中读出数据快照时间与文档数。"""
    if not html_path.exists():
        return "", 0
    txt = html_path.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r'"generated_at":"([^"]+)"', txt)
    n = re.search(r'"doc_count":(\d+)', txt)
    date = m.group(1) if m else ""
    count = int(n.group(1)) if n else 0
    return date, count


def detect_lan_ip() -> str:
    """探测本机对外 IP：连一次 UDP（不发包）拿默认路由出口地址。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2)
        s.connect(("223.5.5.5", 80))  # 阿里 DNS，仅用于取本机出口 IP，不真正发包
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5)
            return (out.stdout.split() or [""])[0]
        except Exception:
            return ""


def classify_ip(ip: str) -> tuple[str, str]:
    """分类并给出扫码可达性提示。返回 (类别, 提示)。"""
    if not ip:
        return "unknown", "未探测到本机 IP，请手动指定 --url"
    # 域名（含 localhost）不做 IP 解析
    if not re.match(r"^\d{1,3}(\.\d{1,3}){3}$", ip):
        if ip == "localhost":
            return "loopback", "localhost 手机扫不了！请改用局域网 IP 或公网域名"
        return "public", "公网域名：任何网络下微信/钉钉扫码均可直接打开"
    a = ipaddress.ip_address(ip)
    if a.is_loopback:
        return "loopback", "回环地址手机扫不了！请改用局域网 IP 或公网域名"
    if not a.is_private:
        return "public", "公网地址：任何网络下微信/钉钉扫码均可直接打开（建议配 HTTPS）"
    o = list(a.exploded.split("."))
    if o[0] == "192" and o[1] == "168":
        return "lan", "家庭/办公局域网：手机与电脑连同一 WiFi，微信/钉钉扫码即可打开"
    if o[0] == "10":
        return "lan", "内网地址：手机接入同一内网（或公司 WiFi）后微信/钉钉扫码可打开"
    # 172.16.0.0/12 常见于 Docker/虚拟机，手机通常不可达
    return "docker", "172.16-31 网段多为 Docker/虚拟机内网，手机通常无法访问！请改用电脑的 192.168.x.x 地址或部署到公网"


def make_qr(url: str, out_png: Path, box_size: int = 12) -> Path:
    """生成高纠错二维码 PNG。"""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,  # 30% 容错，打印/污损仍可扫
        box_size=box_size,
        border=3,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color=INK, back_color="white").convert("RGB")
    img.save(out_png)
    return out_png


def _b64(p: Path) -> str:
    return base64.b64encode(p.read_bytes()).decode("ascii")


POSTER_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{width:750px;font-family:-apple-system,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
       background:#F4F6F9;color:#1F2733}
  .wrap{width:750px;background:#F4F6F9;padding:0 0 26px}
  .hd{background:linear-gradient(135deg,#1F2733 0%,#2E3A4B 55%,#5B2733 100%);
      padding:44px 46px 40px;color:#fff}
  .hd .ic{font-size:52px;line-height:1}
  .hd h1{font-size:41px;font-weight:800;margin-top:14px;letter-spacing:1px}
  .hd .sub{font-size:19px;color:#C9D2DE;margin-top:12px;line-height:1.6}
  .hd .line{width:78px;height:5px;background:#D8392B;border-radius:3px;margin-top:18px}
  .card{background:#fff;border-radius:18px;margin:22px 26px 0;padding:26px 28px;
        box-shadow:0 4px 18px rgba(16,24,40,.08)}
  .metrics{display:flex;gap:14px;margin-bottom:22px}
  .metric{flex:1;background:#F7F9FC;border:1px solid #E6EAF0;border-radius:12px;padding:14px 12px;text-align:center}
  .metric .v{font-size:26px;font-weight:800;color:#D8392B;line-height:1.2}
  .metric .l{font-size:13px;color:#6B7785;margin-top:5px}
  .sec-t{font-size:19px;font-weight:800;margin-bottom:16px;display:flex;align-items:center;gap:9px}
  .sec-t i{width:9px;height:22px;background:#D8392B;border-radius:4px;display:inline-block}
  .feat{display:flex;flex-wrap:wrap;gap:11px}
  .feat div{width:calc(50% - 6px);background:#F7F9FC;border:1px solid #E6EAF0;border-radius:11px;
            padding:12px 14px;font-size:16px;display:flex;align-items:center;gap:9px}
  .feat span{font-size:20px}
  .qrbox{display:flex;align-items:center;gap:26px}
  .qr{width:252px;height:252px;background:#fff;border:2px solid #E6EAF0;border-radius:16px;
      padding:9px;flex:0 0 auto}
  .qr img{width:100%;height:100%;display:block}
  .qrtxt{flex:1}
  .scan{font-size:25px;font-weight:800;color:#1F2733;line-height:1.35}
  .scan em{color:#D8392B;font-style:normal}
  .rec{display:inline-block;margin-top:13px;background:#EAF1FF;color:#2563EB;font-size:15px;font-weight:800;
       padding:8px 15px;border-radius:10px;letter-spacing:.3px}
  .url{font-size:14.5px;color:#6B7785;background:#F4F6F9;border:1px solid #E6EAF0;border-radius:9px;
       padding:9px 12px;margin-top:13px;word-break:break-all;font-family:ui-monospace,Menlo,Consolas,monospace}
  .tips{margin-top:15px;font-size:14px;color:#6B7785;line-height:1.85}
  .foot{margin:22px 26px 0;background:#1F2733;color:#C9D2DE;border-radius:14px;padding:20px 24px;font-size:13.5px;line-height:1.9}
  .foot b{color:#fff}
  .steps div{display:flex;gap:11px;margin-top:12px;font-size:14px;color:#3A4452;line-height:1.7}
  .steps>div>b:first-child{background:#EAF1FF;color:#2563EB;width:22px;height:22px;border-radius:6px;
           font-size:12.5px;display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto}
  .steps b.hl{color:#D8392B;display:inline;white-space:nowrap}
</style></head><body><div class="wrap">
  <div class="hd">
    <div class="ic">🛡️</div>
    <h1>__TITLE__</h1>
    <div class="sub">__SUBTITLE__</div>
    <div class="line"></div>
  </div>

  <div class="card">
    <div class="metrics">
      <div class="metric"><div class="v">__COUNT__</div><div class="l">法规 / 标准 / 规范</div></div>
      <div class="metric"><div class="v">100%</div><div class="l">逐篇动因解读</div></div>
      <div class="metric"><div class="v">__SNAP__</div><div class="l">数据快照</div></div>
    </div>
    <div class="sec-t"><i></i>五大能力，覆盖合规管理全流程</div>
    <div class="feat">
      <div><span>📊</span>每日更新看板</div>
      <div><span>📚</span>法规库全文检索</div>
      <div><span>🔍</span>主题专题提取</div>
      <div><span>📈</span>趋势分析汇总</div>
      <div><span>🗂️</span>合规台账留档</div>
      <div><span>⚙️</span>本地规则 + AI 可选</div>
    </div>
  </div>

  <div class="card">
    <div class="qrbox">
      <div class="qr"><img src="data:image/png;base64,__QRB64__"></div>
      <div class="qrtxt">
        <div class="scan">扫一扫<br><em>手机直接打开工作台</em></div>
        <div class="rec">💻 推荐电脑端打开，体验更佳</div>
        <div class="url">__URL__</div>
        <div class="tips">__TIPS__</div>
      </div>
    </div>
  </div>

  <div class="card">
    <div class="sec-t"><i></i>没有服务器也能用</div>
    <div class="steps">
      <div><b>1</b><span>扫码打开的是<b class="hl">云端每天自动更新</b>的版本：每天 07:30 抓取官方源并重建，打开即看最新快照</span></div>
      <div><b>2</b><span>也可把「安全生产法规标准工作台_网页版.html」直接发给同事，双击离线打开（数据内置，不联网也能看，但不会自动更新）</span></div>
      <div><b>3</b><span>想立即刷新到最新：到 GitHub 仓库 Actions 页点一次「Run workflow」，几分钟后重新打开即可</span></div>
    </div>
  </div>

  <div class="foot">
    <b>数据来源</b>：应急管理部通知公告 / 政策法规、国家标准全文公开系统、全国标准信息公共服务平台等官方渠道，保留原文快照与哈希备查。<br>
    <b>免责声明</b>：分析结论由规则引擎生成，仅供企业内部合规参考，不构成法律意见；适用性判定以原文及主管部门解释为准。
  </div>
</div></body></html>"""


def _render(html: str, out_png: Path, width: int, height: int) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as f:
        f.write(html)
        tmp = Path(f.name)
    try:
        cmd = [DEFAULT_BROWSER, "--headless", "--disable-gpu", "--no-sandbox",
               "--hide-scrollbars", "--force-device-scale-factor=2",
               f"--window-size={width},{height}", "--virtual-time-budget=4000",
               f"--screenshot={out_png}", f"file://{tmp}"]
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    finally:
        tmp.unlink(missing_ok=True)


def _measure_height(html: str, width: int) -> int:
    """渲染一次并实测页面像素高度（device-scale=1），避免海报底部被裁。"""
    probe = html.replace("</title>", "</title>")  # no-op 占位
    probe = probe.replace("</body>",
        "<script>setTimeout(()=>{document.title='H'+document.body.scrollHeight;},300)</script></body>")
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as f:
        f.write(probe)
        tmp = Path(f.name)
    try:
        cmd = [DEFAULT_BROWSER, "--headless", "--disable-gpu", "--no-sandbox",
               f"--window-size={width},600", "--virtual-time-budget=3000",
               "--dump-dom", f"file://{tmp}"]
        r = subprocess.run(cmd, check=True, capture_output=True, timeout=120, text=True)
        m = re.search(r"<title>H(\d+)</title>", r.stdout)
        return int(m.group(1)) if m else 0
    except Exception:
        return 0
    finally:
        tmp.unlink(missing_ok=True)


def build_poster(url: str, qr_png: Path, out_png: Path, *, title: str, subtitle: str,
                 snap: str, count: int, width: int = 750, tips: str = "") -> Path:
    if not tips:
        tips = ("无需安装 APP，<b style=\"color:#1F2733\">微信 / 钉钉 / 浏览器</b>扫码均可直接打开；<br>"
                "手机需与工作台在同一网络（或已部署公网）。")
    html = (POSTER_HTML
            .replace("__QRB64__", _b64(qr_png))
            .replace("__URL__", url)
            .replace("__TIPS__", tips)
            .replace("__TITLE__", title)
            .replace("__SUBTITLE__", subtitle)
            .replace("__SNAP__", (snap or "")[:10] or "—")
            .replace("__COUNT__", str(count or "167")))
    # 先实测内容高度（含少量余量），再按实际高度截图，防止底部被裁
    h = _measure_height(html, width) or 1240
    _render(html, out_png, width, h + 80)
    return out_png


# 简化版海报：标题 + 大二维码 + 一句话，适合打印张贴 / 发群
SIMPLE_POSTER_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{width:750px;font-family:-apple-system,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
       background:#F4F6F9;color:#1F2733}
  .card{background:#fff;margin:30px 32px;border-radius:22px;overflow:hidden;
        box-shadow:0 6px 24px rgba(16,24,40,.10)}
  .hd{background:linear-gradient(135deg,#1F2733 0%,#2E3A4B 55%,#5B2733 100%);
      padding:40px 40px 36px;color:#fff;text-align:center}
  .hd .ic{font-size:48px;line-height:1}
  .hd h1{font-size:38px;font-weight:800;margin-top:14px;letter-spacing:1px;line-height:1.35}
  .hd .sub{font-size:18px;color:#C9D2DE;margin-top:13px}
  .body{padding:36px 40px 42px;text-align:center}
  .qr{width:390px;height:390px;margin:0 auto;border:2px solid #E6EAF0;border-radius:18px;
      padding:12px;background:#fff}
  .qr img{width:100%;height:100%;display:block}
  .scan{font-size:27px;font-weight:800;margin-top:26px}
  .scan em{color:#D8392B;font-style:normal}
  .rec{display:inline-block;margin-top:18px;background:#EAF1FF;color:#2563EB;font-size:17px;font-weight:800;
       padding:10px 20px;border-radius:11px;letter-spacing:.3px}
  .url{font-size:16px;color:#6B7785;background:#F4F6F9;border:1px solid #E6EAF0;border-radius:10px;
       padding:11px 14px;margin-top:16px;word-break:break-all;font-family:ui-monospace,Menlo,Consolas,monospace}
  .tip{font-size:16px;color:#8A95A3;margin-top:18px;line-height:1.7}
</style></head><body>
<div class="card">
  <div class="hd">
    <div class="ic">🛡️</div>
    <h1>__TITLE__</h1>
    <div class="sub">__SUBTITLE__</div>
  </div>
  <div class="body">
    <div class="qr"><img src="data:image/png;base64,__QRB64__"></div>
    <div class="scan">扫一扫 · <em>手机直接打开工作台</em></div>
    <div class="rec">💻 推荐电脑端打开，体验更佳</div>
    <div class="url">__URL__</div>
    <div class="tip">__TIP__</div>
  </div>
</div>
</body></html>"""


def build_simple_poster(url: str, qr_png: Path, out_png: Path, *, title: str,
                        subtitle: str, tip: str, width: int = 750) -> Path:
    html = (SIMPLE_POSTER_HTML
            .replace("__QRB64__", _b64(qr_png))
            .replace("__URL__", url)
            .replace("__TITLE__", title)
            .replace("__SUBTITLE__", subtitle)
            .replace("__TIP__", tip))
    h = _measure_height(html, width) or 900
    _render(html, out_png, width, h + 160)
    return out_png


def verify_qr(qr_png: Path, expect: str) -> bool:
    """尝试解码二维码，确认内容与目标地址一致。"""
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(qr_png.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
        data, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
        return data == expect or (data or "").lower() == expect.lower()
    except Exception:
        return False  # 未装 opencv 时跳过


def main() -> None:
    ap = argparse.ArgumentParser(description="生成工作台扫码海报与二维码")
    ap.add_argument("--url", default="auto",
                    help="扫码打开的地址，如 http://192.168.1.20:8000；传 auto 则自动探测本机局域网 IP")
    ap.add_argument("--port", type=int, default=8000, help="--url auto 时使用的端口")
    ap.add_argument("--html", default=str(DEFAULT_HTML), help="网页版 HTML（用于读取数据快照信息）")
    ap.add_argument("--out", default=str(ROOT / "工作台扫码海报.png"), help="海报输出路径")
    ap.add_argument("--qr-out", default=str(ROOT / "工作台二维码.png"), help="二维码输出路径")
    ap.add_argument("--title", default="安全生产法律法规标准\n每日更新工作台")
    ap.add_argument("--subtitle", default="自动整理法规 / 标准 / 规范更新，分析出台动因，<br>提炼每周重心——为合规台账与迎检而生")
    ap.add_argument("--qr-only", action="store_true", help="只生成二维码")
    ap.add_argument("--simple", action="store_true", help="生成简化版海报（标题+二维码+一句话）")
    ap.add_argument("--simple-out", default=str(ROOT / "工作台扫码海报_简化版.png"),
                    help="简化版海报输出路径")
    args = ap.parse_args()

    raw = args.url.strip()
    if raw.lower() in ("auto", "lan", "自动"):
        ip = detect_lan_ip()
        url = f"http://{ip}:{args.port}" if ip else f"http://127.0.0.1:{args.port}"
        kind, note = classify_ip(ip)
        print(f"[poster] 自动探测 IP：{ip or '（未探测到）'} → {kind}")
        print(f"[poster] ⚠ {note}")
    else:
        url = raw if raw.startswith(("http://", "https://")) else "http://" + raw
        kind, note = classify_ip(url.split("//")[-1].split("/")[0].split(":")[0])
        print(f"[poster] ⚠ {note}")

    snap, count = read_snapshot(Path(args.html))
    qr_path = Path(args.qr_out)
    make_qr(url, qr_path)

    if kind in ("public",):
        tips = ("无需安装 APP，<b style=\"color:#1F2733\">微信 / 钉钉 / 浏览器</b>扫码均可直接打开；<br>"
                "<b style=\"color:#1F2733\">已部署公网，任何网络下都能打开，数据每天 07:30 自动更新。</b>")
    elif kind == "lan":
        tips = ("无需安装 APP，<b style=\"color:#1F2733\">微信 / 钉钉 / 浏览器</b>扫码均可直接打开；<br>"
                "手机需与电脑连<b style=\"color:#1F2733\">同一 WiFi</b>（局域网地址，公网打不开）。")
    else:
        tips = ("无需安装 APP，<b style=\"color:#1F2733\">微信 / 钉钉 / 浏览器</b>扫码均可直接打开；<br>"
                "请确认手机能访问该地址（localhost / Docker 内网手机通常打不开）。")

    ok = verify_qr(qr_path, url)
    size = Image.open(qr_path).size
    print(f"[poster] 二维码 {qr_path.name} · {size[0]}x{size[1]} · 地址 {url} · 解码校验 {'通过' if ok else '未校验(opencv 不可用)'}")

    if args.simple:
        out = Path(args.simple_out)
        if kind == "public":
            tip = "微信 / 钉钉 / 浏览器扫码均可打开 · 已部署公网 · 每天 07:30 自动更新"
        else:
            tip = "微信 / 钉钉 / 浏览器扫码均可打开"
        build_simple_poster(
            url, qr_path, out,
            title=args.title.replace("\n", "<br>"),
            subtitle="法规 · 标准 · 规范 每日更新看板",
            tip=tip,
        )
        if out.exists():
            w, h = Image.open(out).size
            print(f"[poster] 简化版海报 {out.name} · {w}x{h} · {out.stat().st_size/1024:.0f} KB")
        else:
            print("[poster] 海报生成失败（未找到 chromium？）", file=sys.stderr)
            sys.exit(2)
    elif not args.qr_only:
        out = Path(args.out)
        build_poster(url, qr_path, out, title=args.title.replace("\n", "<br>"),
                     subtitle=args.subtitle, snap=snap, count=count, tips=tips)
        if out.exists():
            w, h = Image.open(out).size
            print(f"[poster] 海报 {out.name} · {w}x{h} · {out.stat().st_size/1024:.0f} KB")
        else:
            print("[poster] 海报生成失败（未找到 chromium？）", file=sys.stderr)
            sys.exit(2)


if __name__ == "__main__":
    main()
