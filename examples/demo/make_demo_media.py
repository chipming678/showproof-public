#!/usr/bin/env python3
"""Render terminal demo video + GIF from real output.txt verdicts."""
import os, subprocess, textwrap
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1080, 1920
BG, BAR, FG = (13,17,23), (22,27,34), (230,237,243)
GREEN, RED, YELLOW, CYAN, DIM = (63,185,80),(248,81,73),(210,153,34),(88,166,255),(139,148,158)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FB = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
font = ImageFont.truetype(FONT, 34)
fontb = ImageFont.truetype(FB, 38)
titlef = ImageFont.truetype(FB, 44)

lines = open(os.path.join(HERE,"output.txt")).read().rstrip().split("\n")

def wrap(line, bold=False):
    # Bold rows render at 38px vs 34px regular, so they wrap narrower
    # (46 bold chars overflow the 1080px frame).
    return textwrap.wrap(line, 44 if bold else 46,
                         subsequent_indent="    ") or [""]

def color(line):
    if "[FAIL]" in line or line.startswith("Verdict: FAIL"): return RED
    if "[PASS]" in line or line.startswith("Verdict: PASS"): return GREEN
    if line.startswith("$"): return CYAN
    if line.startswith("==="): return YELLOW
    if line.startswith("Demo verdict"): return GREEN
    if line.startswith("exit code"): return DIM
    return FG

# Build display rows: (text,color,bold)
rows=[]
for ln in lines:
    bold = ln.startswith(("Verdict","===","Demo"))
    for j,part in enumerate(wrap(ln, bold)):
        rows.append((part, color(ln), bold))

def frame(n_visible, stamp=None):
    img = Image.new("RGB",(W,H),BG); d=ImageDraw.Draw(img)
    d.rectangle([0,0,W,110],fill=BAR)
    for i,c in enumerate([(255,95,86),(255,189,46),(39,201,63)]):
        d.ellipse([40+i*56,38,72+i*56,70],fill=c)
    d.text((230,32),"showproof — demo",font=titlef,fill=FG)
    y=150; lh=48
    # scroll: keep last 34 rows visible
    vis=rows[:n_visible][-30:]
    for text,c,b in vis:
        d.text((48,y),text,font=fontb if b else font,fill=c); y+=lh
    d.text((48,y),"█",font=font,fill=GREEN)
    if stamp:
        txt,col=stamp
        d.rounded_rectangle([240,H-330,W-240,H-180],radius=24,outline=col,width=8,fill=BG)
        tw=d.textlength(txt,font=titlef)
        d.text(((W-tw)/2,H-282),txt,font=titlef,fill=col)
    return img

# Timeline: reveal rows, pause on FAIL verdict and final PASS
fail_idx = next(i for i,r in enumerate(rows) if r[0].startswith("Verdict: FAIL"))+1
frames=[]  # (image, duration_s)
for i in range(1,len(rows)+1):
    dur=0.45
    stamp=None
    if i==fail_idx: dur=2.2; stamp=("✗  NOT DONE",RED)
    if i==len(rows): dur=3.0; stamp=("✓  RECEIPT: PASS",GREEN)
    frames.append((frame(i,stamp),dur))
frames.insert(0,(frame(0),0.8))

tmp=os.path.join(HERE,".frames"); os.makedirs(tmp,exist_ok=True)
with open(os.path.join(tmp,"list.txt"),"w") as f:
    for i,(img,dur) in enumerate(frames):
        p=os.path.join(tmp,f"f{i:03d}.png"); img.save(p)
        f.write(f"file '{p}'\nduration {dur}\n")
    f.write(f"file '{os.path.join(tmp,f'f{len(frames)-1:03d}.png')}'\n")

mp4=os.path.join(HERE,"demo.mp4"); gif=os.path.join(HERE,"demo.gif")
subprocess.run(["ffmpeg","-y","-f","concat","-safe","0","-i",os.path.join(tmp,"list.txt"),
 "-vf","fps=30,format=yuv420p","-c:v","libx264","-preset","veryfast","-crf","20",
 "-movflags","+faststart",mp4],check=True,capture_output=True)
subprocess.run(["ffmpeg","-y","-i",mp4,"-vf","fps=8,scale=540:960:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=bayer",gif],check=True,capture_output=True)
print(mp4, os.path.getsize(mp4)); print(gif, os.path.getsize(gif))
