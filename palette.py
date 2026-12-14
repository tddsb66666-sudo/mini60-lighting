# -*- coding: utf-8 -*-
"""底色模块（可插拔）

职责单一：给出 61 个键"此刻"的颜色。
不含按键逻辑、不含特效 —— 特效在 reactive.py 里，
它接受"任意底色"作为输入，所以底色和特效可以自由组合。

底色有两种：
  静态的（Static）—— 颜色不变
  会动的（Shuffle）—— 每键随机色，隔一会儿自己换一批，渐变过去

要新增一种底色：写一个返回 provider 的工厂，注册到 STYLES 即可。
provider 只需要一个方法 render(now) -> [(r,g,b)] * 61。
"""
import colorsys
import math
import random
import time

import keymap as KM
import motion
from snake import Snake, MARKS, MARK_V, MARK_X

NKEY = KM.NKEY
DEFAULT = 'order'


def _hsv(h, s, v):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def _u(k, diag=0.22):
    """键位归一化到 0~1。diag 是纵向占的权重（0 = 纯横向渐变）

    横向除以 15（整把键盘 15u 宽），纵向除以 4（5 行 = 4u）。
    """
    x, y = KM.POS[k]
    return (x / 15.0) * (1.0 - diag) + (y / 4.0) * diag


# ---------------------------------------------------------------- 静态底色

class Static:
    def __init__(self, cols):
        self.cols = [tuple(int(v) for v in c) for c in cols]

    def render(self, now=None):
        return list(self.cols)


class Shuffle:
    """每键随机乱色，而且会自己变。

    每隔 hold 秒换一批新随机色，用 blend 秒平滑渐变过去，
    所以不是"啪"地跳，而是一直在流动地变。

    mult 是全局速度倍率（1.0 = 各样式原本的节奏）。调它只影响快慢，
    不改「用哪套颜色」——所以换样式不会把速度带跑。
    """

    def __init__(self, hold=0.9, blend=0.55, sat_lo=0.55, sat_hi=0.95, seed=None,
                 palette=None):
        self.hold = hold
        self.blend = blend
        self.mult = 1.0
        self.rnd = random.Random(seed)
        self.sat_lo = sat_lo
        self.sat_hi = sat_hi
        self.palette = [tuple(c) for c in palette] if palette else None
        self._swap = None
        self._from = None
        self._to = None
        self._last = None

    def set_mult(self, mult):
        """全局换色速度倍率：>1 更快，<1 更慢。"""
        self.mult = max(0.05, float(mult))

    def _rand_col(self):
        if self.palette:
            return self.rnd.choice(self.palette)
        return _hsv(self.rnd.random(), self.rnd.uniform(self.sat_lo, self.sat_hi), 1.0)

    def _new_target(self):
        return [self._rand_col() for _ in range(NKEY)]

    def render(self, now=None):
        now = time.time() if now is None else now
        hold = self.hold / self.mult      # 倍率只改节奏，不改颜色
        blend = self.blend / self.mult
        if self._swap is None:
            self._from = self._new_target()
            self._to = self._new_target()
            self._swap = now
        # 到点就换一批：从"当前看到的颜色"出发，避免闪跳
        while now - self._swap >= hold:
            self._from = self._last if self._last is not None else self._to
            self._to = self._new_target()
            self._swap += hold
        p = (now - self._swap) / blend if blend > 0 else 1.0
        if p >= 1.0:
            out = list(self._to)
        else:
            out = [(int(a[0] + (b[0] - a[0]) * p),
                    int(a[1] + (b[1] - a[1]) * p),
                    int(a[2] + (b[2] - a[2]) * p))
                   for a, b in zip(self._from, self._to)]
        self._last = out
        return out


def rainbow(start=0.12, span=0.46, sat=0.60, val=1.0, diag=0.22):
    """彩虹渐变（按色相线性走）

    start 起点色相（0=红, 0.17=黄, 0.33=绿, 0.5=青, 0.67=蓝, 0.83=紫）
    span  跨越多少色相，1.0 表示走满整个色环（首尾都是红）
    diag  纵向参与渐变的程度，0 表示每列同色

    注意：色环上绿色、青色占的"色相宽度"比红色大得多，按色相均分的话
    看上去就是绿+蓝特别多、红黄紫很少。想要"每种颜色一样多"用 spectrum()。
    """
    return [_hsv(start + _u(k, diag) * span, sat, val) for k in range(NKEY)]


# 七种颜色在色环上的实际位置。位置（左边那个数）是均分的，
# 色相（右边那个数）按"人眼看起来是不是换了个颜色"取边界，
# 所以红橙黄绿青蓝紫每种颜色能分到的键数一样多。
_SPECTRUM = [
    (0.000, 0.000),   # 红
    (0.143, 0.062),   # 橙
    (0.286, 0.140),   # 黄
    (0.429, 0.320),   # 绿
    (0.571, 0.470),   # 青
    (0.714, 0.605),   # 蓝
    (0.857, 0.775),   # 紫
    (1.000, 0.985),   # 回到红
]


def _spectrum_hue(t):
    """把 0~1 的进度换成色相（分段线性：每段占的宽度一样，色相跨度不一样）"""
    t = t % 1.0
    for i in range(len(_SPECTRUM) - 1):
        t0, h0 = _SPECTRUM[i]
        t1, h1 = _SPECTRUM[i + 1]
        if t <= t1:
            p = (t - t0) / (t1 - t0)
            return h0 + (h1 - h0) * p
    return _SPECTRUM[-1][1]


def spectrum(sat=0.92, val=1.0, diag=0.0):
    """均匀彩虹：红→橙→黄→绿→青→蓝→紫，每种颜色占的键数一样多。

    这就是"颜色占比均匀"的版本 —— 不会像纯色相均分那样被绿色、蓝色吃掉大半。
    """
    return [_hsv(_spectrum_hue(_u(k, diag)), sat, val) for k in range(NKEY)]


def spectrum_band(c0=2.5, c1=10.5, sat=0.92, val=1.0):
    """中间窄带的均匀彩虹：c0~c1 这几列里走完全部七种颜色，
    左右超出部分的颜色接着往下走（绕回色环），所以两边也是彩色，不会糊成一片红。
    """
    out = []
    span = max(1e-6, c1 - c0)
    for k in range(NKEY):
        x, y = KM.POS[k]
        out.append(_hsv(_spectrum_hue((x - c0) / span), sat, val))
    return out


def rainbow_band(start=0.0, span=1.0, c0=4.0, c1=9.0, sat=0.62, val=1.0):
    """窄带彩虹：只在 c0~c1 这几列之间走完整个色环，左右两边停在端点色。"""
    out = []
    for k in range(NKEY):
        x, y = KM.POS[k]
        t = (x - c0) / max(1e-6, (c1 - c0))
        t = 0.0 if t < 0 else (1.0 if t > 1 else t)
        out.append(_hsv(start + t * span, sat, val))
    return out


def solid(color):
    c = tuple(int(v) for v in color)
    return [c] * NKEY


def random_keys(seed=20261118, sat_lo=0.55, sat_hi=0.95, val_lo=0.85, val_hi=1.0):
    """每键一个固定随机色（种子固定，静止不动）"""
    rnd = random.Random(seed)
    return [_hsv(rnd.random(), rnd.uniform(sat_lo, sat_hi), rnd.uniform(val_lo, val_hi))
            for _ in range(NKEY)]


# ---------------------------------------------------------------- 少女系配色
# 少女系分三档，色系一样（粉/蜜桃/柠檬/薄荷/蓝/紫），只是"艳"的程度不同。
# 关键指标是"白占比"= 最暗那一路 / 255：灯是加法混光，最暗那路等于白光，
# 白光占比越高，61 颗键一起亮就越容易糊成一片亮白。
#   淡   ：白 60~73%，最柔，但整块键盘会看着发白（原马卡龙版，保留）
#   微艳 ：白 41~50%，颜色隐约能分出来，还是软的（新加的中间档）
#   糖果 ：白 24~37%，颜色明确，像糖果铺子（最艳）
GIRLY_SOFT = [
    (255, 176, 196),   # 樱花粉
    (255, 150, 168),   # 珊瑚粉
    (255, 196, 168),   # 蜜桃
    (255, 232, 178),   # 奶油黄
    (176, 240, 205),   # 薄荷绿
    (178, 208, 255),   # 婴儿蓝
    (214, 186, 250),   # 薰衣草
    (245, 182, 232),   # 淡紫粉
]

GIRLY_MID = [
    (255, 120, 150),   # 樱花粉（艳一档）
    (255, 105, 130),   # 珊瑚粉（艳一档）
    (255, 150, 115),   # 蜜桃（艳一档）
    (255, 200, 120),   # 奶油黄（艳一档）
    (110, 225, 175),   # 薄荷绿（艳一档）
    (120, 175, 255),   # 婴儿蓝（艳一档）
    (160, 125, 250),   # 薰衣草（艳一档）
    (230, 120, 210),   # 淡紫粉（艳一档）
]

GIRLY_CANDY = [
    (255, 80, 140),    # 糖果粉（主色）
    (255, 60, 90),     # 莓果红
    (255, 130, 70),    # 蜜桃橙
    (255, 215, 70),    # 柠檬黄
    (70, 240, 180),    # 薄荷绿
    (80, 170, 255),    # 天空蓝
    (150, 95, 255),    # 薰衣草
    (235, 85, 215),    # 樱花紫
]

GIRLY = GIRLY_CANDY   # 兼容旧写法（默认=糖果）


def random_girly(seed=20261119, palette=None):
    """每键一个固定的少女系颜色（静止不动的版本用）"""
    rnd = random.Random(seed)
    return [rnd.choice(palette or GIRLY) for _ in range(NKEY)]


# ---------------------------------------------------------------- 爱心图案
# 键位按"键名"写，因为同一列在不同行的 x 并不一样（见 keymap.py 的真实配列），
# 用键名才不会错位。
# 这是狼蛛官方那套爱心（用户从网上找到的键位）：
#   心尖 = 右 Alt（10.625u）
#   往上一排 M , . /        4 键
#   再上一排 J K L ; '      5 键
#   再上一排 U I O P [ ]    6 键
#   最顶上一排 两个 + 两个   （8 9 ｜凹口 "0"｜ - =）
# 每行的中点都落在 10.25~10.62u 之间，所以这颗心是偏右的，形状不会歪。
_HEART_ROWS = [
    ['8', '9', '-', '='],                    # 第 1 行：两瓣，各 2 键，中间"0"是凹口
    ['U', 'I', 'O', 'P', '[', ']'],          # 第 2 行：最宽
    ['J', 'K', 'L', ';', "'"],               # 第 3 行
    ['M', ',', '.', '/'],                    # 第 4 行
    ['RAlt'],                                # 第 5 行：心尖
]


def _resolve(rows):
    by_name = {}
    for i, n in enumerate(KM.NAME):
        by_name.setdefault(n, i)
    out = []
    for row in rows:
        for n in row:
            if n in by_name:
                out.append(by_name[n])
    return out


HEART_KEYS = _resolve(_HEART_ROWS)

# 这些爱心键永远比别的爱心键暗一点（用户要求：M 也用红色，但深浅随时低一头）
HEART_DIM = {'M': 0.70}


def heart(on=(255, 0, 0), off=(0, 0, 0), rows=None, dim=None):
    """爱心图案：心内的键点亮，其余背景色

    on 默认纯红 (255,0,0)：绿蓝都是 0，不会发粉。
    dim 是"比别的爱心键暗一点"的键：{键名: 亮度倍数}，默认 M 比旁边暗三成
    （M 在爱心左下角，压暗一点爱心边缘才收得进去，不会鼓出一块）。
    """
    keys = set(_resolve(rows)) if rows else set(HEART_KEYS)
    if dim is None:
        dim = HEART_DIM
    factor = {}
    for i, n in enumerate(KM.NAME):
        if n in dim:
            factor.setdefault(i, dim[n])
    out = []
    for k in range(NKEY):
        if k in keys:
            f = factor.get(k, 1.0)
            out.append((int(on[0] * f), int(on[1] * f), int(on[2] * f)))
        else:
            out.append(tuple(off))
    return out


class HeartJump:
    """爱心 + 底色；爱心自己从 L 键开始一圈圈往外跳。

    亮环从 L 的灯珠位置出发，逐渐推到爱心最外沿，走过的地方由暗红回到纯红，
    走完一圈再从 L 重新开始 —— 看上去就是光一跳一跳地往外扩。
    M 键在任何时刻都比别的爱心键暗一档（`dim`），所以它也是红的，但永远浅一头。
    """

    def __init__(self, period=1.3, vmin=0.40, vmax=1.0, width=0.90,
                 on=(255, 0, 0), off=(0, 0, 0), dim=None, origin='L'):
        self.period = period   # 跳一圈的时间（秒）
        self.vmin = vmin       # 环外的暗红亮度（0.55 = 暗红）
        self.vmax = vmax       # 环走到时最亮
        self.width = width     # 环的厚度（格）
        self.on = on
        self.off = off         # 背景（现在是纯白）
        self.dim = dict(HEART_DIM if dim is None else dim)
        self.keys = set(HEART_KEYS)
        self.cx, self.cy = KM.POS[KM.NAME.index(origin)]
        self.dmax = max(math.hypot(KM.POS[k][0] - self.cx, KM.POS[k][1] - self.cy)
                        for k in self.keys)
        self.factor = {}
        for i, n in enumerate(KM.NAME):
            if n in self.dim and i in self.keys:
                self.factor.setdefault(i, self.dim[n])
        self.t0 = time.time()

    def render(self, now=None):
        now = time.time() if now is None else now
        p = ((now - self.t0) % self.period) / self.period
        r = p * (self.dmax + self.width)     # 环一路推到爱心最外沿再淡出
        w = self.width
        out = []
        for k in range(NKEY):
            if k not in self.keys:
                out.append(self.off)
                continue
            px, py = KM.POS[k]
            d = math.hypot(px - self.cx, py - self.cy)
            v = self.vmin + (self.vmax - self.vmin) * math.exp(-((d - r) / w) ** 2)
            v *= self.factor.get(k, 1.0)
            out.append((int(self.on[0] * v), int(self.on[1] * v), int(self.on[2] * v)))
        return out


# ---------------------------------------------------------------- 爱心 + 底色
# 红色在色环对面是青色，反差最大。背景就在 青(0.49) → 蓝(0.60) → 蓝紫(0.70)
# 之间来回走，色带是斜的，而且一直在动；爱心那 20 个键固定纯红、不参与流动。

class Flow:
    """纯红爱心 + 斜向流动的青色背景（不用黑色，和红反差最大）

    亮暗顺序：最亮的是青（离红最远的那头），最暗的是蓝紫 —— 这样背景整体压下去，
    红色爱心跳出来。`mid_keys` 里的键（默认 M）不点红，取"红和当地背景各一半"
    的中间色，让爱心边上有过渡，不硬。
    """

    def __init__(self, speed=0.085, bands=2.2, hue0=0.49, hue1=0.70,
                 sat=1.0, vlo=0.32, vhi=0.62, red=(255, 0, 0),
                 mid_keys=(), mid_val=0.85):
        self.speed = speed     # 流动速度：圈/秒（越大越快）
        self.bands = bands     # 斜着看能看见几条色带
        self.hue0 = hue0       # 青
        self.hue1 = hue1       # 蓝紫
        self.sat = sat
        self.vlo = vlo         # 最暗处亮度
        self.vhi = vhi         # 最亮处亮度（压低一点，红色才抢眼）
        self.red = red
        self.mid_val = mid_val
        self.keys = set(HEART_KEYS)
        self.mid = set()
        for n in mid_keys:
            if n in KM.NAME:
                i = KM.NAME.index(n)
                self.mid.add(i)
                self.keys.discard(i)

    def _parts(self, k, now):
        """返回 (色相, 0~1 的摆动量 s)"""
        x, y = KM.POS[k]
        # 斜向坐标：横向 1u 和纵向 1u 权重相同 → 色带就是 45° 斜的
        d = (x + y) / 20.0
        u = (d * self.bands - now * self.speed) % 1.0
        s = 0.5 - 0.5 * math.cos(2.0 * math.pi * u)      # 0→1→0 平滑来回
        return self.hue0 + (self.hue1 - self.hue0) * s, s

    def render(self, now=None):
        now = time.time() if now is None else now
        out = []
        for k in range(NKEY):
            if k in self.keys:
                out.append(self.red)
                continue
            hue, s = self._parts(k, now)
            # 亮暗和色相反着走：青色那端最亮，蓝紫那端最暗
            val = self.vlo + (self.vhi - self.vlo) * (0.25 + 0.75 * (1.0 - s))
            if k in self.mid:
                # 中间色：沿"红 → 品红 → 蓝紫"这条路取一半，比直接混 RGB 干净
                mid_h = ((1.0 + hue) / 2.0) % 1.0
                out.append(_hsv(mid_h, self.sat, self.mid_val))
            else:
                out.append(_hsv(hue, self.sat, val))
        return out


# ---------------------------------------------------------------- 固定画面（观察闪烁用）


def mark_cols(won):
    """把贪吃蛇死亡特效里的叉 / 勾单独拿出来做成一张静止画面。

    用途：贪吃蛇一直在动，看不清到底是"那几颗键在闪"还是"蛇刚好走过那里"。
    固定成一张不动的画面之后，任何一颗抖动都会立刻跳出来。
    """
    cols = [(0, 0, 0)] * NKEY
    color = MARK_V if won else MARK_X
    for _d, k in MARKS[won]:
        cols[k] = color
    return cols


# ---------------------------------------------------------------- 按顺序

class OrderRainbow:
    """按**灯号顺序**排的一条颜色（Esc=0、1=1、2=2 … FN=60）。

    和键在键盘上的位置无关：第 k 颗灯永远拿 "k/61 那一格" 的颜色。
    所以从 Esc 顺着看下去，颜色应该是一路连续变化的（红→橙→黄→绿→青→蓝→紫），
    相邻两颗的色差基本一样大。哪一颗跟左右接不上、或者干脆黑着，
    就是那一颗有问题 —— 不用记形状、不用等动画走到那儿。
    """

    def __init__(self, period=8.0, sat=0.90, val=1.0):
        self.period = period          # 颜色从 Esc 流到 FN 用多少秒
        self.sat = sat
        self.val = val

    def render(self, now=None):
        now = time.time() if now is None else now
        ph = (now / self.period) % 1.0
        return [_hsv(k / float(NKEY) + ph, self.sat, self.val) for k in range(NKEY)]


# ---------------------------------------------------------------- 体感（陀螺仪）
#
# 数据从 motion.py 来（ESP32 小板 USB 串口 / 内置模拟器 / 静止）。
# 没插陀螺仪时这两个样式就是一片静态的水色，不会报错。
#
# 坐标系：键盘中心为原点，x 右为正，y 下为正，各压到 -1..1。
# 平放时重力方向就是 (0, 1)，所以"水往低处流"默认是往键盘下方流。

_WATER = ((0, 18, 110), (0, 165, 235), (225, 255, 255))
_NORM = None


def _water(t):
    """0..1 → 深蓝 → 青 → 白青，三段插值。"""
    t = max(0.0, min(1.0, float(t)))
    if t < 0.5:
        a, b, u = _WATER[0], _WATER[1], t * 2.0
    else:
        a, b, u = _WATER[1], _WATER[2], (t - 0.5) * 2.0
    return tuple(int(a[j] + (b[j] - a[j]) * u) for j in range(3))


def _norm_pos():
    """键位坐标压到 -1..1（原点在键盘中心），只算一次。"""
    global _NORM
    if _NORM is None:
        xs = [p[0] for p in KM.POS]
        ys = [p[1] for p in KM.POS]
        cx = (max(xs) + min(xs)) / 2.0
        cy = (max(ys) + min(ys)) / 2.0
        rx = max(1e-6, (max(xs) - min(xs)) / 2.0)
        ry = max(1e-6, (max(ys) - min(ys)) / 2.0)
        _NORM = [((x - cx) / rx, (y - cy) / ry) for x, y in KM.POS]
    return _NORM


def _gravity():
    """重力方向单位向量：平放 = (0,1)，倾斜由陀螺仪叠加。"""
    mx, my = motion.tilt()
    gx, gy = mx, 1.0 + my
    n = math.hypot(gx, gy) or 1.0
    return gx / n, gy / n


class TiltFlow:
    """倾斜水流：一道道光带沿重力方向往低处流。

    平放时往下流；把键盘右倾，光带就跟着往右斜。晃一下整块涌一波亮。
    """

    def __init__(self, bands=2.3, speed=0.5, gamma=2.2, wave=0.16):
        self.bands = bands        # 每 1 个单位高度几道光带（故意用非整数，免得行行对齐）
        self.speed = speed        # 每秒流多少（越大越快）
        self.gamma = gamma        # 越大光带越窄、暗区越多
        self.wave = wave          # 波前横向起伏，平放时才不会是一条死板的横带

    def render(self, now=None):
        now = time.time() if now is None else now
        gx, gy = _gravity()
        sh = motion.shake()
        gain = 1.0 + 0.5 * sh
        out = []
        for px, py in _norm_pos():
            d = px * gx + py * gy                  # -1.4..1.4，低处为正
            if self.wave:
                d += self.wave * math.sin(px * 2.6 + now * 0.8)
            w = 0.5 + 0.5 * math.sin((d * self.bands - now * self.speed) * 2 * math.pi)
            c = _water(w ** self.gamma)
            if gain > 1.01:
                c = tuple(min(255, int(v * gain)) for v in c)
            out.append(c)
        return out


class TiltPool:
    """重力积水：低的一侧亮成一片，高的一侧暗下去。

    倾斜越大明暗分界越明显，像真有水积在低处；晃一下整片涌起来。
    """

    def __init__(self, gamma=1.7, lift=0.4):
        self.gamma = gamma
        self.lift = lift          # 晃动时整体抬多少亮度

    def render(self, now=None):
        gx, gy = _gravity()
        sh = motion.shake()
        out = []
        for px, py in _norm_pos():
            d = px * gx + py * gy                  # 低处为正
            lv = 0.5 + 0.5 * d                     # 0..1
            lv = min(1.0, max(0.0, lv) ** self.gamma + self.lift * sh)
            out.append(_water(lv))
        return out


# ---------------------------------------------------------------- 注册表
#
# 只在这里维护：分组 / 键名 / 菜单短名 / 工厂。
#
#   STYLES  {'key': (完整名, 工厂)}                    —— 老格式不变，外面照旧读
#   GROUPS  [(分组名, [(key, 菜单短名), ...]), ...]     —— 托盘菜单按它分层
#
# 完整名 = 「分组 · 短名」，用在托盘提示/日志里；
# 菜单里只显示短名，因为分组名已经写在上一级菜单上，不用每行重复。
#
# 加新底色：往 _SPEC 里加一行 (分组, key, 短名, 工厂)。
# 分组名写重复的就自动并进同一组，分组的菜单顺序 = 首次出现的顺序。

_SPEC = [
    # ------------------------------------------------ 爱心
    ('爱心', 'heart-jump', '从 L 往外跳 · 黑底（M 暗一档）', lambda: HeartJump()),
    ('爱心', 'heart-jump-green', '从 L 往外跳 · 纯绿底', lambda: HeartJump(off=(0, 255, 0))),
    ('爱心', 'heart-jump-cyan', '从 L 往外跳 · 青底', lambda: HeartJump(off=(0, 255, 255))),
    ('爱心', 'heart-jump-fast', '从 L 往外跳 · 快档（0.85 秒一圈）',
     lambda: HeartJump(period=0.85)),
    ('爱心', 'heart-flow', '青底斜向流动', lambda: Flow()),
    ('爱心', 'heart-flow-slow', '青底斜向流动（慢）', lambda: Flow(speed=0.045, bands=1.4)),
    ('爱心', 'heart', '静止 · 黑底', lambda: Static(heart())),
    ('爱心', 'heart-cyan', '静止 · 青底', lambda: Static(heart(off=(0, 255, 255)))),
    ('爱心', 'heart-cyan-dim', '静止 · 青底（暗一档）', lambda: Static(heart(off=(0, 190, 190)))),
    ('爱心', 'heart-yellow', '静止 · 黄底', lambda: Static(heart(off=(255, 255, 0)))),

    # ------------------------------------------------ 少女系
    ('少女系', 'random-girl', '糖果艳粉（颜色最清楚）',
     lambda: Shuffle(hold=1.1, blend=0.9, palette=GIRLY)),
    ('少女系', 'random-girl-fast', '糖果艳粉（换得快）',
     lambda: Shuffle(hold=0.7, blend=0.5, palette=GIRLY)),
    ('少女系', 'random-girl-static', '糖果艳粉（不变）', lambda: Static(random_girly())),
    ('少女系', 'random-girl-mid', '微艳（比淡版深一点，会自己变）',
     lambda: Shuffle(hold=1.1, blend=0.9, palette=GIRLY_MID)),
    ('少女系', 'random-girl-mid-static', '微艳（不变）',
     lambda: Static(random_girly(palette=GIRLY_MID))),
    ('少女系', 'random-girl-soft', '淡（原马卡龙，整块偏白）',
     lambda: Shuffle(hold=1.1, blend=0.9, palette=GIRLY_SOFT)),
    ('少女系', 'random-girl-soft-static', '淡（不变）',
     lambda: Static(random_girly(palette=GIRLY_SOFT))),

    # ------------------------------------------------ 每键随机
    ('随机', 'random', '会自己变', lambda: Shuffle(hold=0.9, blend=0.55)),
    ('随机', 'random-slow', '会自己变（慢）', lambda: Shuffle(hold=1.8, blend=1.2)),
    ('随机', 'random-static', '不变', lambda: Static(random_keys())),
    ('随机', 'random-vivid', '鲜艳版（快）',
     lambda: Shuffle(hold=0.9, blend=0.55, sat_lo=0.96, sat_hi=1.0)),
    ('随机', 'random-vivid-slow', '鲜艳版（慢）',
     lambda: Shuffle(hold=1.8, blend=1.2, sat_lo=0.96, sat_hi=1.0)),

    # ------------------------------------------------ 彩虹
    ('彩虹', 'rainbow-mid', '均匀（七色各占一样多）', lambda: Static(spectrum(0.92, 1.0, 0.0))),
    ('彩虹', 'rainbow-wide', '均匀 + 斜向', lambda: Static(spectrum(0.90, 1.0, 0.42))),
    ('彩虹', 'rainbow-narrow', '中间窄带（8u）', lambda: Static(spectrum_band(3.5, 11.5, 0.92))),
    ('彩虹', 'rainbow-band', '中间窄带（6u）', lambda: Static(spectrum_band(4.5, 10.5, 0.92))),
    ('彩虹', 'rainbow-band2', '三色窄条（最窄）',
     lambda: Static(rainbow_band(0.0, 1.0, 6.0, 9.0, 0.78))),
    ('彩虹', 'rainbow-soft', '淡', lambda: Static(spectrum(0.45, 1.0, 0.0))),

    # ------------------------------------------------ 纯色
    ('纯色', 'black', '全黑（关灯）', lambda: Static(solid((0, 0, 0)))),
    ('纯色', 'white', '暖白', lambda: Static(solid((255, 244, 232)))),
    ('纯色', 'warm', '暖橙', lambda: Static(solid((255, 186, 120)))),
    ('纯色', 'ice', '冷白', lambda: Static(solid((205, 230, 255)))),
    ('纯色', 'red', '红', lambda: Static(solid((255, 40, 40)))),
    ('纯色', 'green', '绿', lambda: Static(solid((40, 255, 90)))),
    ('纯色', 'blue', '蓝', lambda: Static(solid((50, 130, 255)))),

    # ------------------------------------------------ 贪吃蛇（会自己动，算动画不算底色）
    ('贪吃蛇', 'snake', '自己找吃的（正常速度）', lambda: Snake()),
    ('贪吃蛇', 'snake-slow', '自己找吃的（慢一点）', lambda: Snake(interval=0.50)),
    # 每一局都是同一条 S 形路线：第 1 行 Esc→BkSp，第 2 行从右往左，一路扫到底。
    # 食物永远在路线正前方一格，所以每步必吃、必然铺满 → 必然通关亮绿勾，
    # 绿勾停 1.8 秒再从头扫一遍。专门用来看「哪一颗键在闪」的。
    ('贪吃蛇', 'snake-scan', '逐行扫满全键盘（必通关，绿勾循环）',
     lambda: Snake(quest=1.0, one_way=True, win_hold=1.8)),
    # 配色版：蛇头纯白，蛇身**亮着的时候颜色不变**，蛇走过那格就熄灭（留 0.18s 余像）。
    # 动作全靠"头这边亮起来、尾巴那边灭下去"，所以比彩虹身 / 流动亮带都看得清。
    # 食物一帧换一个颜色（0.065s，已经是这个帧率的上限）。
    ('贪吃蛇', 'snake-solid', '白蛇头 + 纯绿身（走过即灭，食物急闪）',
     lambda: Snake(scheme='solid', interval=0.55)),
    ('贪吃蛇', 'snake-solid-ice', '白蛇头 + 冰蓝身（走过即灭，食物急闪）',
     lambda: Snake(scheme='solid', interval=0.55, body=(0, 170, 255))),
    ('贪吃蛇', 'snake-solid-map', '白蛇头 + 每格固定色（同一格永远同色）',
     lambda: Snake(scheme='map', interval=0.55)),

    # ------------------------------------------------ 顺序（按灯号，不看坐标）
    ('顺序', 'order', '按灯号排的彩虹（流动）', lambda: OrderRainbow()),
    ('顺序', 'order-still', '按灯号排的彩虹（不动，最好认）', lambda: OrderRainbow(period=1e9)),

    # ------------------------------------------------ 体感（要陀螺仪，没插也能选）
    ('体感', 'tilt-flow', '倾斜水流（光带往低处流）', lambda: TiltFlow()),
    ('体感', 'tilt-pool', '重力积水（低处亮，晃一下涌起）', lambda: TiltPool()),
]


def _build_registry(spec):
    """把 _SPEC 展开成 STYLES + GROUPS，顺手挡住重复 key。"""
    styles, groups, index = {}, [], {}
    for grp, key, short, factory in spec:
        if key in styles:
            raise ValueError('STYLES 里重复的 key: %s' % key)
        styles[key] = ('%s · %s' % (grp, short), factory)
        if grp not in index:
            index[grp] = []
            groups.append((grp, index[grp]))
        index[grp].append((key, short))
    return styles, groups


STYLES, GROUPS = _build_registry(_SPEC)


def menu_groups():
    """托盘菜单用：[(分组名, [(key, 菜单短名), ...]), ...]，顺序就是菜单顺序"""
    return GROUPS


_providers = {}
_SPEED = 1.0      # 全局换色速度倍率：>1 更快，1.0 = 各样式原本的节奏


def set_speed(mult):
    """调「会自己变」的那些样式（Shuffle 家族）的快慢，不影响用哪套颜色。

    换样式不会把速度带跑：新样式在实例化时也会继承当前倍率。
    """
    global _SPEED
    _SPEED = max(0.05, float(mult))
    for inst in _providers.values():
        if hasattr(inst, 'set_mult'):
            inst.set_mult(_SPEED)


def get_speed():
    return _SPEED


def provider(style):
    if style not in STYLES:
        style = DEFAULT
    if style not in _providers:
        inst = STYLES[style][1]()
        if hasattr(inst, 'set_mult'):
            inst.set_mult(_SPEED)
        _providers[style] = inst
    return _providers[style]


def render(style, now=None):
    """取某底色此刻的 61 个颜色"""
    return provider(style).render(now)


def get(style):
    """兼容旧调用：取一次颜色快照"""
    return provider(style).render()


def label(style):
    return STYLES.get(style, (style,))[0]


def clear_cache():
    _providers.clear()
