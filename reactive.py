# -*- coding: utf-8 -*-
"""特效模块（可插拔）

特效 = 叠加在"任意底色"上面的东西。它不关心底色是什么颜色、
也不关心底色从哪来（渐变色、单色、每键随机、甚至外部动画帧），
只接收一个长度 61 的颜色列表，返回叠加之后的列表。

这样底色和特效就彻底分开了：
    底色 palette.py   决定"不按键时是什么颜色"
    特效 本文件        决定"按键时颜色怎么动"

要新增特效：写一个带 on_key/apply 的类，注册到 EFFECTS 即可。
"""
import math
import threading
import time

import keymap as KM

NKEY = KM.NKEY

class Ripple:
    """暗环扩散：按下某键 → 从那一格向外扩一圈"变暗"的环

    环扫过之后恢复原色，所以任何时候都不会留下暗点。
    底色是什么颜色它就压暗什么颜色，因此可以配任何底色。
    """

    key = 'ripple'

    def __init__(self, speed=8.0, width=0.95, dark=1.00, max_r=19.0,
                 fade=0.35, limit=24, cooldown=0.45, ease=0.0):
        self.speed = speed      # 扩散速度：格/秒
        self.width = width      # 环的半宽（格）：|d-r| < width 的键才动
        self.dark = dark        # 环最深处压暗比例，1.00 = 环心那条线上直接纯黑
        self.max_r = max_r      # 向外扩散的最大半径；覆盖全键盘后淡出
        self.fade = fade        # 扩到最远半径前的收尾淡出比例
        self.limit = limit      # 同时存在的环上限
        self.cooldown = cooldown  # 同一颗键两次触发的最小间隔（秒），吃掉长按的自动重复
        self.ease = ease        # 起始淡入时间；0 = 一按就全浓度
        self.ripples = []       # [(t0, x, y)]
        self._last = {}         # idx -> 上次触发时间，用来吃掉长按的自动重复
        self._lock = threading.Lock()  # 按键监听线程与渲染线程共用涟漪列表

    def on_key(self, idx, down):
        if not (down and idx is not None and 0 <= idx < NKEY):
            return
        now = time.time()
        # Windows 在按住不放时会不停重发"按下"（打字时字母连发就是这个），
        # 不去重的话每秒会叠三十个环，那一片就在全黑和原色之间高频跳，看着就是颤动乱闪。
        with self._lock:
            if now - self._last.get(idx, -1e9) < self.cooldown:
                return
            self._last[idx] = now
            x, y = KM.POS[idx]
            self.ripples.append((now, x, y))
            if len(self.ripples) > self.limit:
                del self.ripples[:-self.limit]

    def clear(self):
        with self._lock:
            self.ripples.clear()
            self._last.clear()

    def active(self, now=None):
        with self._lock:
            return bool(self.ripples)

    def apply(self, cols, now=None):
        now = time.time() if now is None else now
        # 按键回调和渲染循环异步运行；必须在锁内清理/快照，避免刚按下的波被
        # 同一帧的过期波清理覆盖掉。now 可能早于回调的时间戳最多一个帧周期，
        # 负年龄钳到 0，让新波从中心键开始，而不是先空等一帧。
        with self._lock:
            alive = [r for r in self.ripples
                     if max(0.0, now - r[0]) * self.speed <= self.max_r]
            self.ripples = alive
        if not alive:
            return cols

        out = list(cols)          # 不改动传入列表（它可能是缓存或动画帧）
        width = self.width
        for t0, rx, ry in alive:
            r = max(0.0, (now - t0) * self.speed)
            fade = 1.0
            tail = self.max_r * self.fade
            if r > self.max_r - tail:
                fade = max(0.0, (self.max_r - r) / tail)
            if fade <= 0.0:
                continue
            ease = min(1.0, (now - t0) / self.ease) if self.ease > 0 else 1.0
            fade *= ease
            for k in range(NKEY):
                px, py = KM.POS[k]
                dx = px - rx
                dy = py - ry
                off = abs(math.sqrt(dx * dx + dy * dy) - r)
                if off >= width:
                    continue
                depth = self.dark * (1.0 - off / width) * fade
                cr, cg, cb = out[k]
                out[k] = (int(cr * (1.0 - depth)),
                          int(cg * (1.0 - depth)),
                          int(cb * (1.0 - depth)))
        return out


class Splash(Ripple):
    """按键水波：QMK 式**实心波** —— 波前处最深，往内线性淡出。

    业界（QMK 的 solid_splash）就是这么算的：

        effect = tick - dist        # 波前扫过这个键多久了
        if effect > 255: 255        # 波前还没到 → 不参与
        v += 255 - effect           # 波前处最强，线性淡出

    和 Ripple（暗环）最关键的差别：
      Ripple 只有环带上的键变暗，环内环外都是原色 → 怎么调都是"一圈"；
      Splash 是**所有被波扫过的键都参与**，拖一条尾巴 → 是"一片水波"。

    另外两点也从 QMK 抄来：
      · 多个波重叠处取 **max**，不是累加 —— 不会越叠越黑；
      · 每个键按"波前扫过多久"**独立淡出**，所以波是走过去的，不是整体变淡。
    """

    key = 'splash'

    def __init__(self, speed=8.0, tail=3.2, dark=1.00, max_r=19.0,
                 fade=0.35, limit=24, cooldown=0.45, ease=0.0):
        Ripple.__init__(self, speed=speed, width=0.0, dark=dark, max_r=max_r,
                        fade=fade, limit=limit, cooldown=cooldown, ease=ease)
        self.tail = tail          # 尾巴长度（格）：波前扫过后多久淡到 0

    def _depth(self, passed):
        """波前扫过这个键 passed 格之后，它该被压多暗（0 ~ dark）。"""
        if passed < 0:
            return 0.0            # 波前还没到
        return self.dark * (1.0 - passed / self.tail)

    def apply(self, cols, now=None):
        now = time.time() if now is None else now
        with self._lock:
            alive = [r for r in self.ripples
                     if max(0.0, now - r[0]) * self.speed <= self.max_r]
            self.ripples = alive
        if not alive:
            return cols

        depth = [0.0] * NKEY
        for t0, rx, ry in alive:
            r = max(0.0, (now - t0) * self.speed)
            fade = 1.0
            fin = self.max_r * self.fade
            if r > self.max_r - fin:
                fade = max(0.0, (self.max_r - r) / fin)
            if fade <= 0.0:
                continue
            ease = min(1.0, (now - t0) / self.ease) if self.ease > 0 else 1.0
            fade *= ease
            for k in range(NKEY):
                px, py = KM.POS[k]
                passed = r - math.hypot(px - rx, py - ry)
                d = self._depth(passed) * fade
                if d > depth[k]:
                    depth[k] = d          # 多波取 max，不累加

        out = list(cols)          # 不改动传入列表（它可能是缓存或动画帧）
        for k in range(NKEY):
            d = depth[k]
            if d <= 0.0:
                continue
            cr, cg, cb = out[k]
            out[k] = (int(cr * (1.0 - d)), int(cg * (1.0 - d)), int(cb * (1.0 - d)))
        return out


class SplashSharp(Splash):
    """按键水波（收窄前缘）：最暗点落在波前**内侧** lead 格，尾巴更短。

    Splash 的波前就是最暗的那条线，边缘是一刀切；
    这里让深度从 0 升到最深只占 lead 格，于是外缘有一点点坡度，
    看起来像水滴落下去那一圈，而不是一条硬边。
    """

    key = 'splash-sharp'

    def __init__(self, speed=8.0, tail=2.0, lead=0.5, dark=1.00, max_r=19.0,
                 fade=0.35, limit=24, cooldown=0.45, ease=0.0):
        Splash.__init__(self, speed=speed, tail=tail, dark=dark, max_r=max_r,
                        fade=fade, limit=limit, cooldown=cooldown, ease=ease)
        self.lead = lead          # 前缘宽度（格）：从 0 升到最深要多久

    def _depth(self, passed):
        if passed < 0:
            return 0.0
        if passed < self.lead:
            return self.dark * (passed / self.lead)          # 前缘：0 → 最深
        return self.dark * (1.0 - (passed - self.lead) / self.tail)  # 尾部：最深 → 0


class Pulse:
    """呼吸：整块底色按正弦缓慢明暗呼吸，不响应按键。

    用来验证"特效独立"这件事 —— 它同样能配任何底色。
    """

    key = 'pulse'

    def __init__(self, period=3.2, low=0.35):
        self.period = period
        self.low = low
        self.t0 = time.time()

    def on_key(self, idx, down):
        pass

    def clear(self):
        self.t0 = time.time()

    def active(self, now=None):
        return True

    def apply(self, cols, now=None):
        now = time.time() if now is None else now
        k = (math.sin((now - self.t0) / self.period * 2 * math.pi) + 1) / 2
        f = self.low + (1.0 - self.low) * k
        return [(int(r * f), int(g * f), int(b * f)) for r, g, b in cols]


class Heartbeat:
    """怦然心动：整块底色按"咚—咚"的心跳节奏脉动。

    一个周期里两下：第一下短促有力，隔一小会儿第二下稍弱，
    然后安静一段时间，再来一轮。配爱心底色就是"心跳的爱心"。
    因为它只做整体明暗，所以配任何底色都成立。
    """

    key = 'heartbeat'

    def __init__(self, period=0.95, low=0.32, second=0.55):
        self.period = period      # 一次心跳 + 停顿的总时长（秒）
        self.low = low            # 静息亮度（0.32 = 平时还有 32%，爱心看得见）
        self.second = second      # 第二下比第一下弱多少
        self.t0 = time.time()

    def on_key(self, idx, down):
        pass

    def clear(self):
        self.t0 = time.time()

    def active(self, now=None):
        return True

    def apply(self, cols, now=None):
        now = time.time() if now is None else now
        p = ((now - self.t0) % self.period) / self.period
        first = math.exp(-((p - 0.03) / 0.048) ** 2)          # 第一下（更短更狠）
        second = math.exp(-((p - 0.21) / 0.055) ** 2)         # 第二下
        f = self.low + (1.0 - self.low) * (first + self.second * second)
        f = min(1.0, f)
        return [(int(r * f), int(g * f), int(b * f)) for r, g, b in cols]


class HeartWave:
    """两道光波，同一个节拍（一圈 period 秒）：

    ① 从 L 键往外推的一圈"暗环"：只是把走过的那一格压暗一点（亮度乘 ring），
       环外一律保持底色原样 —— 所以底色和爱心平时是满亮度，对比度不丢。
       压暗不改色相，红还是红，不会变粉。
    ② 白波：从 **Esc 和左 Ctrl 两个角**同时出发往右推，强度恒定（不渐强），
       推到爱心左边缘（side_reach ≈ 7.57 格）就停住淡掉 ——
       **止于爱心，不穿过去**，爱心那几格也一律不洗白。

    两波都是恒定强度，所以一路都能看见在走，不会"前半程看不见、像停在原地"。
    """

    key = 'wave'

    def __init__(self, period=1.9, rmax=4.9, width=0.62, ring=0.45,
                 side_reach=7.57, side_tail=0.55, side_rmax=13.4,
                 side_width=0.85, side_amt=0.92,
                 accent=(255, 255, 255), origin='L'):
        self.period = period          # 一圈跑完的时间（秒）
        self.rmax = rmax              # L 那一圈最远扩到几格
        self.width = width            # L 那一圈的厚度（格）
        self.ring = ring              # 环压到多亮（0.45 = 压掉一半多，走过就恢复）
        self.side_reach = side_reach  # 白波最远走到哪（= 爱心左边缘到两个角的距离）
        self.side_tail = side_tail    # 走到头之后淡掉需要多远（爱心是堵墙，不穿过去）
        self.side_rmax = side_rmax    # 只用来跟 L 那一圈对齐节拍
        self.side_width = side_width  # 白波的厚度
        self.side_amt = side_amt      # 白波的浓度（恒定，全程一样）
        self.accent = accent
        self.keep = set()             # 爱心那几格：白波不碰（由 kbld 传进来）
        self.t0 = time.time()
        self.cx, self.cy = KM.POS[KM.NAME.index(origin)]
        self.sx, self.sy = KM.POS[KM.NAME.index('Esc')]
        self.tx, self.ty = KM.POS[KM.NAME.index('LCtrl')]

    def on_key(self, idx, down):
        pass

    def clear(self):
        self.t0 = time.time()

    def active(self, now=None):
        return True

    def apply(self, cols, now=None):
        now = time.time() if now is None else now
        p = ((now - self.t0) % self.period) / self.period

        r = p * self.rmax                                  # ① 暗环的半径
        fade = 1.0 if p < 0.72 else max(0.0, (1.0 - p) / 0.28)

        rb = p * self.side_rmax                            # ② 白波的半径
        # 强度恒定：出发就在，走到爱心左边缘（side_reach）后 0.55 格内淡掉。
        # 白波止于爱心，不从爱心身上穿过去。
        if rb < self.side_reach:
            env = 1.0
        else:
            env = max(0.0, 1.0 - (rb - self.side_reach) / self.side_tail)

        out = list(cols)
        w = self.width
        sw = self.side_width
        ar, ag, ab = self.accent
        for k in range(NKEY):
            px, py = KM.POS[k]
            cr, cg, cb = out[k]

            if k in self.keep:                             # 爱心那几格：一动不动，恒纯红
                continue

            d = math.hypot(px - self.cx, py - self.cy)
            band = math.exp(-((d - r) / w) ** 2) * fade
            f = 1.0 - (1.0 - self.ring) * band             # 环内压暗，环外满亮度
            cr, cg, cb = cr * f, cg * f, cb * f

            if env > 0.01:
                db = min(math.hypot(px - self.sx, py - self.sy),
                         math.hypot(px - self.tx, py - self.ty))
                a = math.exp(-((db - rb) / sw) ** 2) * env * self.side_amt
                if a > 0.01:
                    a = 1.0 if a > 1.0 else a
                    cr = cr * (1 - a) + ar * a
                    cg = cg * (1 - a) + ag * a
                    cb = cb * (1 - a) + ab * a

            out[k] = (int(cr), int(cg), int(cb))
        return out


class Off:
    """关闭特效：只显示底色，按键无反应"""

    key = 'off'

    def on_key(self, idx, down):
        pass

    def clear(self):
        pass

    def active(self, now=None):
        return False

    def apply(self, cols, now=None):
        return cols


EFFECTS = {
    'off':          ('关闭 · 只用底色（默认）', Off),
    'wave':         ('特效 · 从 L 键往外扩散', HeartWave),
    'ripple':       ('特效 · 按键后暗环扩散', Ripple),
    'splash':       ('特效 · 按键水波（QMK 式）', Splash),
    'splash-sharp': ('特效 · 按键水波（收窄前缘）', SplashSharp),
    'pulse':        ('特效 · 整块呼吸', Pulse),
}

DEFAULT = 'off'


def make(key, **kw):
    """按名字创建特效实例，未知名字回落到默认。

    kw 只传给认这些参数的特效（比如 Ripple 的 speed/width/dark）。
    其他类不认就回落到无参构造，不会因为多传了参数就崩。
    """
    if key not in EFFECTS:
        key = DEFAULT
    cls = EFFECTS[key][1]
    if kw:
        try:
            return cls(**kw)
        except TypeError:
            pass
    return cls()


def label(key):
    return EFFECTS.get(key, (key,))[0]
