"""Cut the demo video: screens of the report page, a live run, a paid devnet run and its transaction, with narration.

    python3 docs/make_demo.py <pay-and-run log> <transaction signature> <out.mp4>

The log is the output of agent/pay-and-run.mjs followed by the runner's answer to the same reference sent again. The
report page is captured in headless Chrome with a script that presses Run, so the live runner answers on camera. Each
narration line in docs/demo-script.md is read by macOS say (voice Aman) over its screen; captions sit beside the screen
(this ffmpeg has no drawtext, so slides are rendered as pages).
"""
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OWN_RULE = """{
  "name": "A fresh 6 hour high after a 30% drop in 24 hours",
  "entry": [{"min_age_hours": 48}, {"drop_hours": {"hours": 24, "pct": 0.3}}, {"breakout_hours": 6}],
  "exit": {"take_profit": 0.4, "stop": -0.2, "max_hours": 48}
}"""
SLIDE = """<html><body style="margin:0;width:1920px;height:1080px;background:#0b1220;font-family:-apple-system,Helvetica;
overflow:hidden"><div style="position:absolute;left:40px;top:40px;width:1100px;height:1000px;overflow:hidden;
border-radius:10px;background:#1b1b1b">{screen}</div>
<div style="position:absolute;left:1190px;top:90px;width:690px;color:#fff;font-size:48px;font-weight:700">{title}</div>
<div style="position:absolute;left:1190px;top:180px;width:690px;color:#d8e1f0;font-size:30px;line-height:1.45">{text}</div>
<div style="position:absolute;left:1190px;top:1010px;color:#8a96ad;font-size:22px">Boneyard . Long Tail hackathon,
Trading track . Data by Coingecko API</div></body></html>"""
TERMINAL = """<div style="padding:36px;font:22px/1.5 Menlo,monospace;color:#e6e6e6;white-space:pre-wrap;word-break:break-all">
{text}</div>"""


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, **kw)


def shot(url, out, w, h, budget=60000):
    run(CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={w},{h}",
        f"--virtual-time-budget={budget}", f"--screenshot={out}", url)


def page_with_run(tmp, rule=None):
    """The report page with a script that (optionally) sets the rule and presses Run once it loads."""
    p = (HERE / "index.html").read_text()
    set_rule = f'document.getElementById("rule").value={json.dumps(rule)};' if rule else ""
    js = f'<script>addEventListener("load",()=>setTimeout(()=>{{{set_rule}document.getElementById("run").click()}},300))</script>'
    f = tmp / ("own.html" if rule else "report.html")
    f.write_text(p.replace("</body>", js + "</body>"))
    return f.as_uri()


def window(img, top, left=210, width=860):
    """Show the page column of a full-page screenshot from `top`, scaled to the 1100 px screen."""
    scale = 1100 / width
    return (f'<img src="{img.as_uri()}" style="position:absolute;left:{-left * scale}px;top:{-top * scale}px;'
            f'width:{1280 * scale}px">')


def segments():
    t = (HERE / "demo-script.md").read_text()
    return [(n.strip(" ."), " ".join(x.split())) for n, x in re.findall(r"\*\*([^*]+)\*\*\s*(.+?)(?=\n\n\*\*|\Z)", t, re.S)]


def main():
    log, sig, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    tmp = Path(tempfile.mkdtemp())
    full, own, tx = tmp / "full.png", tmp / "own.png", tmp / "tx.png"
    shot(page_with_run(tmp), full, 1280, 4200)
    shot(page_with_run(tmp, OWN_RULE), own, 1280, 4200)
    shot(f"https://explorer.solana.com/tx/{sig}?cluster=devnet", tx, 1400, 1100, 30000)
    term = TERMINAL.format(text=html.escape(
        "$ node agent/pay-and-run.mjs rules/r2-dip-buy.json --keypair agent.json\n\n" + log.read_text().strip()))
    screens = [
        window(full, 0),
        window(full, 980),
        window(full, 220),
        window(own, 2280),
        term,
        f'<img src="{tx.as_uri()}" style="position:absolute;left:-150px;top:-60px;width:1400px">',
        window(full, 2765),
    ]
    segs = segments()
    assert len(segs) == len(screens), "one narration line per screen"
    parts = []
    for i, ((title, text), screen) in enumerate(zip(segs, screens)):
        voice = tmp / f"v{i}.aiff"
        run("say", "-v", "Aman", "-o", str(voice), text)
        vdur = float(run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(voice),
                         text=True).stdout)
        page = tmp / f"s{i}.html"
        page.write_text(SLIDE.format(screen=screen, title=html.escape(title), text=html.escape(text)))
        slide = tmp / f"s{i}.png"
        shot(page.as_uri(), slide, 1920, 1080, 5000)
        dur = vdur + 0.8
        part = tmp / f"p{i}.mp4"
        run("ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(slide), "-i", str(voice), "-filter_complex",
            "[1:a]apad[a]", "-map", "0:v", "-map", "[a]", "-t", f"{dur}", "-r", "30", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", str(part))
        parts.append(part)
        print(f"{title}: {vdur:.1f}s")
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    run("ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out))
    d = run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out), text=True).stdout
    print(f"{out}: {float(d):.1f}s  (slides kept in {tmp})")


if __name__ == "__main__":
    main()
