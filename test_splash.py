# -*- coding: utf-8 -*-
"""离线验证 Splash / SplashSharp 的行为（跑真实类，不连键盘）。

检查四件事：
  1. 波前处最深、尾巴线性淡出（形状对不对）
  2. 多波重叠取 max 而不是累加（不会越叠越黑）
  3. 扩到 max_r 后整体淡出，且不会留下残留暗点
  4. kbld._effect_kw 的参数能真的传进去（不静默回落到无参构造）
"""
import sys

import keymap as KM
import reactive as RX

WHITE = [(255, 255, 255)] * KM.NKEY
FAIL = []


def check(name, ok, extra=''):
    print('%-4s %s %s' % ('OK' if ok else 'FAIL', name, extra))
    if not ok:
        FAIL.append(name)


def run(eff, t0=100.0, ages=()):
    """按给定年龄（秒）依次渲染，返回每帧的输出。"""
    out = []
    for age in ages:
        out.append(eff.apply(WHITE, now=t0 + age))
    return out


def fire(eff, idx, t):
    """在时刻 t 触发一次波（绕过 cooldown/锁，直接塞进列表）。"""
    x, y = KM.POS[idx]
    with eff._lock:
        eff.ripples.append((t, x, y))


# ---- 1. 形状：波前处最深、往内淡出 ----------------------------------------
g = KM.NAME.index('G')
S = RX.Splash(speed=8.0, tail=3.2, dark=1.0)
fire(S, g, 100.0)
# t=0.2s → r=1.6 格：G 自己 passed=1.6，还在尾巴里（< tail 3.2）
cols = S.apply(WHITE, now=100.2)
check('Splash 波扫过的键变暗', cols[g] != WHITE[g],
      'G=(%d,%d,%d)' % cols[g])
check('Splash 深度随 passed 线性淡出',
      abs(S._depth(0.0) - 1.0) < 1e-9 and
      abs(S._depth(1.6) - 0.5) < 1e-9 and
      S._depth(3.2) <= 0.0,
      'd(0)=%.2f d(1.6)=%.2f d(3.2)=%.2f' % (S._depth(0), S._depth(1.6), S._depth(3.2)))

# 中心键（距离 0）在 r 变大后应该比波前处的键亮（尾巴在淡出）
S2 = RX.Splash(speed=8.0, tail=3.2, dark=1.0)
fire(S2, g, 100.0)
cols = S2.apply(WHITE, now=100.0 + 0.6)   # r = 4.8 格
center = cols[g]
# 找距离 G 约 4.8 格的键 = 波前处
front = None
for k in range(KM.NKEY):
    px, py = KM.POS[k]
    d = ((px - KM.POS[g][0]) ** 2 + (py - KM.POS[g][1]) ** 2) ** 0.5
    if abs(d - 4.8) < 0.35:
        front = cols[k]
        break
check('Splash 波前比中心更暗（尾巴在淡出）',
      front is not None and front[0] < center[0],
      '波前=%s 中心=%s' % (front, center))

# 波前还没到的键必须完全不动
untouched = all(cols[k] == WHITE[k] for k in range(KM.NKEY)
                if ((KM.POS[k][0] - KM.POS[g][0]) ** 2
                    + (KM.POS[k][1] - KM.POS[g][1]) ** 2) ** 0.5 > 5.0)
check('Splash 波前外侧保持原色', untouched)

# ---- 2. 多波取 max，不累加 -------------------------------------------------
S3 = RX.Splash(speed=8.0, tail=3.2, dark=1.0)
fire(S3, g, 100.0)
single = S3.apply(WHITE, now=100.0 + 0.15)[g]
S4 = RX.Splash(speed=8.0, tail=3.2, dark=1.0)
fire(S4, g, 100.0)
fire(S4, g, 100.0)        # 同一位置叠两个完全同相的波
double = S4.apply(WHITE, now=100.0 + 0.15)[g]
check('多波取 max 不累加（不会更黑）', double == single,
      '单波=%s 双波=%s' % (single, double))

# ---- 3. 扩到 max_r 后淡出、不留残影 ---------------------------------------
S5 = RX.Splash(speed=8.0, tail=3.2, dark=1.0, max_r=19.0)
fire(S5, g, 100.0)
tail_frames = run(S5, ages=(2.0, 2.2, 2.35, 2.39))
last = tail_frames[-1]
check('扩到 max_r 后基本淡干净',
      all(c == WHITE[k] for k, c in enumerate(last)) or
      max(abs(c[0] - 255) for c in last) <= 2,
      '末帧最暗=%d' % min(c[0] for c in last))
check('波跑完被回收', not S5.ripples, '剩余 %d' % len(S5.ripples))
check('跑完 active() 为假', not S5.active(now=100.0 + 3.0))

# ---- 4. SplashSharp：最暗点落在波前内侧 -----------------------------------
P = RX.SplashSharp(speed=8.0, tail=2.0, lead=0.5, dark=1.0)
# 深度曲线：passed=0 → 0；passed=lead → 最深；之后线性淡出
check('SplashSharp 前缘 0→最深',
      abs(P._depth(0.0)) < 1e-9 and abs(P._depth(0.5) - 1.0) < 1e-9 and
      abs(P._depth(0.25) - 0.5) < 1e-9,
      'd(0)=%.2f d(0.25)=%.2f d(0.5)=%.2f' % (P._depth(0), P._depth(0.25), P._depth(0.5)))
check('SplashSharp 尾部线性淡出',
      abs(P._depth(1.5) - 0.5) < 1e-9 and P._depth(2.5) <= 0.0,
      'd(1.5)=%.2f d(2.5)=%.2f' % (P._depth(1.5), P._depth(2.5)))

# 实测：r=2.0 时逐键核对渲染值 == 公式值（证明 apply 真的走的是 _depth）
fire(P, g, 100.0)
R = 2.0
cols = P.apply(WHITE, now=100.0 + R / 8.0)
worst = 0.0
samples = []
for k in range(KM.NKEY):
    px, py = KM.POS[k]
    dist = ((px - KM.POS[g][0]) ** 2 + (py - KM.POS[g][1]) ** 2) ** 0.5
    passed = R - dist
    want = 255 * (1.0 - max(0.0, P._depth(passed)))
    worst = max(worst, abs(cols[k][0] - want))
    if 0.0 < passed < 1.0:
        samples.append((passed, cols[k][0]))
samples.sort()
check('SplashSharp 逐键渲染值与公式一致', worst < 1.5, '最大偏差 %.2f' % worst)
check('SplashSharp 外缘有坡度（非一刀切）',
      len(samples) >= 2 and samples[0][1] > samples[-1][1] + 40,
      '外缘 passed=%.2f→%d  内侧 passed=%.2f→%d'
      % (samples[0][0], samples[0][1], samples[-1][0], samples[-1][1])
      if samples else '无采样')

# ---- 5. kbld 的参数真的传进去了 -------------------------------------------
# kbld 顶层 import hid / pystray（真机上才有），这里用 stub 顶掉，只为拿 _effect_kw
import types  # noqa: E402
for _m in ('hid', 'pystray'):
    if _m not in sys.modules:
        stub = types.ModuleType(_m)
        stub.__getattr__ = lambda name: (_ for _ in ()).throw(  # noqa: E731
            AttributeError(name))
        sys.modules[_m] = stub
import kbld  # noqa: E402


class _FakePlayer:
    """只借用 Player._effect_kw 这个方法，不构造真的 Player（那要连键盘）。"""
    _effect_kw = kbld.Player._effect_kw


fake = _FakePlayer()
fake.tuning = dict(kbld.DEFAULT_TUNING)

EXPECT = {'ripple': ('width', 0.95),
          'splash': ('tail', 3.4 * 0.95),
          'splash-sharp': ('tail', 2.1 * 0.95)}

for key, (attr, want) in EXPECT.items():
    fake.effect_key = key
    args = fake._effect_kw()
    e = RX.make(key, **args)
    got = getattr(e, attr, None)
    check('kbld._effect_kw → %s 参数生效' % key,
          got is not None and abs(got - want) < 1e-6,
          '%s=%.3f（期望 %.3f）' % (attr, got if got is not None else -1, want))

fake.effect_key = 'splash-sharp'
args = fake._effect_kw()
check('splash-sharp 带 lead', 'lead' in args and abs(args['lead'] - 0.5 * 0.95) < 1e-6,
      'lead=%.3f' % args.get('lead', -1))
check('splash-sharp 尾巴比 splash 短（更利落）',
      args['tail'] < fake._effect_kw.__self__.tuning['ripple_width'] * 3.4,
      'sharp=%.2f' % args['tail'])

# make() 传错参数不该崩，应回落到无参构造
e = RX.make('pulse', speed=8.0, dark=1.0, width=0.95)
check('make() 传多余参数不崩（回落无参）', isinstance(e, RX.Pulse))

# ---- 6. EFFECTS 注册完整 --------------------------------------------------
need = {'off', 'wave', 'ripple', 'splash', 'splash-sharp', 'pulse'}
check('EFFECTS 含 6 个特效', need <= set(RX.EFFECTS), str(sorted(RX.EFFECTS)))

print()
if FAIL:
    print('失败 %d 项：%s' % (len(FAIL), FAIL))
    sys.exit(1)
print('ALL_OK')
