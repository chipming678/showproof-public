# Demo: catch the lie

`fake.claim.json` and `real.claim.json` make the identical claim with
identical checks (proof strength 98/100): video dimensions/duration/
frame, full-size non-blank frame, caption lines, audible voice track,
and an ffprobe command confirming codecs and render size, all under a
freshness limit. The fake agent's `fake/final.mp4` is black and silent,
its frame is blank, and its captions file is empty. The real agent's
`real/` files are genuine. Same claim: fake FAILs 0/5, real PASSes 5/5.

```bash
./demo.sh   # fake must FAIL (exit 1), real must PASS (exit 0)
```

Captured output: `output.txt`. Terminal demo video/GIF (`demo.mp4`,
`demo.gif`) are rendered from `output.txt` by `make_demo_media.py`.
Assets are synthetic, generated locally with ffmpeg lavfi.
