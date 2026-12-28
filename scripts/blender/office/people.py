"""The five people of the support office (page /support): bodies, faces, hair, clothes, textures and gestures, from the
presets below. One command writes the files of the site, one to two minutes per person:

    OFFICE_ANIM=<folder> blender --background --python-exit-code 1 --python scripts/blender/office/people.py -- meshinsight/web/vendor [who ...]

A person is office-<who>-<n>.bin (a GLB without images, deflated) and seven pictures named after its materials: body, eyes,
hair, clothes, their relief (-n) and the state of the skin (body-r: how open to the light, how rough, how thin). The skin's
colour holds no light: person.js lights them from the state, the vertex colours of hair and eyes, and what people_light
measured in the room. Hair is kept as lines, which person.js makes into ribbons. Files are cached for a year: a file that
changes takes the next number, in meshinsight/web/office.json before the command, which reads its names there.

people_body takes a body out of MakeHuman, people_clothes dresses it, people_skin paints it, people_face makes the eyes and
the glasses, people_hair the hair, people_open measures the light that reaches each point, people_moves computes the gestures,
people_glb writes the file. people_light, a command of its own, measures the light of the finished room for person.js.

Needs Blender 5.2 with the extension MPFB2 (extensions.blender.org, code GPLv3, which claims nothing on what it makes), and
in its data folder these packs of files.makehumancommunity.org, every item used here under CC0 (its own header, or the pack's list):
    makehuman_system_assets   base mesh, skins middleage_caucasian_male, old_caucasian_male, middleage_african_female, eyes,
                              teeth, tongue, eyebrow001, 009, 010 and 012, eyelashes01, male_casualsuit01, 04 and 05, shoes01
    faceunits01               the ARKit face units behind the morphs
    skins01                   toigo_light_skin_female_ginger (MargaretToigo), cutoff3d_indian_female_skin (CutOff3D)
    shirts01, pants01, suits01, shoes01 (MargaretToigo)    toigo_fisherman_sweater, toigo_basic_tucked_t-shirt, toigo_wool_pants,
                              toigo_female_suit, toigo_female_double-breasted_suit, toigo_ankle_boots_female
Logos, stripes, ties and the brooch of these garments are cut away or painted over: only shapes, folds and wear remain.
$OFFICE_ANIM holds two walks of Mesh2Motion (github.com/Mesh2Motion/mesh2motion-app, static/assets/human/animations,
animations CC0): walk-female.glb and walk-formal.glb, each saved as m2m_<name>. The other gestures are computed.
$OFFICE_WORK, if set, keeps the raw bodies between runs."""
import json
import os
import pickle
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import people_body as body      # noqa: E402
import people_clothes as wear   # noqa: E402
import people_face as face      # noqa: E402
import people_glb as glb        # noqa: E402
import people_hair as hair      # noqa: E402
import people_moves as moves    # noqa: E402
import people_open as light     # noqa: E402
import people_skin as skin      # noqa: E402

race = lambda c, a=0, s=0: dict(caucasian=c, african=a, asian=s)      # noqa: E731
PRESETS = {
    "lotte": dict(
        macro=dict(gender=0.0, age=.42, muscle=.5, weight=.50, proportions=.7, height=.60, cupsize=.42, firmness=.6, race=race(1)),
        face={"head-round": .1, "head-oval": .45, "head-scale-horiz-decr": .15, "nose-point-up": .3, "nose-scale-vert-decr": .2, "nose-scale-horiz-decr": .25, "l-cheek-volume-incr": .30, "r-cheek-volume-incr": .24, "l-cheek-bones-incr": .25, "r-cheek-bones-incr": .25,
              "l-eye-scale-incr": .32, "r-eye-scale-incr": .26, "chin-width-decr": .45, "chin-height-decr": .2, "mouth-scale-horiz-incr": .25, "mouth-angles-up": .35, "mouth-upperlip-volume-incr": .15, "mouth-lowerlip-volume-incr": .1,
              "eyebrows-trans-up": .3, "l-ear-wing-incr": .2, "r-ear-wing-incr": .3, "nose-trans-out": .06, "chin-jaw-drop-decr": .2},
        rest={"mouthSmileLeft": .44, "mouthSmileRight": .37, "browInnerUp": .15, "browOuterUpLeft": .15, "browOuterUpRight": .10, "cheekSquintLeft": .15, "cheekSquintRight": .15, "eyeBlinkLeft": .10, "eyeBlinkRight": .12},
        man=dict(walk="walk-female", walk_s=1.0, tempo=.88, lively=1.5, tilt=3, hunch=3, stance=.075, track=.045, sit_nod=10, back_in_seat=-.03, feet=((.05, 0, .36, 24, 6), (-.12, 0, .52, 0, -10)), keys_per_s=7, glance=(2, 22, 2), nod=15, gesture=1.3, beats=11, waves=8, arm_swing=.95,
                 rest=dict(hand_l=(.12, .754, .30), aim_l=(-.75, -.03, .60), palm_l=(-.6, .1, -.75), curl_l=(11, 13, 16, 20, 10, -3), elbow_l=(.8, -.6, -.4), hand_r=(-.15, .754, .335), aim_r=(.45, -.03, .90), palm_r=(.9, .05, -.45), curl_r=(9, 12, 16, 21, 10, -1), elbow_r=(-.7, -.65, -.5), look=(6, 8, 4))),
        skin=("toigo_light_skin_female_ginger", "young_lightskinned_female_diffuse_ginger.png"), look=dict(brow=(.50, .29, .17), tone=(.80, .635, .55), lips=(.70, .42, .385), lipstick=.5, freckles=.6, blood=1.0, detail=.5, lines=.5, pores=.8, clean=1, iris="bluegreen", iris_colour=.28, iris_light=.5),
        brows="eyebrow001", clothes=["toigo_fisherman_sweater", "male_casualsuit04", "shoes01"],
        wear=[dict(of="shoes01", cuts=["ankle"], cloth="leather", tint=(.80, .77, .72), count=1100, fine=.4, normal="shoes01_normal.png"), dict(of="male_casualsuit04", pieces=[0], cloth="denim", tint=(.33, .43, .53), hue=1, wear=.75, fade=.05, count=1700, fine=.6, normal="male_casualsuit04_normal.png"),
              dict(of="toigo_fisherman_sweater", mend=True, soft=7, cloth="knit", tint=(.35, .49, .48), wear=.9, folds="top", much=.8, loose=8, iron=14, count=4200, gap=.006)],
        hair=dict(kind="bob", end=.008, part=.024, dark=(.27, .145, .09), pale=(.60, .375, .24), lash=(.30, .18, .13), lashes=.7, roots=.4, paint_colour=(.30, .16, .10))),
    "bram": dict(
        bare=.22,
        macro=dict(gender=1.0, age=.68, muscle=.55, weight=.66, proportions=.5, height=.62, cupsize=.5, firmness=.5, race=race(1)),
        face={"head-rectangular": .35, "head-fat-incr": .30, "chin-width-incr": .25, "nose-scale-horiz-incr": .30, "nose-hump-incr": .25, "nose-point-width-incr": .40, "nose-volume-incr": .25, "l-eye-bag-incr": .5, "r-eye-bag-incr": .45,
              "l-eye-eyefold-down": .35, "r-eye-eyefold-down": .45, "neck-double-incr": .3, "l-ear-scale-incr": .3, "r-ear-scale-incr": .3, "l-ear-lobe-incr": .4, "r-ear-lobe-incr": .4, "eyebrows-trans-up": .25, "nose-trans-in": .08, "l-cheek-volume-incr": .2, "r-cheek-volume-incr": .3,
              "forehead-temple-decr": .2, "mouth-trans-up": .15},
        rest={"mouthSmileLeft": .32, "mouthSmileRight": .40, "browInnerUp": .3, "eyeSquintLeft": .15, "eyeSquintRight": .1, "eyeBlinkLeft": .06, "eyeBlinkRight": .1},
        man=dict(walk="walk-formal", walk_s=1.4, tempo=1.18, lively=.7, tilt=-1, hunch=8, stance=.125, track=.085, sit_nod=16, back_in_seat=-.06, knees=.45, elbows=.75, feet=((.17, 0, .50, 0, 14), (-.19, 0, .47, 0, -16)), keys_per_s=4.2, glance=(12, -10, 0), nod=10, gesture=.8, beats=6, waves=4, arms=.026, arm_swing=.7,
                 rest=dict(hand_l=(-.03, .772, .33), aim_l=(-.92, .0, .38), palm_l=(-.38, .25, -.9), curl_l=(16, 19, 23, 27, 12, -4), elbow_l=(.9, -.5, -.3), hand_r=(.03, .754, .30), aim_r=(.92, .0, .38), palm_r=(.38, .15, -.9), curl_r=(14, 17, 21, 26, 12, -4), elbow_r=(-.9, -.5, -.3), look=(9, -4, -1))),
        skin=("middleage_caucasian_male", "middleage_lightskinned_male_diffuse.png"), look=dict(brow=(.36, .33, .31), tone=(.735, .565, .475), lips=(.60, .40, .355), blood=1.1, detail=1.1, lines=1.8, iris="blue", iris_colour=.35, iris_light=.55, frame=(.10, .10, .11)),
        brows="eyebrow009", clothes=["male_casualsuit01", "shoes01"],
        wear=[dict(of="shoes01", cuts=["ankle"], cloth="leather", tint=(.33, .21, .14), count=1100, fine=.4, normal="shoes01_normal.png"), dict(of="male_casualsuit01", u=(.36, .72), cloth="denim", tint=(.23, .24, .27), hue=1, wear=.9, fade=.05, count=2800, fine=.6, normal="male_casualsuit01_normal.png", gap=0),
              dict(of="male_casualsuit01", u=(.36, .72), but=True, cuts=["rolled"], soft=3, cloth="weave", tint=(.49, .575, .665), wear=.7, count=5200, normal="male_casualsuit01_normal.png", gap=0)], glasses=dict(wide=.050, high=.041, round=2.35, rim=.0026, bridge=.26, arm=.0034),
        hair=dict(kind="short", side=.021, top=.046, count=(560, 700, 640), stand=.5, back=1.1, spread=.55, temples=.75, part=-.03, puff=.007, dark=(.20, .185, .175), pale=(.70, .68, .655), roots=.35, paint=.9, paint_colour=(.36, .335, .32),
                  lash=(.16, .14, .13), lashes=.45,
                  beard=dict(count=1700, short=.011, long=.030, lift=.006, paint=.9, tint=.1, cheek=.006))),
    "ines": dict(
        macro=dict(gender=0.0, age=.52, muscle=.52, weight=.46, proportions=.75, height=.575, cupsize=.45, firmness=.55, race=race(.85, .15)),
        face={"head-diamond": .25, "head-oval": .35, "l-cheek-bones-incr": .45, "r-cheek-bones-incr": .40, "nose-greek-incr": .25, "nose-scale-depth-incr": .15, "nose-point-width-decr": .2, "l-eye-corner2-up": .35, "r-eye-corner2-up": .30, "l-eye-scale-incr": .25, "r-eye-scale-incr": .25,
              "mouth-upperlip-volume-incr": .25, "mouth-lowerlip-volume-incr": .2, "mouth-angles-up": .2, "chin-prominent-incr": .15, "chin-width-decr": .15, "neck-scale-vert-incr": .25, "eyebrows-trans-up": .2, "nose-trans-out": .06},
        rest={"mouthSmileLeft": .30, "mouthSmileRight": .37, "browInnerUp": .15, "browOuterUpLeft": .1, "eyeSquintLeft": .10, "eyeSquintRight": .10, "eyeBlinkLeft": .10, "eyeBlinkRight": .08},
        man=dict(walk="walk-female", walk_s=1.13, tempo=1.0, lively=1.1, tilt=4, hunch=3, stance=.08, track=.04, sit_nod=9, back_in_seat=-.05, feet=((.10, 0, .52, 0, 8), (.02, 0, .40, 18, -14)), keys_per_s=5.8, glance=(4, 14, 3), nod=12, gesture=1.15, beats=8, waves=6, arm_swing=.95,
                 rest=dict(hand_l=(.10, .754, .33), aim_l=(-.62, -.03, .75), palm_l=(-.75, .05, -.62), curl_l=(9, 12, 15, 19, 10, -2), elbow_l=(.7, -.65, -.5), hand_r=(-.20, .754, .33), aim_r=(.30, -.03, 1.00), palm_r=(1, .05, -.30), curl_r=(10, 11, 15, 20, 10, -1), elbow_r=(-.6, -.75, -.5), look=(8, -6, 4))),
        skin=("cutoff3d_indian_female_skin", "indian_skin2e.png"), look=dict(brow=(.13, .09, .07), tone=(.69, .515, .405), lips=(.57, .305, .275), lipstick=.5, blood=.9, detail=.7, iris="brownlight", iris_colour=.6, iris_light=.45),
        brows="eyebrow012", clothes=["male_casualsuit05", "toigo_basic_tucked_t-shirt", "toigo_ankle_boots_female"],
        wear=[dict(of="toigo_ankle_boots_female", cuts=["ankle"], cloth="leather", tint=(.26, .17, .12), count=1100, fine=.4, normal="BootsAnkle-norm.png"), dict(of="toigo_basic_tucked_t-shirt", cloth="weave", tint=(.88, .86, .82), long=.09, loose=6, cuts=["middle"], folds="top", much=.7, count=1500, gap=0),
              dict(of="male_casualsuit05", pieces=[1], cloth="denim", tint=(.20, .25, .33), hue=1, wear=.7, fade=.03, count=1700, fine=.6, normal="male_casualsuit05_normal.png", gap=.003), dict(of="male_casualsuit05", pieces=[0, 3], cloth="weave", tint=(.41, .25, .185), wear=.7, deep=.8, folds="top", much=.6, count=3600, normal="male_casualsuit05_normal.png", gap=.005)],
        hair=dict(kind="curls", end=-.055, part=-.02, dark=(.07, .048, .04), pale=(.27, .175, .12), roots=.35)),
    "victor": dict(
        round=True,
        bare=.22,
        macro=dict(gender=1.0, age=.82, muscle=.42, weight=.46, proportions=.5, height=.555, cupsize=.5, firmness=.5, race=race(1)),
        face={"head-scale-vert-incr": .25, "head-fat-decr": .3, "l-cheek-volume-decr": .35, "r-cheek-volume-decr": .30, "nose-scale-vert-incr": .35, "nose-point-down": .25, "nose-hump-incr": .2, "l-ear-scale-incr": .4, "r-ear-scale-incr": .4, "l-ear-wing-incr": .25, "r-ear-wing-incr": .15,
              "l-eye-eyefold-down": .2, "r-eye-eyefold-down": .15, "l-eye-bag-incr": .5, "r-eye-bag-incr": .5, "mouth-upperlip-volume-decr": .3, "mouth-lowerlip-volume-decr": .2, "mouth-laugh-lines-in": .4, "eyebrows-trans-up": .3, "chin-prominent-incr": .2, "nose-trans-out": .05},
        rest={"mouthSmileLeft": .62, "mouthSmileRight": .54, "cheekSquintLeft": .3, "cheekSquintRight": .3, "browInnerUp": .2, "browOuterUpLeft": .15, "browOuterUpRight": .2, "eyeSquintLeft": .15, "eyeSquintRight": .15},
        man=dict(walk="walk-formal", walk_s=1.33, tempo=1.12, lively=.6, tilt=0, hunch=1, stance=.09, track=.06, sit_nod=5, back_in_seat=-.07, feet=((.10, 0, .50, 0, 7), (-.10, 0, .50, 0, -7)), keys_per_s=4.6, glance=(3, -12, 0), nod=11, gesture=.7, beats=5, waves=4, arm_swing=.7,
                 rest=dict(hand_l=(-.015, .782, .36), aim_l=(-.80, .07, .60), palm_l=(-.5, .55, -.65), curl_l=(38, 40, 42, 44, 14, -6), elbow_l=(.65, -.75, -.4), hand_r=(.02, .768, .35), aim_r=(.80, .07, .60), palm_r=(.5, .5, -.65), curl_r=(36, 40, 44, 46, 14, -6), elbow_r=(-.65, -.75, -.4), look=(4, 0, 0))),
        skin=("old_caucasian_male", "old_lightskinned_male_diffuse.png"), look=dict(brow=(.50, .48, .455), tone=(.765, .60, .52), lips=(.62, .435, .40), age=.8, blood=1.1, detail=.85, lines=1.2, iris="grey", iris_colour=.3, iris_light=.55),
        brows="eyebrow010", clothes=["male_casualsuit01", "toigo_wool_pants", "shoes01"],
        wear=[dict(of="shoes01", cuts=["ankle"], cloth="leather", tint=(.17, .11, .08), count=1100, fine=.4, normal="shoes01_normal.png"), dict(of="male_casualsuit01", u=(.36, .72), but=True, soft=4, cloth="weave", tint=(.80, .84, .89), wear=.6, cuts=["chest"], count=4600, normal="male_casualsuit01_normal.png", gap=0),
              dict(of="toigo_wool_pants", cuts=["low"], cloth="wool", tint=(.36, .34, .32), folds="legs", count=2000, fine=.6, gap=.003), dict(of="male_casualsuit01", u=(.36, .72), but=True, long=.10, loose=10, cuts=["sleeveless", "vneck"], soft=7, cloth="knit", ribs=.011, tint=(.15, .19, .29), wear=0, folds="top", much=.7, count=2600, gap=.008)],
        hair=dict(kind="crown", side=.017, top=.019, count=(460, 520, 460), stand=.3, back=.8, spread=.3, steps=2, clump=.007, depth=.45, dark=(.66, .65, .635), pale=(.93, .92, .90), roots=.1, paint=.7, paint_colour=(.74, .71, .685),
                  lash=(.42, .40, .38), lashes=.45,
                  beard=dict(count=2700, short=.009, long=.017, lift=.0025, paint=.88, tint=.15, cheek=-.004, tache=.010, pull=.35))),
    "nora": dict(
        pearls=True,
        macro=dict(gender=0.0, age=.62, muscle=.5, weight=.49, proportions=.65, height=.53, cupsize=.5, firmness=.5, race=race(.1, .9)),
        face={"head-oval": .35, "l-cheek-bones-incr": .35, "r-cheek-bones-incr": .40, "nose-width3-decr": .2, "l-eye-scale-incr": .1, "r-eye-scale-incr": .05, "mouth-angles-up": .2, "chin-triangle": .3, "chin-width-decr": .25, "mouth-scale-horiz-incr": .15, "neck-scale-vert-incr": .35, "eyebrows-trans-up": .35, "nose-trans-in": .06, "l-eye-corner2-up": .15, "r-eye-corner2-up": .2},
        rest={"mouthSmileLeft": .58, "mouthSmileRight": .50, "cheekSquintLeft": .2, "cheekSquintRight": .2, "browInnerUp": .12, "browOuterUpLeft": .15, "browOuterUpRight": .10, "eyeBlinkLeft": .16, "eyeBlinkRight": .14, "eyeSquintLeft": .1, "eyeSquintRight": .1},
        man=dict(phone=False, walk="walk-female", walk_s=1.07, tempo=.95, lively=.7, tilt=-2, hunch=1, stance=.07, track=.035, sit_nod=7, back_in_seat=-.04, feet=((.035, 0, .50, 0, 4), (-.045, 0, .45, 0, -5)), keys_per_s=6.4, glance=(14, 10, 0), nod=9, gesture=.85, beats=8, waves=5, arm_swing=.8,
                 rest=dict(hand_l=(.06, .754, .335), aim_l=(-.70, -.03, .70), palm_l=(-.7, .1, -.7), curl_l=(9, 11, 14, 18, 10, -4), elbow_l=(.6, -.75, -.4), hand_r=(-.01, .774, .345), aim_r=(.70, .0, .70), palm_r=(.7, .1, -.7), curl_r=(12, 15, 19, 24, 10, -4), elbow_r=(-.6, -.75, -.4), look=(8, 4, -2))),
        skin=("middleage_african_female", "middleage_darkskinned_female_diffuse.png"), look=dict(brow=(.06, .045, .04), tone=(.42, .275, .21), lips=(.42, .19, .175), lipstick=.6, blood=.7, iris="brown", iris_colour=.35, iris_light=.5, frame=(.30, .10, .08), shell=.8, dry=-.05),
        brows="eyebrow001", clothes=["toigo_female_suit", "toigo_female_double-breasted_suit", "toigo_ankle_boots_female"],
        wear=[dict(of="toigo_ankle_boots_female", cuts=["ankle"], cloth="leather", tint=(.09, .08, .08), count=1100, fine=.4, normal="BootsAnkle-norm.png"), dict(of="toigo_female_suit", pieces=[3], cloth="weave", loose=0, tint=(.90, .85, .77), wear=.4, folds="top", much=.4, count=1460, gap=0),
              dict(of="toigo_female_double-breasted_suit", pieces=[0], cloth="wool", tint=(.15, .15, .17), folds="legs", much=.7, count=2000, fine=.6, gap=.003), dict(of="toigo_female_suit", pieces=[0], cloth="wool", tint=(.235, .11, .15), wear=.5, folds="top", much=.6, count=4600, gap=.004, on=[2]),
              dict(of="toigo_female_suit", pieces=[4, 5, 6, 7, 8, 9], cloth="leather", tint=(.62, .55, .49), wear=.3, rough=.003, count=420, gap=0, hides=False)], glasses=dict(wide=.053, high=.042, round=2.7, rim=.0045, deep=.0042, bridge=.2, arm=.005, cat=.003),
        hair=dict(kind="coils", thick=.022, count=(900, 500), dark=(.035, .028, .026), pale=(.20, .155, .135))),
}


PHONE = (-.540, .813, .429)     # the middle of the handset that lies on its telephone, from the seat: PHONE of room.js


def eye_path(colour):
    return os.path.join(os.path.dirname(body.service("assetservice", "AssetService").find_asset_absolute_path("high-poly.mhclo", asset_subdir="eyes")), "..", "materials", colour + "_eye.png")


def floor(raw):
    """The soles stand on the floor: MakeHuman's shoes go through it."""
    low = min(q["pos"][:, 1].min() for n, q in raw["parts"].items() if "shoe" in n or "boot" in n or "flat" in n)
    for q in raw["parts"].values():
        q["pos"] = q["pos"] - [0, low, 0]
    raw["head"], raw["tail"] = raw["head"] - [0, low, 0], raw["tail"] - [0, low, 0]


def gestures(who, raw, meshes, p, lm):
    """The clips, and the bones only they need: a twist in each forearm, the letter's place in each hand, the pen."""
    bones, parent, head = raw["bones"], raw["parent"], raw["head"]
    for s in "lr":
        low, hand = bones.index("lowerarm_" + s), bones.index("hand_" + s)
        way = head[hand] - head[low]
        for m in meshes:
            t = skin.smooth(.10, .95, (m["pos"] - head[low]) @ way / (way @ way)) * m["w"][:, low]
            m["w"] = np.concatenate([m["w"], t[:, None]], 1)
            m["w"][:, low] -= t
        bones.append("lowerarm_twist_" + s)
        parent.append(low)
        head = np.concatenate([head, [head[low]]])
    raw["head"], raw["tail"] = head, np.concatenate([raw["tail"], raw["tail"][:2]])
    body_ = np.concatenate([m["pos"] for m in meshes if m["name"] in ("body", "clothes")])
    weight = np.concatenate([m["w"] for m in meshes if m["name"] in ("body", "clothes")])
    under = [bones.index(b) for b in ("pelvis", "thigh_l", "thigh_r")]
    pick = weight[:, under].sum(1) > .6

    def seat(m):
        at = sum((m.p(b) + moves.rot(m.g(b), body_[pick] - head[i])) * weight[pick][:, i:i + 1] for i, b in enumerate(bones) if weight[pick][:, i].max() > .01)
        return at[at[:, 2] < .16][:, 1].min()
    flesh = next(m for m in meshes if m["name"] == "body")
    part = {s: [i for i, b in enumerate(bones) if b.endswith("_" + s) and b.startswith(("hand", *moves.FINGERS))] for s in "lr"}
    skin_ = {s: flesh["w"][:, ids].sum(1) > .95 for s, ids in part.items()}

    def touch(m, s):
        """How high the lowest skin of a hand is, per image."""
        P, w = flesh["pos"][skin_[s]], flesh["w"][skin_[s]]
        y = sum((m.p(bones[i])[:, None] + moves.rot(m.g(bones[i])[:, None], (P - head[i])[None])) * w[:, i:i + 1] for i in part[s] if w[:, i].max() > .01)
        return y[..., 1].min(1)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "layout.json")) as f:
        plan = json.load(f)
    ear = lm["ears"] * [0, 1, 1] - [abs(lm["ear"][0]) + .022, 0, 0]
    ear = ear * .55 + (lm["lips"] - [.062, .012, 0]) * .45 - [.008, 0, 0]                                 # the middle of a handset, between the ear and the corner of the mouth
    source = moves.recorded(os.path.join(os.environ["OFFICE_ANIM"], f"m2m_{p['man']['walk']}.glb"))
    acts, person = moves.clips(raw, p["man"], {"phone": PHONE, **plan["work"]}, source, seat, p.get("seed", 1), touch, plan["visit"][who], ear)
    place, turn = moves.grip(person.rig, person)
    nib, way = moves.quill(person.rig, person)
    bones += ["hold", "hold_l", "pen"]
    parent += [bones.index("hand_r"), bones.index("hand_l"), bones.index("hand_l")]
    raw["head"] = np.concatenate([head, [place, place * [-1, 1, 1], nib]])
    raw["node"] = {"hold": {"rotation": [round(float(x), 5) for x in turn]}, "hold_l": {"rotation": [round(float(x), 5) for x in turn * [1, -1, -1, 1]]}, "pen": {"scale": [.001, .001, .001]}}
    for m in meshes:
        m["w"] = np.concatenate([m["w"], np.zeros((len(m["w"]), 3))], 1)
    side = np.cross(way, [0, 0, 1.])
    side /= np.linalg.norm(side)
    pos, tri = face.tube(nib + way * np.array([[0], [.012], [.10], [.138]]), np.repeat([side], 4, 0), np.repeat([np.cross(way, side)], 4, 0), False, np.array([.0008, .0045, .005, .004]), np.array([.0008, .0045, .005, .004]))
    w = np.zeros((len(pos), len(bones)))
    w[:, -1] = 1
    return acts, {"pen": (pos, tri, w)}


def coat(name, rough, alpha=1, **more):
    """A material: the name says which pictures the scene puts on it."""
    return {"name": name, "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, alpha], "metallicFactor": 0, "roughnessFactor": rough}, **more}


def make(who, p, raw, out):
    floor(raw)
    parts, bones = raw["parts"], raw["bones"]
    head = bones.index("head")
    b = parts["body"]
    lm = skin.landmarks(b)
    lm["mid"] = np.array([0, lm["ears"][1] + .045, lm["ears"][2] + .005])
    b = body.take(b, (b["marks"]["body"][b["tri"]] > .5).all(1))
    b["marks"]["line"] = hair.hairline(b)
    clothes = wear.outfit(raw, p["wear"])
    hid = [i for i, n in enumerate(bones) if n[:-2] in ("thigh", "calf", "foot", "ball", "upperarm") or n == "pelvis"]        # never seen
    b = body.take(b, ~(body.covered(b, clothes) | (b["w"][b["tri"]].sum(1)[:, hid].sum(1) > 1.5)))
    neck = raw["head"][bones.index("neck_01")]                      # the chest is seen only in a neckline: a preset says how low
    b = body.take(b, ~((b["pos"][b["tri"]][..., 1].max(1) < neck[1] - p.get("bare", .07)) & (np.abs(b["pos"][b["tri"]][..., 0]).max(1) < raw["head"][bones.index("upperarm_l")][0] + .03)))
    if p.get("round"):
        b = body.refine(b, b["marks"]["scalp"] > .5)
    teeth = parts["teeth"]
    teeth = body.cluster(body.take(teeth, teeth["pos"][teeth["tri"]][..., 2].min(1) > teeth["pos"][:, 2].max() - .024), .0028)
    b["nrm"] = body.normals(b["pos"], b["tri"])
    arms = b["w"][:, [i for i, n in enumerate(bones) if n.startswith(("lowerarm", "hand", "index", "middle", "ring", "pinky", "thumb"))]].sum(1)[b["tri"]].mean(1) > .5
    b, hands = body.take(b, ~arms), body.lighten(body.take(b, arms), p.get("hands", 3600))
    flesh = {"body": b, "hands": hands, "teeth": teeth, "tongue": body.cluster(parts["tongue"], .005)}
    lm["ear"] = max(b["pos"][b["marks"]["ears"] > .5], key=lambda q: q[0])
    rng = np.random.default_rng(p.get("seed", 1))
    groups, shells, paint = hair.layers(p["hair"], b, lm, clothes, len(bones), head, rng)
    lashes = parts["eyelashes"]
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../meshinsight/web/office.json")) as f:
        names = json.load(f)
    file = lambda part: os.path.join(out, names[f"{who}-{part}.webp"])      # noqa: E731
    skin.save(file("hair"), hair.picture(p["hair"], lashes), 80)
    lashes = {**lashes, "uv": lashes["at"]}
    lashes = body.take(lashes, lashes["pos"][lashes["tri"]][..., 1].mean(1) > lm["eye_l"][1])            # the upper ones: the lower ones only look like dots
    lashes = {**lashes, "nrm": hair.unit(lashes["pos"] - lm["mid"]), "high": np.ones(len(lashes["pos"])), "alpha": np.ones(len(lashes["pos"]))}
    look = {**p["look"], "iris_image": eye_path(p["look"].get("iris", "brown"))}
    e, lens = face.eyes(lm, look, len(bones), head), None
    if "glasses" in p:
        frame, lens = face.glasses(lm, p["glasses"], lm["ear"], len(bones), head)
        e = body.merge([e, {**frame, "morph": {}}])
    if p.get("pearls"):
        ears = b["pos"][b["marks"]["ears"] > .5]
        lobes = [min(ears[ears[:, 0] * s > 0], key=lambda q: q[1]) for s in (1, -1)]
        e = body.merge([e, face.studs(lobes, len(bones), head)])
    # everything is in its place: how much light reaches each point of it
    skin.lay_skin(flesh, 1024)
    wear.lay_cloth(clothes, 1024)
    mass = [hair.ribbons(g) for g in groups]
    first = np.cumsum([0] + [len(m["pos"]) for m in mass])
    mass = {"pos": np.concatenate([m["pos"] for m in mass]), "tri": np.concatenate([m["tri"] + k for m, k in zip(mass, first)])}
    whole = lambda some: {**body.merge(some), "at": np.concatenate([q["at"] for q in some])}      # noqa: E731
    opened = light.openness({"body": {"part": whole(list(flesh.values())), "size": 512}, "clothes": {"part": whole(clothes), "size": 512}, "eyes": {"part": e, "size": None}, "hair": {"part": mass, "size": None, "through": .45}, "lashes": {"part": lashes, "through": .4},
                             **({"shells": {"part": shells[len(shells) // 2], "through": .5}} if shells else {})})
    colour, normal, state = skin.skin(flesh, lm, p["look"], lambda P, line: (paint(P, line), p["hair"].get("paint_colour", p["hair"]["dark"])), parts["eyebrows"], 1024, opened["body"])
    skin.save(file("body"), colour, 88)
    skin.save(file("body-n"), normal, 66)
    skin.save(file("body-r"), state.reshape(512, 2, 512, 2, 3).mean((1, 3)), 84)
    skin.save(file("eyes"), face.eye_image(look), 86)
    meshes = [{**body.merge(list(flesh.values()), "at"), "name": "body", "material": coat("body", .5)}]
    shut = meshes[0]["morph"]["blink"]                              # a lid that comes out of its fold faces the light again
    meshes[0]["turned"] = {"blink": (body.normals(meshes[0]["pos"] + shut, meshes[0]["tri"]) - body.normals(meshes[0]["pos"], meshes[0]["tri"])) * (np.abs(shut).max(1, keepdims=True) > 0)}
    e["nrm"], e["color"] = body.normals(e["pos"], e["tri"]), np.stack([opened["eyes"]] * 3 + [0 * opened["eyes"] + 1], 1)
    meshes.append({**e, "name": "eyes", "material": coat("eyes", .3)})
    fur = coat("hair", .5, alphaMode="MASK", alphaCutoff=.42, doubleSided=True)
    h = [lashes, *shells]
    meshes.append({**body.merge(h), "color": np.concatenate([np.stack([q["high"]] * 3 + [q["alpha"]], 1) for q in h]), "name": "hair", "bits": 12, "shine": 6, "material": fur})
    fabric, relief = wear.cloth(clothes, raw, 1024, opened["clothes"])
    skin.save(file("clothes"), fabric, 76)
    skin.save(file("clothes-n"), relief, 60)
    meshes.append({**body.merge(clothes, "at"), "name": "clothes", "morph": {}, "material": coat("clothes", .88, doubleSided=True)})
    meshes.append({**hair.packed(groups, opened["hair"], b, len(bones), head, list(meshes[0]["morph"]), p["hair"].get("depth", 1)), "name": "strands", "bits": 13, "shine": 4, "material": fur})
    if lens:
        meshes.append({**lens, "nrm": body.normals(lens["pos"], lens["tri"]), "name": "glass", "material": coat("glass", .05, .1, alphaMode="BLEND")})
    acts, extras = gestures(who, raw, meshes, p, lm)
    pen = extras.pop("pen")
    e = next(m for m in meshes if m["name"] == "eyes")
    more = body.merge([{k: e[k] for k in ("pos", "tri", "uv", "w", "morph", "nrm")}, {"pos": pen[0], "tri": pen[1], "uv": np.full((len(pen[1]), 3, 2), (.9, .5)), "w": pen[2], "morph": {}}])
    e.update({**more, "color": np.concatenate([e["color"], np.ones((len(pen[0]), 4))])})
    sizes = glb.person(os.path.join(out, names[f"{who}.bin"]), who, raw, meshes, acts, {**extras, "eyes": [round(float(x), 3) for x in (lm["eye_l"] + lm["eye_r"]) / 2], "tall": round(float(next(m for m in meshes if m["name"] == "strands")["pos"][:, 1].max()), 3)})
    print(who, "file", sizes, {m["name"]: m["count"] for m in meshes})


def main(out, work, whos):
    for who in whos:
        t = time.time()
        p = PRESETS[who]
        cache = os.path.join(work, who + ".pickle")
        key = repr([{k: p[k] for k in ("macro", "face", "rest", "skin", "brows", "clothes")}, body.MORPHS])
        kept = pickle.load(open(cache, "rb")) if os.path.exists(cache) else (None, None)
        if kept[0] == key:
            raw = kept[1]
        else:
            raw = body.human(p)
            pickle.dump((key, raw), open(cache, "wb"))
        print(who, "body", round(time.time() - t, 1), {k: len(v["tri"]) for k, v in raw["parts"].items()}, "tall", round(raw["parts"]["body"]["pos"][raw["parts"]["body"]["marks"]["body"] > .5][:, 1].max(), 3), flush=True)
        make(who, p, raw, out)
        print(who, "done", round(time.time() - t, 1), flush=True)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    main(args[0], os.environ.get("OFFICE_WORK", args[0]), args[1:] or list(PRESETS))
