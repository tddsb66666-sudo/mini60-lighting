# -*- coding: utf-8 -*-
"""对比三种按键波的形状 —— 直接跑 reactive.py 里的真实类，不复制公式。

离线跑，不连键盘。生成 ripple_shapes.png。

三个特效共用同一组面板滑块（速度/强度/厚度），这里按 kbld._effect_kw()
的翻译给参数，所以图上看到的就是键盘上的默认效果。
"""
import math

from PIL import Image, ImageDraw, ImageFont

import keymap as KM
import palette
import reactive as RX

BASE = palette.render('rainbow-mid', 0.0)
KEY = 'G'
SPEED = 8.0
WIDTH = 0.95            # 面板「厚度」滑块默认值的原始值
TIMES = (0.15, 0.35, 0.60, 0.90, 1.20)
T0 = 1000.0             # 假的时间原点，避免和真实时钟混在一起

FONT = None
for _p in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/simhei.ttf'):
    try:
        FONT = ImageFont.truetype(_p, 17)
        break
    except Exception:
        pass
if FONT is None:
    FONT = ImageFont.load_default()
try:
    SMALL = ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', 13)
except Exception:
    SMALL = FONT

U = 30
GAP = 3
PAD = 18
TOP = 78
LABEL_W = 190
PANEL_W = 560
PANEL_H = 178

IDX = KM.NAME.index(KEY)
RX0, RY0 = KM.POS[IDX]


def key_rect(k):
    x, y = KM.POS[k]
    w = [v for row in KM.ROW_WIDTHS for v in row][k]
    return (x - w / 2) * U + GAP / 2, y * U + GAP / 2, w * U - GAP, U - GAP


def draw_board(d, ox, oy, cols):
    for k in range(KM.NKEY):
        x, y, w, h = key_rect(k)
        d.rounded_rectangle([ox + x, oy + y, ox + x + w, oy + y + h],
                            radius=4, fill=cols[k])


def fire(eff, t):
    """在时刻 t 于 KEY 键起一个波（绕过 cooldown/锁，直接塞列表）。"""
    with eff._lock:
        eff.ripples.append((t, RX0, RY0))


def render(eff, t):
    fire(eff, T0)
    return eff.apply(BASE, now=T0 + t)


# 三个特效的构造参数 = kbld._effect_kw() 的翻译结果
def make_ripple():
    return RX.Ripple(speed=SPEED, dark=1.0, width=WIDTH)


def make_splash():
    return RX.Splash(speed=SPEED, dark=1.0, tail=3.4 * WIDTH)


def make_sharp():
    return RX.SplashSharp(speed=SPEED, dark=1.0,
                          tail=2.1 * WIDTH, lead=0.5 * WIDTH)


VARIANTS = [
    ('A 暗环扩散（ripple）',
     '只有环带上的键变暗，环内环外都是原色\n怎么调都还是「一圈」',
     make_ripple),
    ('B 按键水波（splash）',
     '波前那条线最深，往内拖 %.1f 格尾巴\n波扫过的键全都参与 → 一片水波'
     % (3.4 * WIDTH),
     make_splash),
    ('C 收窄前缘（splash-sharp）',
     '最暗点落在波前内侧 %.2f 格，尾巴只有 %.1f 格\n边缘有坡度，像水滴落下去那一圈'
     % (0.5 * WIDTH, 2.1 * WIDTH),
     make_sharp),
]

W = LABEL_W + len(TIMES) * (PANEL_W + 14) + PAD
H = TOP + len(VARIANTS) * (PANEL_H + 30) + 20
img = Image.new('RGB', (W, H), (16, 18, 22))
d = ImageDraw.Draw(img)

d.text((PAD, 12), '按键波三种形状对比  ·  按 %s 键  ·  彩虹底色  ·  speed=%.0f 格/秒'
       % (KEY, SPEED), font=FONT, fill=(230, 232, 238))
d.text((PAD, 38), '时间从左到右：%s 秒（波前半径 %s 格）'
       % (' / '.join('%.2f' % t for t in TIMES),
          ' / '.join('%.1f' % (t * SPEED) for t in TIMES)),
       font=SMALL, fill=(140, 148, 163))

for row, (name, note, mk) in enumerate(VARIANTS):
    oy = TOP + row * (PANEL_H + 30)
    d.text((PAD, oy + 6), name, font=FONT, fill=(63, 217, 192))
    for i, line in enumerate(note.split('\n')):
        d.text((PAD, oy + 34 + i * 20), line, font=SMALL, fill=(140, 148, 163))
    for col, t in enumerate(TIMES):
        ox = LABEL_W + col * (PANEL_W + 14)
        cols = render(mk(), t)
        draw_board(d, ox, oy, cols)
        n = sum(1 for k in range(KM.NKEY) if cols[k] != BASE[k])
        d.text((ox, oy + PANEL_H - 2), 't=%.2fs  参与 %d 格' % (t, n),
               font=SMALL, fill=(110, 118, 132))

img.save('ripple_shapes.png')
print('已生成 ripple_shapes.png  (%dx%d)' % (W, H))
