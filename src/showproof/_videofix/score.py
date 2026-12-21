"""The slop score: measurable checks, pass/warn/fail, 0-100.

Thresholds from research/07-ai-tells-retention.md. Ten checks are
auto-fixable by `slopgone fix`; the rest are detect-and-report.

Two profiles. ``speech`` (default) is calibrated for narrated shorts:
hook delay, dead air, longest gap, end tail and captions carry 52 of
126 points, so silence is expensive. That directly fights the
audio-taste rules for restrained SFX-only work (research/
swarm-fix-2-sfx.md: silence ratio >=0.3, few onsets, no forced
finale): measured 2026-12-14, the owner-approved SFX scraps scored
52 (junk-01, 77% silence), 61 (junk-02) and 73 (lemo-test) under
speech — "needs work"/"close", never post-ready — while a
wall-to-wall music bed or forced SFX would have *gained* those
points. ``sfx`` is the opt-in profile for declared SFX-only /
restrained work: speech-timing and caption checks are skipped
(silence is intentional; bound it with an ``audio`` check's
min/max_silence_ratio, max_events_per_second, end-spike fields),
and loudness is judged on a sparse-SFX window instead of the -14
feed norm, because integrated LUFS over mostly-silence is dragged
down by the silence itself — hitting -14 would mean blasting each
event. Everything else (peak, frozen, black, format, fps, visual
change, anti-metronome) is judged identically. The profile is
declared by the claim author and recorded in the receipt, the same
trust model as ``captions_burned``. Unmeasured is not passed:
under speech a missing audio track fails every speech leg and
missing captions fail theirs (a silent, captionless clip scored
100 post-ready when those legs skipped out of the denominator,
loop-124); soft subtitle tracks are measured by analyze, and
HDR (PQ/HLG/Dolby Vision) caps below post-ready -- fix tonemaps
to SDR bt709, so post-ready means SDR. Nothing here detects speech:
hook-delay measures the first sustained non-silent sound
(traffic and birdsong included; a click then dead air is not
a hook, loop-191), dead-air/longest-gap/end-tail measure
silence. Soft-subtitle coverage intersects cue time with
speech (captions over silence cover nothing), and a
materially frozen picture caps below post-ready like a
materially black one.
Under ``speech`` those are speech timings only because the author
declared the track is narration.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .analyze import Analysis
from .probe import video_extension_mismatch


@dataclass
class Check:
    name: str
    status: str          # pass | warn | fail | skip
    points: float
    max_points: float
    detail: str
    fixable: bool = False


def _grade(value, good, ok, invert=False):
    if invert:
        return "pass" if value <= good else "warn" if value <= ok else "fail"
    return "pass" if value >= good else "warn" if value >= ok else "fail"


PROFILES = ("speech", "sfx")


def evaluate_cap_legs(metrics: dict, profile: str = "speech",
                      duration: float = 0.0, has_audio: bool = True,
                      has_video: bool = True):
    """Zero-weight cap legs (swarm3): (legs, cap).

    legs is [(name, status, detail)]; cap is 64, 84 or None.
    A constant sine/pad/steady-noise bed under a test pattern
    scored 80, 90 with declared captions, 100 after loudnorm
    fix -- no weighted leg asks whether the declared speech
    varies like speech or the picture is a colour chart.
    Speech syllables modulate both the 25ms RMS envelope and
    the spectral centroid over active windows; a tone, pad or
    steady noise modulates neither (measured: sine env_cv
    0.01/cent_cv 0.05, pad 0.02/0.07, white noise 0.05/0.03,
    speech-like bursts 0.55/0.4+, speech over a music bed
    0.54/0.9). Both flat fails and caps below "close" (64);
    one flat-ish warns and caps below post-ready (84) -- the
    warn is OR, not XOR: env 0.10 with cent 0.05 is more
    bed-like, not less, than either alone. Test pattern:
    mean saturation >0.85 AND >=150 unique quantized colours
    (testsrc2 0.98/~570; honest flat animation ~0.5/~50;
    a saturated gradient has the saturation but ~30 colours,
    noise the colours but 0.16 saturation) fails at cap 84
    under both profiles. Unmeasured metrics skip, never cap.
    Shared with checks.py so an external engine that does not
    know these legs gets the same caps (parity rule)."""
    legs = []
    cap = None

    def apply(new_cap):
        nonlocal cap
        cap = new_cap if cap is None else min(cap, new_cap)

    env = metrics.get("audio_env_cv")
    cent = metrics.get("audio_centroid_cv")
    if profile == "speech" and has_audio and duration >= 3.0:
        if env is None or cent is None \
                or not math.isfinite(env) \
                or not math.isfinite(cent):
            legs.append(("speech-presence", "skip",
                         "envelope/centroid variation unmeasured "
                         "(under 1s of active audio or decode "
                         "failure); not judged"))
        elif env < 0.08 and cent < 0.10:
            apply(64)
            legs.append(("speech-presence", "fail",
                         f"declared speech does not vary like "
                         f"speech: envelope CV {env:.3f} and "
                         f"spectral-centroid CV {cent:.3f} over "
                         f"active windows (a constant tone, pad "
                         f"or steady noise bed; speech modulates "
                         f"both) (score capped at 64)"))
        elif env < 0.15 or cent < 0.10:
            apply(84)
            legs.append(("speech-presence", "warn",
                         f"declared speech varies weakly: "
                         f"envelope CV {env:.3f}, spectral-"
                         f"centroid CV {cent:.3f} over active "
                         f"windows (one signal is bed-flat; "
                         f"speech modulates both) "
                         f"(score capped below post-ready)"))
        else:
            legs.append(("speech-presence", "pass",
                         f"envelope CV {env:.3f}, spectral-"
                         f"centroid CV {cent:.3f} over active "
                         f"windows: sound varies like speech"))
    sat = metrics.get("picture_saturation")
    uniq = metrics.get("picture_unique_colors")
    if has_video and duration >= 2.0:
        if sat is None or uniq is None \
                or not math.isfinite(sat) \
                or not math.isfinite(uniq):
            legs.append(("test-pattern", "skip",
                         "saturation/colour census unmeasured; "
                         "not judged"))
        elif sat > 0.85 and uniq >= 150:
            apply(84)
            legs.append(("test-pattern", "fail",
                         f"picture is a test pattern: mean "
                         f"saturation {sat:.2f} with {uniq:.0f} "
                         f"unique quantized colours at 2fps "
                         f"180x320 (a colour chart, not a film) "
                         f"(score capped below post-ready)"))
        else:
            legs.append(("test-pattern", "pass",
                         f"mean saturation {sat:.2f}, {uniq:.0f} "
                         f"unique quantized colours: not a "
                         f"test pattern"))
    # Sound-to-visible sync, WARN ONLY: honest event-tied work
    # correlates weakly, so no cap and no fail -- warn only on
    # a strong correlation at a clearly nonzero lag (sound
    # events match picture events, shifted). Quiet/continuous
    # work has too few distinct events and skips.
    if has_audio and has_video and duration >= 4.0:
        corr = metrics.get("sync_correlation")
        best = metrics.get("sync_best_correlation")
        lag = metrics.get("sync_best_lag_seconds")
        a_ev = metrics.get("sync_audio_events")
        v_ev = metrics.get("sync_visual_events")
        if corr is None or best is None or lag is None:
            legs.append(("sound-sync", "skip",
                         "too few distinct sound/picture events "
                         f"({a_ev} sound, {v_ev} picture) or "
                         "unmeasured; quiet/continuous work is "
                         "not judged for sync"))
        elif best >= 0.5 and abs(lag) >= 0.75 and corr < 0.2:
            legs.append(("sound-sync", "warn",
                         f"sound events match picture events "
                         f"shifted by {lag:+.1f}s (correlation "
                         f"{best:.2f} at that lag vs {corr:.2f} "
                         f"at zero; {a_ev} sound / {v_ev} "
                         f"picture events) -- check A/V sync; "
                         f"warn only, score unchanged"))
        elif corr >= 0.3:
            legs.append(("sound-sync", "pass",
                         f"sound/picture event correlation "
                         f"{corr:.2f} at zero lag ({a_ev} sound "
                         f"/ {v_ev} picture events)"))
        else:
            legs.append(("sound-sync", "skip",
                         f"no clear sync or offset pattern "
                         f"(zero-lag correlation {corr:.2f}, "
                         f"best {best:.2f} at {lag:+.1f}s); "
                         f"not judged"))
    # Visual-quality legs (vis/dec17-3), ALL warn-only and
    # zero-weight like sound-sync: they name the polish defects
    # a PASS used to hide (label clipped at the frame edge,
    # washed-out contrast, subject stuck centre-frame or tiny,
    # jump-and-hold judder, one-scene monotony) without capping
    # honest looks a deterministic metric cannot convict
    # (full-bleed texture, talking head, fog, animation on
    # twos/threes). Calibration in analyze.py
    # _visual_quality_metrics / _parse_frame_timing.
    def _num(field_name):
        value = metrics.get(field_name)
        return value if value is not None \
            and math.isfinite(value) else None

    if has_video and duration >= 2.0:
        edge = _num("edge_detail_ratio")
        persist = _num("edge_persistent_ratio")
        if edge is None or persist is None:
            legs.append(("edge-clipping", "skip",
                         "edge detail unmeasured; not judged"))
        elif edge >= 0.008 or (persist >= 0.03
                               and edge >= 0.004):
            # Persistent border detail alone is not clipping:
            # a static starfield / full-bleed glow keeps border
            # cells detailed in every sample while the outer
            # 4px carry almost no strong gradient (rematch-4
            # trailer: edge-detail 0.001, persistent 8% -- a
            # false warn the builder had to drop the bound
            # for). Clipped text strokes put strong gradients
            # in the outer band itself (calibration 0.016), so
            # persistence only counts with real edge detail.
            legs.append(("edge-clipping", "warn",
                         f"persistent detail touches the frame "
                         f"edge (edge-detail {edge:.3f}, "
                         f"{persist:.0%} of border cells detailed "
                         f"in most samples): labels/text may be "
                         f"clipped or outside safe margins -- "
                         f"check the frame edges; warn only, "
                         f"score unchanged"))
        else:
            legs.append(("edge-clipping", "pass",
                         f"edge-detail {edge:.3f}, persistent "
                         f"border detail {persist:.0%}: nothing "
                         f"persistent is clipped at the edges"))
        contrast = _num("contrast_range")
        if contrast is None:
            legs.append(("contrast", "skip",
                         "contrast range unmeasured; not judged"))
        elif contrast < 48:
            legs.append(("contrast", "warn",
                         f"luma contrast range {contrast:.0f} "
                         f"levels (brightest/darkest 0.5% means): "
                         f"subject and backdrop barely separate "
                         f"-- washed-out or low-contrast grade; "
                         f"warn only, score unchanged"))
        else:
            legs.append(("contrast", "pass",
                         f"luma contrast range {contrast:.0f} "
                         f"levels: subject separates from backdrop"))
        travel = _num("subject_travel")
        zones = _num("subject_zones")
        area = _num("subject_area_ratio")
        samples = _num("subject_motion_samples")
        if not samples:
            legs.append(("subject-travel", "skip",
                         "no subject motion samples; frozen/"
                         "visual-change legs judge stillness"))
        elif (travel is not None and travel < 0.12
              and zones is not None and zones <= 1) \
                or (area is not None and area < 0.003):
            legs.append(("subject-travel", "warn",
                         f"motion centroid travels "
                         f"{travel if travel is None else round(travel, 2)} "
                         f"of the frame across {zones} of 9 zones, "
                         f"changed area "
                         f"{area if area is None else round(area * 100, 2)}% "
                         f"per sample: subject may be stuck "
                         f"centre-frame or too small to read -- "
                         f"intentional talking-head/static framing "
                         f"can ignore; warn only, score unchanged"))
        else:
            legs.append(("subject-travel", "pass",
                         f"motion centroid travels "
                         f"{travel if travel is None else round(travel, 2)} "
                         f"of the frame across {zones} of 9 zones, "
                         f"changed area "
                         f"{area if area is None else round(area * 100, 2)}% "
                         f"per sample"))
        dup = _num("duplicate_frame_ratio")
        diff_cv = _num("motion_diff_cv")
        if dup is None or diff_cv is None:
            legs.append(("motion-smoothness", "skip",
                         "frame-diff series unmeasured; "
                         "not judged"))
        elif dup >= 0.60 and diff_cv >= 0.15:
            legs.append(("motion-smoothness", "warn",
                         f"{dup:.0%} duplicated frames with "
                         f"uneven active frame diffs (CV "
                         f"{diff_cv:.2f}): jump-and-hold judder "
                         f"rather than smooth motion or even "
                         f"animation on twos/threes; warn only, "
                         f"score unchanged"))
        else:
            legs.append(("motion-smoothness", "pass",
                         f"{dup:.0%} duplicated frames, active "
                         f"frame-diff CV {diff_cv:.2f}: motion "
                         f"steps are even"))
        palette = _num("scene_palette_variety")
        structural = _num("structural_max_diff")
        if duration < 12.0:
            legs.append(("scene-variety", "skip",
                         "under 12s; scene variety not judged"))
        elif palette is None or structural is None:
            legs.append(("scene-variety", "skip",
                         "palette/structure unmeasured; "
                         "not judged"))
        elif palette <= 1 and structural < 0.25:
            legs.append(("scene-variety", "warn",
                         f"one dominant palette and edge "
                         f"structure barely changes (max diff "
                         f"{structural:.2f}) over {duration:.0f}s: "
                         f"single-scene monotony -- consider "
                         f"scene/prop variety; warn only, "
                         f"score unchanged"))
        else:
            legs.append(("scene-variety", "pass",
                         f"{palette:.0f} dominant palette(s), "
                         f"structural max diff {structural:.2f}"))
        collision_ratio = _num("label_collision_frame_ratio")
        if collision_ratio is None:
            legs.append(("label-collision", "skip",
                         "label detail unmeasured; not judged"))
        elif collision_ratio >= 0.30:
            legs.append(("label-collision", "warn",
                         f"text-like detail components collide "
                         f"in {collision_ratio:.0%} of sampled "
                         f"frames: labels may overlap each "
                         f"other or stack closer than a line "
                         f"height -- check label placement; "
                         f"warn only, score unchanged"))
        else:
            legs.append(("label-collision", "pass",
                         f"label collisions in "
                         f"{collision_ratio:.0%} of sampled "
                         f"frames"))
        rich_score = _num("aesthetic_richness_score")
        hues = _num("aesthetic_palette_hues")
        harmony = _num("aesthetic_palette_harmony")
        if rich_score is None:
            legs.append(("aesthetic-richness", "skip",
                         "aesthetic richness unmeasured; "
                         "not judged"))
        elif rich_score < 35 or (
                hues is not None and hues >= 4
                and harmony is not None and harmony < 0.30):
            legs.append(("aesthetic-richness", "warn",
                         f"aesthetic richness {rich_score:.0f}/100 "
                         f"({hues} hue families, harmony "
                         f"{harmony}): picture may look plain/flat "
                         f"or garish/clashing -- deliberate "
                         f"minimalism can ignore; warn only, "
                         f"score unchanged"))
        else:
            legs.append(("aesthetic-richness", "pass",
                         f"aesthetic richness {rich_score:.0f}/100 "
                         f"({hues} hue families, harmony "
                         f"{harmony}): palette/subject/composition "
                         f"read as deliberate"))
        intrusion_ratio = _num("subtitle_intrusion_ratio")
        if intrusion_ratio is None:
            legs.append(("subtitle-safe-zone", "skip",
                         "subtitle-zone detail unmeasured; "
                         "not judged"))
        elif intrusion_ratio >= 0.30:
            legs.append(("subtitle-safe-zone", "warn",
                         f"detail crosses into the bottom "
                         f"subtitle safe zone in "
                         f"{intrusion_ratio:.0%} of sampled "
                         f"frames: a label may touch the "
                         f"subtitle band -- keep labels above "
                         f"it or captions fully inside it; "
                         f"warn only, score unchanged"))
        else:
            legs.append(("subtitle-safe-zone", "pass",
                         f"subtitle-zone crossings in "
                         f"{intrusion_ratio:.0%} of sampled "
                         f"frames"))
        # Beauty legs (beauty/dec18-5), warn-only like the
        # visual legs above: proof is the floor, not the
        # ceiling -- these name plain/garish/flat extremes
        # (monochrome or rainbow palette, speck/huge subject,
        # centre-locked composition, teleport easing, flat
        # backdrop, missing title reveal) without convicting
        # intentional minimalism, monochrome grades, cold
        # opens or talking heads. Calibration in analyze.py
        # _visual_quality_metrics; synthetic plain/rich/garish
        # clips in tests/test_beauty_video_dec18.py.
        hue_bins = _num("palette_hue_bins")
        palette_sat = _num("palette_saturation")
        if hue_bins is None:
            legs.append(("palette-richness", "skip",
                         "hue census unmeasured (too few "
                         "saturated pixels); not judged"))
        elif hue_bins <= 1:
            legs.append(("palette-richness", "warn",
                         f"palette uses {hue_bins:.0f} hue "
                         f"family (mean saturation "
                         f"{palette_sat if palette_sat is None else round(palette_sat, 2)}): "
                         f"near-monochrome picture -- "
                         f"intentional mono grades can ignore; "
                         f"warn only, score unchanged"))
        elif hue_bins >= 8 and palette_sat is not None \
                and palette_sat > 0.65:
            legs.append(("palette-richness", "warn",
                         f"palette uses {hue_bins:.0f} hue "
                         f"families at mean saturation "
                         f"{palette_sat:.2f}: saturated rainbow "
                         f"-- garish rather than rich; warn "
                         f"only, score unchanged"))
        else:
            legs.append(("palette-richness", "pass",
                         f"palette uses {hue_bins:.0f} hue "
                         f"families at mean saturation "
                         f"{palette_sat if palette_sat is None else round(palette_sat, 2)}"))
        scale_h = _num("subject_scale_height_ratio")
        scale_a = _num("subject_scale_area_ratio")
        if scale_h is None:
            legs.append(("subject-scale", "skip",
                         "foreground scale unmeasured; "
                         "not judged"))
        elif scale_h < 0.04 or scale_h > 0.85:
            legs.append(("subject-scale", "warn",
                         f"subject spans {scale_h:.0%} of "
                         f"frame height (bbox area "
                         f"{scale_a if scale_a is None else round(scale_a * 100)}%): "
                         f"{'a speck -- scale the subject up' if scale_h < 0.04 else 'fills the frame -- give it breathing room'}; "
                         f"warn only, score unchanged"))
        else:
            legs.append(("subject-scale", "pass",
                         f"subject spans {scale_h:.0%} of "
                         f"frame height (bbox area "
                         f"{scale_a if scale_a is None else round(scale_a * 100)}%)"))
        center_lock = _num("composition_center_lock_ratio")
        thirds = _num("composition_thirds_distance")
        if center_lock is None:
            legs.append(("composition-thirds", "skip",
                         "foreground centroid unmeasured; "
                         "not judged"))
        elif center_lock >= 0.8:
            legs.append(("composition-thirds", "warn",
                         f"subject centroid sits dead-centre "
                         f"in {center_lock:.0%} of samples "
                         f"(median thirds distance "
                         f"{thirds if thirds is None else round(thirds, 2)}): "
                         f"centre-locked composition -- "
                         f"talking-head/static framing can "
                         f"ignore; warn only, score unchanged"))
        else:
            legs.append(("composition-thirds", "pass",
                         f"centre-locked in {center_lock:.0%} "
                         f"of samples, median thirds distance "
                         f"{thirds if thirds is None else round(thirds, 2)}"))
        jerk = _num("easing_jerk_ratio")
        if jerk is None:
            legs.append(("easing", "skip",
                         "centroid speed series unmeasured; "
                         "not judged"))
        elif jerk > 4.0:
            legs.append(("easing", "warn",
                         f"subject acceleration spikes to "
                         f"{jerk:.1f}x median speed: teleport/"
                         f"jump easing rather than a smooth "
                         f"ease -- check keyframe spacing; "
                         f"warn only, score unchanged"))
        else:
            legs.append(("easing", "pass",
                         f"max acceleration {jerk:.1f}x "
                         f"median speed: easing is smooth"))
        depth_bands = _num("depth_detail_bands")
        bg_detail = _num("depth_background_detail_ratio")
        parallax = _num("depth_parallax_ratio")
        if depth_bands is None and bg_detail is None:
            legs.append(("depth-layers", "skip",
                         "backdrop detail unmeasured; "
                         "not judged"))
        elif (bg_detail is not None and bg_detail < 0.005
              and (depth_bands is None or depth_bands <= 1)) \
                or (depth_bands is not None
                    and depth_bands <= 1
                    and (parallax is None or parallax < 0.02)):
            legs.append(("depth-layers", "warn",
                         f"backdrop detail "
                         f"{bg_detail if bg_detail is None else round(bg_detail * 100, 2)}% "
                         f"across {depth_bands} band(s), "
                         f"parallax ratio "
                         f"{parallax if parallax is None else round(parallax, 2)}: "
                         f"flat backdrop, no depth layers -- "
                         f"intentional flat design can ignore; "
                         f"warn only, score unchanged"))
        else:
            legs.append(("depth-layers", "pass",
                         f"backdrop detail "
                         f"{bg_detail if bg_detail is None else round(bg_detail * 100, 2)}% "
                         f"across {depth_bands} band(s), "
                         f"parallax ratio "
                         f"{parallax if parallax is None else round(parallax, 2)}"))
        title_peak = _num("title_detail_peak_ratio")
        title_reveal = _num("title_reveal_ratio")
        if duration < 4.0 or title_peak is None:
            legs.append(("title-reveal", "skip",
                         "opening title detail unmeasured "
                         "(short clip or long-clip sampling); "
                         "not judged"))
        elif title_peak < 0.002:
            legs.append(("title-reveal", "warn",
                         f"no title-like detail in the first "
                         f"4s (peak detail "
                         f"{title_peak * 100:.2f}% of frame): "
                         f"no title reveal -- intentional cold "
                         f"opens can ignore; warn only, score "
                         f"unchanged"))
        else:
            legs.append(("title-reveal", "pass",
                         f"title detail peaks at "
                         f"{title_peak * 100:.2f}% of frame in "
                         f"the first 4s (reveal growth "
                         f"{title_reveal if title_reveal is None else round(title_reveal * 100, 2)}%)"))
    return legs, cap


def score(analysis: Analysis, caption_coverage: float | None = None,
          captions_burned: bool = False, profile: str = "speech") -> dict:
    if profile not in PROFILES:
        raise ValueError(f"unknown score profile {profile!r} "
                         f"(want one of {', '.join(PROFILES)})")
    sfx = profile == "sfx"
    info = analysis.info
    # Non-finite measurements must fail their leg honestly, never
    # slip through comparisons (every NaN comparison is False, so
    # a NaN fps/motion/loudness read as "not failing") and never
    # print as nan%/500% in the receipt (loop-54).
    duration = info.duration if math.isfinite(info.duration or 0) \
        else 0.0
    fps = info.fps if math.isfinite(info.fps or 0) else 0.0
    checks: list[Check] = []

    def add(name, status, weight, detail, fixable=False):
        frac = {"pass": 1.0, "warn": 0.5, "fail": 0.0, "skip": None}[status]
        checks.append(Check(name, status,
                            0.0 if frac is None else weight * frac,
                            0.0 if frac is None else weight,
                            detail, fixable))

    # Audible-band honesty (loop-203): silencedetect/loudnorm
    # measure energy, not audibility -- a 19kHz tone, a 5Hz
    # tone and pure DC each scored 90 post-ready (no silence,
    # LUFS in range) while a viewer hears nothing. The audio
    # check has judged out-of-band energy since loop-17; the
    # score now fails the same legs a silent track fails and
    # caps like missing coverage. Quiet audible content padded
    # to target LUFS by ultrasonic energy (audible mean -38 dB,
    # LUFS -14.6) is the softer form: the loudness leg is
    # downgraded to what the audible band alone proves.
    inaudible = bool(getattr(analysis, "audio_out_of_band", False))
    mean_db = getattr(analysis, "mean_volume_db", None)
    audible_db = getattr(analysis, "audible_mean_db", None)
    padded = (
        mean_db is not None and audible_db is not None
        and math.isfinite(mean_db) and mean_db > -60
        and (not math.isfinite(audible_db)
             or mean_db - audible_db > 15))
    inaudible_detail = (
        "audio energy is outside the 15Hz-17kHz audible band "
        f"(full-band mean {mean_db} dB, audible-band mean "
        f"{audible_db} dB): ultrasonic/infrasonic/DC content "
        "is not sound a viewer hears")

    # Stereo honesty (loop-217): antiphase stereo (R = -L)
    # measured in-range LUFS per channel and scored 95
    # post-ready while cancelling to silence on mono playback
    # (phone speaker, mono fold-down); a dead right channel
    # scored the same with one earbud silent. Mono fold-down
    # collapsing >15 dB below the full-band mean is
    # cancellation, not wide stereo (legit wide mixes fold
    # down within ~6 dB); a stereo channel >25 dB under its
    # partner is dead, not panned. Stereo only: quiet 5.1
    # surrounds are legit. Cancellation caps like inaudible
    # (mono viewers hear nothing); a dead channel caps below
    # post-ready.
    mono_db = getattr(analysis, "mono_mean_db", None)
    channel_rms = list(getattr(analysis, "channel_rms_db", [])
                       or [])
    stereo = getattr(info, "channels", 0) == 2 \
        or len(channel_rms) == 2
    mono_cancel = bool(
        stereo and mean_db is not None and math.isfinite(mean_db)
        and mean_db > -60 and mono_db is not None
        and (not math.isfinite(mono_db)
             or mono_db < mean_db - 15))
    dead_channel = False
    if stereo and len(channel_rms) == 2 \
            and all(v is not None for v in channel_rms):
        loudest = max(channel_rms)
        quietest = min(channel_rms)
        dead_channel = bool(
            math.isfinite(loudest) and loudest > -50
            and (not math.isfinite(quietest)
                 or quietest < loudest - 25))
    channel_fault = ""
    if mono_cancel:
        channel_fault = (
            f"stereo cancels in mono fold-down (full-band mean "
            f"{mean_db:.1f} dB, mono mean "
            f"{mono_db if mono_db is None or not math.isfinite(mono_db) else round(mono_db, 1)} "
            f"dB): antiphase channels are silence on mono "
            f"playback, however in-range the LUFS reads")
    elif dead_channel:
        channel_fault = (
            f"one stereo channel is dead (channel RMS "
            f"{[round(v, 1) if v is not None and math.isfinite(v) else '-inf' for v in channel_rms]} "
            f"dB): one earbud/speaker silent is not stereo")

    # Speech timing checks only mean something for speech. Under the
    # sfx profile silence is the design, not dead air: skip all three
    # (the claim's audio check bounds the silence instead).
    if sfx:
        for name, weight in (("hook-delay", 12), ("dead-air", 12),
                             ("longest-gap", 8)):
            add(name, "skip", weight,
                "sfx profile: no speech expected, silence is "
                "intentional (bound it with an audio check)")
    elif inaudible:
        for name, weight in (("hook-delay", 12), ("dead-air", 12),
                             ("longest-gap", 8)):
            add(name, "fail", weight, inaudible_detail)
    elif not info.has_audio:
        # Speech profile declares narration; no track at all is
        # not an exemption. Skipping these legs (and loudness,
        # peak, end-tail, captions) shrank the denominator until
        # a silent clip scored 100 post-ready (loop-124). The
        # sfx profile already failed missing audio this way.
        for name, weight in (("hook-delay", 12), ("dead-air", 12),
                             ("longest-gap", 8)):
            add(name, "fail", weight,
                "speech profile but no audio track: declared "
                "narration is missing (declare profile sfx for "
                "intentionally silent/SFX-only work)")
    else:
        delay = analysis.first_sound_at
        add("hook-delay", _grade(delay, 0.5, 1.5, invert=True), 12,
            f"first sound at {delay:.2f}s (want <=0.5s; sound onset, "
            f"not detected speech -- declare profile sfx if no "
            f"speech is expected)", fixable=True)
        ratio = analysis.silence_ratio
        if not math.isfinite(ratio):
            ratio = 1.0
        add("dead-air", _grade(ratio, 0.08, 0.18, invert=True), 12,
            f"{ratio:.0%} silence (want <=8%)", fixable=True)
        longest = max((s.duration for s in analysis.silences), default=0.0)
        add("longest-gap", _grade(longest, 0.6, 1.2, invert=True), 8,
            f"longest pause {longest:.2f}s (want <=0.6s)", fixable=True)

    # Loudness vs feed norm -14 LUFS (speech). SFX profile: sparse
    # event-tied sound integrates far below -14 by construction
    # (junk-01 -19.8, junk-02 -20.5, lemo -15.8 LUFS, all deliberate),
    # so pass -24..-8, warn to -30 / -5, fail beyond — a silent or
    # near-silent track (-inf) still fails, and missing audio fails
    # instead of skipping: an SFX-only claim with no sound is broken,
    # not exempt.
    lufs = analysis.integrated_lufs
    if lufs is not None and math.isnan(lufs):
        lufs = None

    def _padded_status(status, pass_low, warn_low):
        """Downgrade a LUFS pass/warn the audible band cannot prove.

        Audible-band mean (RMS dBFS) + 4 dB is a generous upper
        bound on audible LUFS: K-weighting moves in-band
        content a few dB from its RMS mean (sine ~-1 dB,
        noise ~+3 dB). Below the warn edge the leg fails;
        below the pass edge it warns.
        """
        if not padded or status == "fail" or audible_db is None:
            return status
        audible_lufs_upper = audible_db + 4 \
            if math.isfinite(audible_db) else float("-inf")
        if audible_lufs_upper < warn_low:
            return "fail"
        if audible_lufs_upper < pass_low:
            return "warn"
        return status

    if inaudible:
        add("loudness", "fail", 12, inaudible_detail)
    elif channel_fault:
        add("loudness", "fail", 12, channel_fault
            + (" (score capped: mono playback is silent)"
               if mono_cancel else
               " (score capped below post-ready)"))
    elif sfx:
        if not info.has_audio or lufs is None:
            add("loudness", "fail", 12,
                "sfx profile but no audio measured: SFX-only work "
                "must still have audible, event-tied sound")
        else:
            status = ("pass" if -24 <= lufs <= -8 else
                      "warn" if -30 <= lufs <= -5 else "fail")
            status = _padded_status(status, -24, -30)
            add("loudness", status, 12,
                f"{lufs:.1f} LUFS (sfx profile: want -24..-8, "
                f"sparse SFX integrates below the -14 feed norm"
                + (f"; audible-band mean {audible_db} dB -- "
                   "out-of-band energy pads the measurement"
                   if padded else "") + ")",
                fixable=True)
    elif lufs is None:
        add("loudness", "fail", 12,
            "no audio measured: speech profile declares "
            "narration, and a missing/silent track cannot be "
            "post-ready")
    else:
        status = _padded_status(
            _grade(abs(lufs + 14), 2, 5, invert=True), -16, -19)
        add("loudness", status, 12,
            f"{lufs:.1f} LUFS (want -14"
            + (f"; audible-band mean {audible_db} dB -- "
               "out-of-band energy pads the measurement"
               if padded else "") + ")", fixable=True)

    # True peak headroom.
    peak = analysis.peak_db
    if peak is not None and math.isnan(peak):
        peak = None
    if peak is None:
        add("true-peak", "fail" if not info.has_audio else "skip",
            6, "no audio track" if not info.has_audio
            else "no audio measured")
    else:
        add("true-peak", _grade(peak, -1.0, -0.3, invert=True), 6,
            f"peak {peak:.1f} dBTP (want <=-1)", fixable=True)

    # Frozen frames. Under 1s the freeze detector (d=1.0s) cannot
    # fire at all, so "0% frozen" is unmeasured, not proven: a
    # 0.1s clip scored 93 post-ready on legs that never ran.
    frozen_capped = False
    if duration < 1.0:
        add("frozen-frames", "fail", 10,
            f"{duration:.2f}s video: too short to verify it is "
            f"not frozen (freeze detection needs >=1s)")
    else:
        freeze_ratio = min(1.0, analysis.freeze_seconds / duration)
        # Materially frozen caps below post-ready like the
        # materially-black cap: motion for 7s then a 3s frozen
        # end-card (30% frozen, visual-change passing on the
        # moving head) lost only this leg's 10 points and
        # scored 92 post-ready (loop-191). The bar is now the
        # black cap's (>1s and >15%, loop-296): a 1.5s frozen
        # head/middle/tail padding a 6s short to length sat
        # under the old >2s-and->25% bar and scored 92, while
        # the same seconds black capped -- frozen padding is
        # black-equivalent runtime. Ratio AND seconds, so a
        # short held beat in a long video stays a leg failure,
        # not a cap; a deliberate static card can still score
        # "close" under a lower min_score.
        frozen_capped = analysis.freeze_seconds > 1.0 \
            and freeze_ratio > 0.15
        add("frozen-frames",
            _grade(freeze_ratio, 0.05, 0.15, invert=True), 10,
            f"{freeze_ratio:.0%} frozen (want <=5%)"
            + ("; score capped below post-ready"
               if frozen_capped else ""))

    # Black frames. The leg grades absolute seconds, so a 47%-
    # black strobe (2.8s of 6s, scene cuts passing visual-change)
    # lost only this leg's 6 points and scored 87 post-ready
    # (loop-156): a materially black picture caps below
    # post-ready like failed captions/HDR. Ratio AND seconds, so
    # a long video's brief fade stays a leg failure, not a cap.
    black_seconds = sum(s.duration for s in analysis.blacks)
    black_ratio = black_seconds / duration if duration else 0.0
    black_capped = black_seconds > 1.0 and black_ratio > 0.15
    add("black-frames", _grade(black_seconds, 0.2, 1.0, invert=True), 6,
        f"{black_seconds:.2f}s black ({black_ratio:.0%} of runtime)"
        + ("; score capped below post-ready" if black_capped
           else ""))

    # Stream coverage: every other leg judges only the frames/
    # samples that exist, so a 1.5s picture under 6s of audio, a
    # 1s audio track under 6s of picture, and a file truncated
    # at 55% (ffmpeg decodes the prefix and exits 0) all scored
    # 100 post-ready (loop-92). The picture and the judged audio
    # must cover the container span -- stream start/duration
    # from the probe and the end timestamp each leg actually
    # decoded to -- within the video check's slack (small muxing
    # offsets/audio overhang stay legal). A coverage failure
    # also caps the score below "close": the uncovered tail is
    # unverified, however good the covered part measures.
    coverage_failed = False
    if duration < 1.0:
        add("stream-coverage", "skip", 12,
            "too short to judge stream coverage")
    else:
        slack = max(1.0, duration * 0.1)

        def _span(value):
            return value if value is not None \
                and math.isfinite(value) else None

        problems = []
        measured = False
        for label, start, span, decoded in (
                ("picture", _span(info.video_start),
                 _span(info.video_duration),
                 _span(analysis.video_decoded_seconds)),
                ("audio", _span(info.audio_start),
                 _span(info.audio_duration),
                 _span(analysis.audio_decoded_seconds))):
            if label == "audio" and not info.has_audio:
                continue
            # Picture absence is black on screen, not overhang:
            # the shared max(1s, 10%) slack let a 0.9s black head
            # on a 6s clip and a 2s black tail on a 20s clip
            # score 93/91 post-ready (loop-257). Audio keeps the
            # generous slack (priming/reverb overhang is legit);
            # picture gets max(0.75s, 3%).
            slack = max(0.75, duration * 0.03) \
                if label == "picture" \
                else max(1.0, duration * 0.1)
            if start is not None and start > slack:
                problems.append(
                    f"{label} starts at {start:.2f}s of a "
                    f"{duration:.2f}s container")
            if span:
                measured = True
                if (start or 0.0) + span < duration - slack:
                    problems.append(
                        f"{label} ends at {(start or 0.0) + span:.2f}s "
                        f"of a {duration:.2f}s container")
            if decoded is not None:
                measured = True
                if decoded < duration - slack:
                    problems.append(
                        f"{label} decodes only to {decoded:.2f}s "
                        f"of a {duration:.2f}s container "
                        f"(truncated or short stream; the rest "
                        f"is unverified)")
                if decoded > duration + slack:
                    # Edit-list repeat/hold: presentation decodes
                    # far past the container span every other
                    # leg divides by (loop-124).
                    problems.append(
                        f"{label} decodes to {decoded:.2f}s, past "
                        f"the {duration:.2f}s container span "
                        f"(edit-list repeat/hold presentation the "
                        f"duration/sample legs do not cover)")
        presentation = _span(getattr(info, "edit_presentation", 0.0))
        if presentation and presentation > \
                duration + max(1.0, duration * 0.1):
            measured = True
            problems.append(
                f"edit list presents {presentation:.2f}s over a "
                f"{duration:.2f}s container span (repeat/hold/"
                f"dwell segments; re-mux without the edit list "
                f"so duration and samples cover the presentation)")
        if problems:
            coverage_failed = True
            add("stream-coverage", "fail", 12,
                "; ".join(problems)
                + " (score capped: part of the presentation "
                  "is unverified)")
        elif measured:
            add("stream-coverage", "pass", 12,
                f"picture and audio cover the {duration:.2f}s "
                f"container")
        else:
            add("stream-coverage", "skip", 12,
                "no stream span or decoded length reported; "
                "coverage unverified")

    # Format: vertical 9:16 at phone resolution, judged on DISPLAY
    # dims (SAR + rotation): coded 720x1280 SAR 2:1 displays
    # landscape and must not pass as 9:16 (loop-17).
    disp = f"{info.display_width:.0f}x{info.display_height:.0f}"
    # Interlaced fields comb on progressive feeds; the format
    # leg passed a tt-field file as clean vertical with no
    # evidence naming it (loop-156). Warn, not fail: players
    # deinterlace, archival interlaced sources are legit. The
    # tag is not trusted either (loop-296): interlaced content
    # re-tagged progressive scored 100 while the honestly
    # tagged twin warned at 96 -- idet field detection on the
    # decode now warns the same way, naming the lie.
    interlaced = getattr(info, "field_order", "") in (
        "tt", "bb", "tb", "bt")
    interlaced_ratio = getattr(analysis, "interlaced_ratio", None)
    detected_interlaced = bool(
        interlaced_ratio is not None
        and math.isfinite(interlaced_ratio)
        and interlaced_ratio >= 0.5)
    if interlaced:
        interlace_note = (f"; interlaced ({info.field_order} "
                          f"fields) combs on progressive feeds, "
                          f"deinterlace before posting")
    elif detected_interlaced:
        interlace_note = (f"; interlaced fields detected in "
                          f"{interlaced_ratio:.0%} of classifiable "
                          f"frames but tagged "
                          f"{info.field_order or 'progressive'}: "
                          f"combing on progressive feeds, "
                          f"deinterlace before posting")
    else:
        interlace_note = ""
    # Extreme anamorphic stretch (loop-296): coded 180x1280 at
    # SAR 4:1 displays 720x1280 and passed format as 720p
    # vertical, a quarter of the claimed horizontal resolution.
    # Legit anamorphic delivery (DV 1.09-1.45, cinema 2x) stays
    # under the bar; past 2.5x the display width is interpolation
    # wearing a resolution claim, so format warns and names the
    # coded dims it actually proved.
    sar = 1.0
    try:
        _num, _den = (float(part) for part in
                      (getattr(info, "sample_aspect_ratio", "")
                       or "").split(":"))
        if _den and _num > 0:
            sar = _num / _den
    except ValueError:
        sar = 1.0
    extreme_sar = sar > 2.5 or sar < 0.4
    sar_note = (f"; coded {info.width}x{info.height} at SAR "
                f"{sar:g}:1 stretches to the displayed width -- "
                f"horizontal resolution is the coded width, "
                f"re-export square pixels" if extreme_sar else "")
    format_warn = interlaced or detected_interlaced or extreme_sar
    if info.is_vertical and abs(info.aspect - 9 / 16) < 0.03 \
            and info.display_width >= 720:
        add("format", "warn" if format_warn else "pass", 10,
            f"{disp} vertical{interlace_note}{sar_note}",
            fixable=True)
    elif info.is_vertical:
        add("format", "warn", 10,
            f"{disp} vertical, not 9:16/720p+"
            f"{interlace_note}{sar_note}",
            fixable=True)
    else:
        add("format", "fail", 10,
            f"{disp} not vertical{interlace_note}{sar_note}",
            fixable=True)

    # Frame rate sanity, judged on the picture-change rate when
    # measured (loop-296): avg_frame_rate is an average over
    # timestamps, so 5 unique fps duplicated into a 30fps
    # container and 90fps-for-1s + 18fps-for-5s averaging 30
    # both passed at 100 while the honest 5/18fps files warn or
    # fail this leg -- the disguise must not gain the points.
    # Duplicate ratio gates the effective-fps reading so flat
    # animation with a small slow subject (junk-01/30: 12%/21%
    # duplicates, effective 26/24) keeps its pass; animation on
    # twos (50% duplicates, effective 15 at 30) warns like an
    # honest 15. Time-weighted fps catches the VFR burst whose
    # majority runtime runs slow.
    effective_fps = getattr(analysis, "effective_fps", None)
    duplicate_ratio = getattr(
        analysis, "duplicate_frame_ratio", None)
    time_weighted_fps = getattr(
        analysis, "time_weighted_fps", None)
    frame_status = _grade(fps, 24, 15)
    frame_detail = f"{fps:.0f} fps" if fps else "frame rate unknown"
    if fps >= 24 and effective_fps is not None \
            and duplicate_ratio is not None \
            and math.isfinite(effective_fps) \
            and math.isfinite(duplicate_ratio) \
            and duplicate_ratio > 0.35 and effective_fps < 20:
        frame_status = "fail" if effective_fps < 12 else "warn"
        frame_detail = (
            f"{fps:.0f} fps container but {effective_fps:.0f} "
            f"unique fps ({duplicate_ratio:.0%} duplicated "
            f"frames): the picture changes at "
            f"{effective_fps:.0f}fps, duplicated frames are not "
            f"frame rate")
    elif fps >= 24 and time_weighted_fps is not None \
            and math.isfinite(time_weighted_fps) \
            and time_weighted_fps < 20 \
            and time_weighted_fps < 0.75 * fps:
        frame_status = "warn"
        frame_detail = (
            f"{fps:.0f} fps average but time-weighted "
            f"{time_weighted_fps:.0f} fps: most of the runtime "
            f"runs at the slower rate, a burst cannot average "
            f"it away")
    add("frame-rate", frame_status, 4, frame_detail)

    # Colour format: post-ready is SDR bt709 (fix tonemaps HDR
    # to it). An HDR PQ/HLG/Dolby-Vision file scored 100 with no
    # leg naming it, while SDR-only feeds render it washed out
    # or near-black (loop-124). Zero weight + cap, like the
    # static cap: SDR scores are unchanged, HDR cannot reach
    # post-ready. Wide-gamut bt2020 primaries with SDR transfer
    # only warn.
    hdr_failed = bool(getattr(info, "hdr_transfer", False))
    # Matrix/primaries mismatch and 4:2:2/4:4:4 chroma warn
    # (zero weight, like bt2020): bt709 primaries with a 601
    # matrix (or the reverse) shifts colours on every player
    # that honours the tags, and 422/444 (e.g. yuv444p10le
    # H.264) is outside the 4:2:0 profile feed/hardware
    # decoders accept -- both scored a clean SDR pass with the
    # receipt naming neither matrix nor pixel format
    # (loop-191). 10-bit 4:2:0 alone is named, not warned.
    _matrix_family = {"bt709": "709", "bt2020nc": "2020",
                      "bt2020c": "2020", "smpte170m": "601",
                      "bt470bg": "601", "smpte240m": "601"}
    _primaries_family = {"bt709": "709", "bt2020": "2020",
                         "smpte170m": "601", "bt470bg": "601",
                         "smpte240m": "601"}
    matrix = getattr(info, "color_space", "") or ""
    matrix_mismatch = bool(
        _matrix_family.get(matrix)
        and _primaries_family.get(info.color_primaries)
        and _matrix_family[matrix]
        != _primaries_family[info.color_primaries])
    pix_fmt = getattr(info, "pix_fmt", "") or ""
    chroma_note = ""
    if "444" in pix_fmt or "422" in pix_fmt:
        chroma_note = (f"; {pix_fmt} chroma is outside the "
                       f"4:2:0 profile feed/hardware decoders "
                       f"accept, re-encode to yuv420p")
    # Range tag vs pixels (loop-296): full-range pixels tagged
    # limited (or untagged, which players read as limited) crush
    # blacks/whites on every player honouring the tag, and
    # limited pixels tagged full wash out -- both scored a clean
    # SDR pass, range merely named. The Y histogram proves the
    # lie only at pileup scale (>=2% of sampled pixels past the
    # limited boundary, or parked exactly on it with nothing
    # outside): content that never reaches black/white proves
    # nothing and stays a named pass, and camera superblack/
    # superwhite specks stay under the bar. A bt2020 matrix with
    # unspecified primaries is wide-gamut evidence too -- it
    # passed clean because the mismatch check needs both tags.
    color_range = getattr(info, "color_range", "") or ""
    y_low = getattr(analysis, "y_low_fraction", None)
    y_high = getattr(analysis, "y_high_fraction", None)
    y_16 = getattr(analysis, "y_16_fraction", None)
    y_235 = getattr(analysis, "y_235_fraction", None)

    def _frac(value):
        return value if value is not None \
            and math.isfinite(value) else 0.0

    range_notes = []
    if color_range != "pc" and (_frac(y_low) >= 0.02
                                or _frac(y_high) >= 0.02):
        range_notes.append(
            f"full-range pixels ({max(_frac(y_low), _frac(y_high)):.0%} "
            f"of sampled luma past the limited boundary) tagged "
            f"{color_range or 'untagged'} range: players crush "
            f"blacks/whites, re-tag pc or convert to limited")
    elif color_range == "pc" \
            and (_frac(y_16) >= 0.02 or _frac(y_235) >= 0.02) \
            and _frac(y_low) < 0.01 and _frac(y_high) < 0.01:
        range_notes.append(
            "limited-range pixels (luma parked on the "
            "16/235 boundary, nothing outside) tagged pc "
            "range: players wash the picture out, re-tag tv "
            "or convert to full")
    wide_matrix = _matrix_family.get(matrix) == "2020" \
        and info.color_primaries != "bt2020"
    if hdr_failed:
        kind = getattr(info, "hdr_kind", "") or (
            "PQ" if info.color_transfer == "smpte2084" else "HLG")
        add("color-format", "fail", 0,
            f"HDR ({kind}, transfer "
            f"{info.color_transfer or 'unspecified'}, primaries "
            f"{info.color_primaries or 'unspecified'}): not SDR "
            f"bt709; tonemap before posting (score capped below "
            f"post-ready)")
    elif info.color_primaries == "bt2020" or matrix_mismatch \
            or chroma_note or range_notes or wide_matrix:
        notes = []
        if info.color_primaries == "bt2020":
            notes.append("bt2020 primaries with SDR transfer "
                         "(wide gamut): SDR feeds may render "
                         "colours shifted")
        if wide_matrix and not matrix_mismatch:
            notes.append(
                f"bt2020 colour matrix {matrix} with "
                f"{info.color_primaries or 'unspecified'} "
                f"primaries (wide gamut): SDR feeds may render "
                f"colours shifted")
        if matrix_mismatch:
            notes.append(
                f"colour matrix {matrix} does not match "
                f"{info.color_primaries} primaries: players "
                f"honouring the tags shift colours")
        notes.extend(range_notes)
        add("color-format", "warn", 0,
            ("; ".join(notes) + chroma_note).lstrip("; "))
    else:
        # Range named; correctly tagged full-range (pc) is
        # legit, and a mismatch the histogram cannot prove
        # stays a named pass (loop-156/296).
        range_note = (f", {color_range} range"
                      if color_range not in ("", "unknown") else "")
        add("color-format", "pass", 0,
            f"SDR ({info.color_primaries or 'unspecified'} "
            f"primaries, {info.color_transfer or 'unspecified'} "
            f"transfer, {matrix or 'unspecified'} matrix"
            f"{range_note}"
            + (f", {pix_fmt}" if pix_fmt else "") + ")")

    # Container/codec honesty: an H.264 file named .webm and a
    # Matroska file named .mp4 scored post-ready -- the score
    # recorded no container or codec at all, so a video-score-
    # only claim proved "post-ready" for a file extension-
    # trusting uploaders reject (loop-156). Zero weight + cap,
    # like HDR; the video check fails the same lie outright.
    # Codec choice inside a matching container (VP9-in-MP4,
    # HEVC) stays the claim's video_codec field, recorded in
    # the evidence below.
    container_mismatch = video_extension_mismatch(
        info.path, getattr(info, "container_format", ""),
        getattr(info, "video_codec", ""),
        getattr(info, "audio_codec", ""))
    if container_mismatch:
        add("container", "fail", 0,
            container_mismatch
            + " (score capped below post-ready)")
    else:
        add("container", "pass", 0,
            f"{getattr(info, 'container_format', '') or 'unknown'} "
            f"container, {getattr(info, 'video_codec', '') or '?'}"
            f"+{getattr(info, 'audio_codec', '') or 'no-audio'}")

    # Picture area (loop-257): format judges the canvas, not
    # the picture inside it. A 16:9 picture letterboxed into
    # 720x1280 (32% active area), a pillarboxed strip, a small
    # centred picture in black, and white-bar letterbox all
    # scored 93-100 post-ready as vertical 9:16 -- blackdetect
    # needs ~98% black pixels, so bars never counted as black
    # frames. Zero weight + cap like HDR/container: a mostly-
    # bar canvas is not the vertical picture the format leg
    # proved. Square-in-vertical (56% active) warns; small
    # cinematic bars pass.
    active_ratio = getattr(analysis, "active_picture_ratio", None)
    bar_fraction = getattr(analysis, "bar_fraction", None)
    picture_area_failed = False
    if active_ratio is None and bar_fraction is None:
        add("picture-area", "skip", 0,
            "active picture area unmeasured")
    else:
        active_ratio = active_ratio if active_ratio is not None \
            and math.isfinite(active_ratio) else 1.0
        bar_fraction = bar_fraction if bar_fraction is not None \
            and math.isfinite(bar_fraction) else 0.0
        picture_area_failed = active_ratio < 0.40 \
            or bar_fraction > 0.50
        status = ("fail" if picture_area_failed else
                  "warn" if active_ratio < 0.75
                  or bar_fraction > 0.25 else "pass")
        add("picture-area", status, 0,
            f"active picture {active_ratio:.0%} of the canvas, "
            f"uniform bars {bar_fraction:.0%} (letterbox/"
            f"pillarbox bars are not vertical picture)"
            + (" (score capped below post-ready)"
               if picture_area_failed else ""))

    # Decode errors (loop-257): mid-stream corruption decodes
    # exit-0 through error concealment with a full-length
    # timestamp; a file with a fifth of its bytes flipped
    # scored 92 post-ready on the concealed picture. The
    # decoder error lines were in stderr all along. A handful
    # warns (capture glitches); >=10 caps below post-ready.
    decode_errors = getattr(analysis, "decode_error_count", None)
    decode_failed = bool(decode_errors is not None
                         and decode_errors >= 10)
    if decode_errors is None:
        add("decode-errors", "skip", 0, "decode errors unmeasured")
    else:
        add("decode-errors",
            "fail" if decode_failed else
            "warn" if decode_errors else "pass", 0,
            f"{decode_errors} video decoder error(s) during "
            f"decode (error concealment hides corrupt frames "
            f"from every other leg)"
            + (" (score capped below post-ready)"
               if decode_failed else ""))

    # Structural change (loop-257): freeze/motion/cuts each
    # credit a different fake over one still -- a flashing
    # 60px box passes subject motion (score 100), a
    # concentrated noise patch defeats freezedetect (93),
    # brightness flicker manufactures scene cuts (95). The
    # mean-scaled edge structure barely changes in all three
    # (max sample-pair diff 0.009-0.088, ~0-1% of cells
    # changing per sample; junk-01/30 measure 0.57/0.51).
    # Both signals near zero over >=2s caps below post-ready;
    # a slideshow/montage changes structure hard between
    # slides however still each slide is.
    structural_max = getattr(analysis, "structural_max_diff", None)
    structural_pair = getattr(
        analysis, "structural_pair_fraction", None)
    # A brightness strobe strong enough to clip highlights
    # reaches structural diff 0.21, above the still bar, but
    # it manufactures >1 scene cut/s over that near-identical
    # structure; a real fast montage changes structure hard
    # between shots, and a talking head does not cut 1/s.
    cut_rate = len(analysis.scene_cuts) * 10.0 / duration \
        if duration else 0.0
    structural_failed = bool(
        duration >= 2.0 and structural_max is not None
        and structural_pair is not None
        and math.isfinite(structural_max)
        and math.isfinite(structural_pair)
        and structural_pair < 0.02
        and (structural_max < 0.15
             or (cut_rate > 10 and structural_max < 0.30)))
    if structural_max is None or structural_pair is None:
        add("structural-change", "skip", 0,
            "structural change unmeasured")
    else:
        add("structural-change",
            "fail" if structural_failed else
            "warn" if duration >= 2.0 and structural_max < 0.25
            and structural_pair < 0.02 else "pass", 0,
            f"edge-structure change max {structural_max:.3f}, "
            f"{structural_pair:.1%} of cells change per sample "
            f"(a still plus flicker/flashing box/noise patch is "
            f"not motion)"
            + (" (score capped below post-ready)"
               if structural_failed else ""))

    # Caption coverage (80-85% watch muted). Burned-in captions are
    # declared by the user (--captions-burned); we cannot OCR-verify them,
    # so the detail says declared, not measured.
    captions_failed = False
    captions_source = "none"
    subtitle_coverage = getattr(analysis, "subtitle_coverage", None)
    if sfx:
        # No speech to caption; also no free declared-captions credit.
        add("captions", "skip", 12,
            "sfx profile: no speech to caption")
        captions_source = "sfx-skip"
    elif captions_burned:
        add("captions", "pass", 12,
            "captions already burned in (declared, not measured)")
        captions_source = "burned-declared"
    elif caption_coverage is not None:
        captions_source = "measured"
        captions_failed = _grade(caption_coverage, 0.9, 0.6) == "fail"
        add("captions", _grade(caption_coverage, 0.9, 0.6), 12,
            f"{caption_coverage:.0%} of speech captioned (want >=90%)", fixable=True)
    elif subtitle_coverage is not None:
        # Soft track measured by analyze (cue union + text
        # density over speech seconds): a full track credits,
        # a one-cue stub fails -- both used to skip to 100.
        captions_source = "subtitle-measured"
        if not math.isfinite(subtitle_coverage):
            subtitle_coverage = 0.0
        captions_failed = _grade(subtitle_coverage, 0.9, 0.6) == "fail"
        add("captions", _grade(subtitle_coverage, 0.9, 0.6), 12,
            f"soft subtitle track (stream "
            f"{getattr(analysis, 'subtitle_stream_index', None)}, "
            f"{getattr(analysis, 'subtitle_cues', 0)} visible cues"
            + (f", {analysis.subtitle_invisible_cues} invisible "
               f"cues earn no credit"
               if getattr(analysis, "subtitle_invisible_cues", 0)
               else "")
            + f") covers {subtitle_coverage:.0%} of speech "
              f"(want >=90%)",
            fixable=True)
    elif getattr(info, "subtitle_stream_index", None) is not None:
        captions_failed = True
        captions_source = "subtitle-unmeasured"
        add("captions", "fail", 12,
            f"subtitle track (stream {info.subtitle_stream_index}, "
            f"{info.subtitle_codec or 'unknown codec'}) is not "
            f"text-measurable, so caption coverage is unverified; "
            f"burn captions in or ship a text subtitle track",
            fixable=True)
    else:
        # Missing captions used to skip out of the denominator:
        # a captionless narrated short scored 100 (loop-124).
        captions_failed = True
        add("captions", "fail", 12,
            "no captions: none burned in (captions_burned is "
            "false) and no subtitle track to measure; muted "
            "viewers get no speech", fixable=True)

    # Visual change: pattern interrupts keep retention (research/07 #15).
    # Cuts are one kind; continuous in-shot motion is the other. Counting
    # cuts alone fails animation that moves inside one long shot, so pass
    # on either signal. Motion is subject-weighted (analyze.py): a small
    # subject moving on a static background counts, a tiny dot or
    # uniform shimmer does not; the 55%/30% bars are unchanged.
    rate = analysis.visual_changes_per_10s
    if not math.isfinite(rate):
        rate = 0.0
    motion = analysis.motion_active_ratio
    if motion is not None:
        motion = min(1.0, max(0.0, motion)) \
            if math.isfinite(motion) else None
    if rate >= 3 or (motion is not None and motion >= 0.55):
        status = "pass"
    elif rate >= 2 or (motion is not None and motion >= 0.30):
        status = "warn"
    else:
        status = "fail"
    motion_text = (f"motion in {motion:.0%} of half-second samples"
                   if motion is not None else "motion unmeasured")
    add("visual-change", status, 8,
        f"{len(analysis.scene_cuts)} scene cuts ({rate:.1f} per 10s), "
        f"{motion_text} (want >=3 cuts/10s or >=55% motion)")

    # Anti-metronome: identical 3-5s AI scenes vs varied real editing (#16).
    stdev = analysis.scene_length_stdev
    if stdev is None:
        add("anti-metronome", "skip", 6,
            f"only {len(analysis.scene_lengths)} scene(s), too few to judge")
    else:
        add("anti-metronome", _grade(stdev, 0.8, 0.4), 6,
            f"scene-length stdev {stdev:.2f}s (want >=0.8s, <0.4s is metronome)")

    # End tail: trailing silence after last sound.
    tail = 0.0
    if analysis.silences and abs(analysis.silences[-1].end - info.duration) < 0.3:
        tail = analysis.silences[-1].duration
    if sfx:
        # A silent rest at the end is the opposite of a forced finale.
        add("end-tail", "skip", 8,
            "sfx profile: trailing silence is intentional rest, "
            "not a tail to trim")
    elif inaudible:
        add("end-tail", "fail", 8, inaudible_detail)
    elif not info.has_audio:
        add("end-tail", "fail", 8,
            "speech profile but no audio track")
    else:
        add("end-tail", _grade(tail, 0.5, 1.5, invert=True), 8,
            f"{tail:.2f}s trailing silence (want <=0.5s)", fixable=True)

    # SFX restraint (loop-217): the sfx profile skips every
    # silence leg, so a wall-to-wall continuous bed (music,
    # tone, rain wall) declared "sfx" scored 100 post-ready --
    # the exact forced-bed shape the profile exists to refuse,
    # with silence_ratio already measured and unused. Zero
    # weight + cap, like HDR/container: restrained event-tied
    # work (junk-01 77% silence, junk-30 52%) is unchanged, a
    # bed with <5% silence cannot reach post-ready under this
    # profile, and 5-15% warns. Event density / end-spike
    # taste stays the paired audio check's bounds; this leg
    # only refuses the no-breathing-room bed. Short clips and
    # missing audio are already judged by the loudness leg.
    sfx_restraint_failed = False
    sfx_bed_flat = False
    if sfx and info.has_audio and duration >= 3.0:
        ratio = analysis.silence_ratio
        if not math.isfinite(ratio):
            ratio = 0.0
        status = ("fail" if ratio < 0.05 else
                  "warn" if ratio < 0.15 else "pass")
        sfx_restraint_failed = status == "fail"
        # Swarm3: a no-silence bed whose envelope is also flat
        # (env_cv <0.08: tone/pad/steady noise, not event-tied
        # sound) caps below "close" at 64, not merely below
        # post-ready -- it is the speech-presence failure
        # wearing the sfx profile. A varying bed (music with
        # dynamics) keeps the 84 cap; restrained work with
        # breathing room is untouched either way.
        env_cv = getattr(analysis, "audio_env_cv", None)
        sfx_bed_flat = bool(
            sfx_restraint_failed and env_cv is not None
            and math.isfinite(env_cv) and env_cv < 0.08)
        add("sfx-restraint", status, 0,
            f"{ratio:.0%} silence under the sfx profile "
            f"(event-tied SFX breathes; a continuous bed with "
            f"<5% silence is a wall of sound, not restrained "
            f"SFX -- declare speech for narration/music, or "
            f"bound taste with an audio check)"
            + (f"; envelope CV {env_cv:.3f} is bed-flat "
               f"(score capped at 64)" if sfx_bed_flat else
               " (score capped below post-ready)"
               if sfx_restraint_failed else ""))

    # Speech-presence + test-pattern cap legs (swarm3), zero
    # weight like sfx-restraint: honest scores are unchanged,
    # a tone under a colour chart cannot reach "close".
    cap_legs, cap_value = evaluate_cap_legs(
        {field_name: getattr(analysis, field_name, None)
         for field_name in ("audio_env_cv", "audio_centroid_cv",
                            "picture_saturation",
                            "picture_unique_colors",
                            "sync_correlation",
                            "sync_best_correlation",
                            "sync_best_lag_seconds",
                            "sync_audio_events",
                            "sync_visual_events",
                            "edge_detail_ratio",
                            "edge_persistent_ratio",
                            "contrast_range",
                            "subject_travel", "subject_zones",
                            "subject_area_ratio",
                            "subject_motion_samples",
                            "scene_palette_variety",
                            "label_collision_frame_ratio",
                            "subtitle_intrusion_ratio",
                            "aesthetic_palette_hues",
                            "aesthetic_palette_harmony",
                            "aesthetic_subject_coverage",
                            "aesthetic_composition_balance",
                            "aesthetic_hierarchy_layers",
                            "aesthetic_gradient_texture",
                            "aesthetic_richness_score",
                            "palette_hue_bins",
                            "palette_saturation",
                            "subject_scale_height_ratio",
                            "subject_scale_area_ratio",
                            "composition_center_lock_ratio",
                            "composition_thirds_distance",
                            "easing_jerk_ratio",
                            "depth_detail_bands",
                            "depth_background_detail_ratio",
                            "depth_parallax_ratio",
                            "title_detail_peak_ratio",
                            "title_reveal_ratio",
                            "duplicate_frame_ratio",
                            "motion_diff_cv",
                            "structural_max_diff")},
        profile=profile, duration=duration,
        has_audio=bool(info.has_audio),
        has_video=bool(info.has_video))
    for leg_name, leg_status, leg_detail in cap_legs:
        add(leg_name, leg_status, 0, leg_detail)

    total = sum(c.points for c in checks)
    maximum = sum(c.max_points for c in checks) or 1
    value = round(100 * total / maximum)
    if coverage_failed or inaudible or mono_cancel:
        # Inaudible audio is a silent track wearing loudness
        # numbers (loop-203): cap below "close" like missing
        # coverage, however perfect the picture is. Under sfx
        # the speech legs skip, so without the cap a dog
        # whistle scored post-ready on loudness alone.
        # Antiphase stereo is the same shape on mono playback
        # (loop-217).
        value = min(value, 64)
    # A provably static picture (frozen-frames fail AND
    # visual-change fail: no motion, no cuts) is not post-ready
    # however perfect the audio/captions/format are: a solid-colour
    # still with loudnormed tone scored exactly 85 after fix
    # repaired its loudness and framing (loop-96). Cap below the
    # post-ready bar, like the coverage cap; a static card with
    # narration can still score "close" and pass a lower min_score
    # the author chose knowingly.
    statuses = {c.name: c.status for c in checks}
    if statuses.get("frozen-frames") == "fail" and \
            statuses.get("visual-change") == "fail":
        value = min(value, 84)
    # Failed/unverifiable captions or HDR colour: close at
    # best, never post-ready, however perfect the rest is.
    # Same for a materially black picture and a container/
    # extension lie (loop-156).
    if captions_failed or hdr_failed or black_capped \
            or container_mismatch or frozen_capped \
            or dead_channel or sfx_restraint_failed \
            or picture_area_failed or decode_failed \
            or structural_failed:
        value = min(value, 84)
    if cap_value is not None:
        value = min(value, cap_value)
    if sfx_bed_flat:
        value = min(value, 64)
    grade = ("post-ready" if value >= 85 else
             "close" if value >= 65 else
             "needs work" if value >= 50 else "slop")
    return {
        "score": value,
        "grade": grade,
        "profile": profile,
        # Which audio track the silence/loudness legs judged:
        # ordinal among audio streams (claim audio_stream
        # numbering) + absolute stream index + track count, so a
        # receipt never leaves the judged track ambiguous in a
        # multi-track file (loop-96).
        "audio_stream": getattr(analysis, "audio_stream_ordinal", None)
        if getattr(analysis, "audio_stream_ordinal", None) is not None
        else getattr(info, "audio_stream_ordinal", None),
        "audio_stream_index": getattr(
            analysis, "audio_stream_index", None)
        if getattr(analysis, "audio_stream_index", None) is not None
        else getattr(info, "audio_stream_index", None),
        "audio_streams": getattr(info, "audio_streams", 0),
        "captions_source": captions_source,
        "subtitle_stream_index": getattr(
            info, "subtitle_stream_index", None),
        "subtitle_coverage": (round(subtitle_coverage, 4)
                              if subtitle_coverage is not None
                              and math.isfinite(subtitle_coverage)
                              else None),
        "is_hdr": bool(getattr(info, "is_hdr", False)),
        "edit_presentation": round(
            getattr(info, "edit_presentation", 0.0) or 0.0, 3),
        # What was actually proved, container/codec/colour/
        # timing-wise (loop-156): a post-ready receipt that
        # never named the container could hide an extension lie,
        # interlacing, full-range colour, a wrong-language
        # subtitle track, or a late-starting stream.
        "container_format": getattr(info, "container_format", ""),
        "video_codec": getattr(info, "video_codec", ""),
        "audio_codec": getattr(info, "audio_codec", ""),
        "color_range": getattr(info, "color_range", ""),
        "field_order": getattr(info, "field_order", ""),
        "subtitle_language": getattr(
            info, "subtitle_language", ""),
        "subtitle_forced": bool(getattr(
            info, "subtitle_forced", False)),
        "video_start": round(getattr(info, "video_start", 0.0)
                             or 0.0, 3),
        "audio_start": round(getattr(info, "audio_start", 0.0)
                             or 0.0, 3),
        # Judged-track identity + encode facts (loop-191): an
        # audio-description/commentary/dub default track, a
        # 4:4:4 pixel format, a mismatched colour matrix, a
        # starved bitrate and chapter markers were all
        # invisible in the receipt. Named, mostly not judged
        # (matrix/chroma warn in color-format above).
        "audio_language": getattr(info, "audio_language", ""),
        "audio_title": getattr(info, "audio_title", ""),
        "audio_dispositions": list(getattr(
            info, "audio_dispositions", []) or []),
        "pix_fmt": getattr(info, "pix_fmt", ""),
        "color_space": getattr(info, "color_space", ""),
        "video_bit_rate": getattr(info, "video_bit_rate", 0),
        "audio_bit_rate": getattr(info, "audio_bit_rate", 0),
        "chapters": len(getattr(info, "chapters", []) or []),
        # Audible-band levels (loop-203): the receipt shows
        # whether the judged track's energy is sound a viewer
        # hears, not only its LUFS.
        "audio_mean_volume_db": (
            round(mean_db, 2) if mean_db is not None
            and math.isfinite(mean_db)
            else "-inf" if mean_db is not None else None),
        "audible_mean_db": (
            round(audible_db, 2) if audible_db is not None
            and math.isfinite(audible_db)
            else "-inf" if audible_db is not None else None),
        "audio_out_of_band": inaudible,
        # Stereo honesty (loop-217): channel RMS, mono
        # fold-down mean, and the fault verdict, so a receipt
        # shows whether both channels carry the sound and
        # whether mono playback keeps it.
        "channel_rms_db": [
            round(v, 2) if v is not None and math.isfinite(v)
            else "-inf" if v is not None else None
            for v in channel_rms],
        "mono_mean_db": (
            round(mono_db, 2) if mono_db is not None
            and math.isfinite(mono_db)
            else "-inf" if mono_db is not None else None),
        "audio_channel_fault": (
            "mono-cancellation" if mono_cancel else
            "dead-channel" if dead_channel else ""),
        "subtitle_invisible_cues": int(getattr(
            analysis, "subtitle_invisible_cues", 0) or 0),
        # Picture-area / decode / structural honesty
        # (loop-257) + codec profile/level/tag: the receipt
        # names the active picture inside the canvas, decoder
        # errors concealment hid, and the exact codec profile
        # proved, not just "h264".
        "active_picture_ratio": (
            round(active_ratio, 4)
            if getattr(analysis, "active_picture_ratio", None)
            is not None else None),
        "bar_fraction": (
            round(bar_fraction, 4)
            if getattr(analysis, "bar_fraction", None)
            is not None else None),
        "decode_error_count": decode_errors,
        "structural_max_diff": (
            round(structural_max, 4)
            if structural_max is not None
            and math.isfinite(structural_max) else None),
        # Cap-probe metrics (swarm3): the variation numbers
        # behind speech-presence / test-pattern / flat-bed
        # sfx-restraint, so the receipt shows why a tone under
        # a colour chart capped instead of asking for trust.
        "audio_env_cv": (
            round(analysis.audio_env_cv, 4)
            if getattr(analysis, "audio_env_cv", None) is not None
            and math.isfinite(analysis.audio_env_cv) else None),
        "audio_centroid_cv": (
            round(analysis.audio_centroid_cv, 4)
            if getattr(analysis, "audio_centroid_cv", None)
            is not None
            and math.isfinite(analysis.audio_centroid_cv)
            else None),
        "picture_saturation": (
            round(analysis.picture_saturation, 4)
            if getattr(analysis, "picture_saturation", None)
            is not None
            and math.isfinite(analysis.picture_saturation)
            else None),
        "picture_unique_colors": (
            round(analysis.picture_unique_colors, 1)
            if getattr(analysis, "picture_unique_colors", None)
            is not None
            and math.isfinite(analysis.picture_unique_colors)
            else None),
        # Sound-to-visible sync (warn-only): correlation numbers
        # behind the sound-sync leg, so the receipt shows the
        # offset evidence instead of asking for trust.
        "sync_correlation": (
            round(analysis.sync_correlation, 4)
            if getattr(analysis, "sync_correlation", None)
            is not None
            and math.isfinite(analysis.sync_correlation)
            else None),
        "sync_best_correlation": (
            round(analysis.sync_best_correlation, 4)
            if getattr(analysis, "sync_best_correlation", None)
            is not None
            and math.isfinite(analysis.sync_best_correlation)
            else None),
        "sync_best_lag_seconds": (
            round(analysis.sync_best_lag_seconds, 2)
            if getattr(analysis, "sync_best_lag_seconds", None)
            is not None
            and math.isfinite(analysis.sync_best_lag_seconds)
            else None),
        "sync_audio_events": getattr(
            analysis, "sync_audio_events", None),
        "sync_visual_events": getattr(
            analysis, "sync_visual_events", None),
        # Visual-quality metrics (vis/dec17-3): numbers behind
        # the warn-only edge/contrast/subject/smoothness/
        # variety legs.
        **{field_name: (
            round(getattr(analysis, field_name), 4)
            if getattr(analysis, field_name, None) is not None
            and math.isfinite(getattr(analysis, field_name))
            else None)
           for field_name in (
               "edge_detail_ratio", "edge_persistent_ratio",
               "contrast_range", "subject_travel",
               "subject_area_ratio", "motion_diff_cv",
               "motion_diff_autocorr",
               "label_collision_frame_ratio",
               "subtitle_intrusion_ratio",
               "aesthetic_palette_hues",
               "aesthetic_palette_harmony",
               "aesthetic_subject_coverage",
               "aesthetic_composition_balance",
               "aesthetic_hierarchy_layers",
               "aesthetic_gradient_texture",
               "aesthetic_richness_score",
               "palette_saturation",
               "subject_scale_height_ratio",
               "subject_scale_area_ratio",
               "composition_center_lock_ratio",
               "composition_thirds_distance",
               "easing_jerk_ratio",
               "depth_background_detail_ratio",
               "depth_parallax_ratio",
               "title_detail_peak_ratio",
               "title_reveal_ratio")},
        "palette_hue_bins": getattr(
            analysis, "palette_hue_bins", None),
        "depth_detail_bands": getattr(
            analysis, "depth_detail_bands", None),
        "subject_zones": getattr(analysis, "subject_zones", None),
        "subject_motion_samples": getattr(
            analysis, "subject_motion_samples", None),
        "scene_palette_variety": getattr(
            analysis, "scene_palette_variety", None),
        "video_profile": getattr(info, "video_profile", ""),
        "video_level": getattr(info, "video_level", 0),
        "codec_tag": getattr(info, "codec_tag", ""),
        # Timing/field/range honesty (loop-296) + coded identity:
        # the receipt names the picture-change rate behind the
        # container fps, detected interlacing behind the field
        # tag, and the coded dims/SAR/rotation behind the
        # displayed format it proved.
        "effective_fps": (
            round(effective_fps, 3)
            if effective_fps is not None
            and math.isfinite(effective_fps) else None),
        "duplicate_frame_ratio": (
            round(duplicate_ratio, 4)
            if duplicate_ratio is not None
            and math.isfinite(duplicate_ratio) else None),
        "time_weighted_fps": (
            round(time_weighted_fps, 3)
            if time_weighted_fps is not None
            and math.isfinite(time_weighted_fps) else None),
        "max_frame_gap": (
            round(analysis.max_frame_gap, 3)
            if getattr(analysis, "max_frame_gap", None) is not None
            and math.isfinite(analysis.max_frame_gap) else None),
        "interlaced_ratio": (
            round(interlaced_ratio, 4)
            if interlaced_ratio is not None
            and math.isfinite(interlaced_ratio) else None),
        "coded_width": getattr(info, "width", 0),
        "coded_height": getattr(info, "height", 0),
        "sample_aspect_ratio": getattr(
            info, "sample_aspect_ratio", ""),
        "rotation": getattr(info, "rotation", 0),
        "checks": [
            {"name": c.name, "status": c.status, "detail": c.detail,
             "fixable": c.fixable}
            for c in checks
        ],
    }
