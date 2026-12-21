#!/usr/bin/env bash
# Deliberately bad short: 3s dead air up front, 4s gap mid-way, quiet
# audio (-37 LUFS), no burned captions (sidecar SRT only).
set -euo pipefail
cd "$(dirname "$0")"
ffmpeg -y -v error \
 -f lavfi -i "gradients=s=720x1280:c0=0x1a3a5c:c1=0x7a2a6c:c2=0x2a7a5c:c3=0xd98a2b:speed=0.02:seed=42:d=14:r=24" \
 -f lavfi -i "sine=frequency=440:d=14" \
 -filter_complex "[0:v]drawbox=x='300+120*sin(2*PI*t/2)':y='500+200*cos(2*PI*t/3)':w=120:h=120:color=yellow:t=fill,drawtext=text='BAD SHORT':fontsize=64:fontcolor=white:x=(w-text_w)/2:y=180[v];[1:a]volume='if(between(t,3,6)+between(t,10,13),0.18,0)':eval=frame[a]" \
 -map "[v]" -map "[a]" -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest bad-short.mp4
cat > bad-short.srt <<'SRT'
1
00:00:00,180 --> 00:00:06,000
this short starts with dead air

2
00:00:10,000 --> 00:00:13,000
and the audio is way too quiet
SRT
echo "wrote bad-short.mp4 + bad-short.srt"
