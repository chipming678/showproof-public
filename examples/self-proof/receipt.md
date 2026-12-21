## ✅ showproof receipt: PASS (7/7 checks passed)

**Task:** showproof proves itself

**Proof strength: 90/100 (excellent) next:max-age-1d~+9**

**Does not prove:**

- Not checked: sound of final.mp4 (add an audio check).
- Passing tests do not prove the tests cover the change or assert the right thing.
- Video checks prove the container, duration and sampled frames as asserted, not that the content is correct or watchable throughout.
- Visual checks prove pixels and dimensions as asserted, not that the design is good or any text in the image is correct (no OCR).
- The named agent is self-declared in the claim, not independently verified.
- This PASS covers only the checks listed, at the time they ran; anything not checked is not proved.

| Check | Type | Result | Detail |
|---|---|---|---|
| full test suite passes (16 sequential resumable shards) | command | ✅ PASS | evidence verified (168.17s) |
| demo catches the lie: fake claim FAILs, real claim PASSes | command | ✅ PASS | evidence verified (12.20s) |
| CLI runs from this checkout and reports its version | command | ✅ PASS | evidence verified (99ms) |
| agent skill exists with the hard rule | file | ✅ PASS | evidence verified (5ms) |
| README carries the promise | file | ✅ PASS | evidence verified (6ms) |
| demo visual evidence is real, not blank | image | ✅ PASS | evidence verified (553ms) |
| demo real video is vertical with audio and a non-blank frame | video | ✅ PASS | evidence verified (4.60s) |

**Evidence:**

- [SKILL.md](evidence/SKILL.md)
- [README.md](evidence/README.md)
![Extracted frame](check-5/image-frame.png)
- [final.mp4](evidence/final.mp4)
![Extracted frame](check-6/frame-final.jpg)

_Checked 2026-12-21T08:19:11Z · claim sha256 `d8f8c5763ee255dd…` · Done isn't done until there's a receipt._
