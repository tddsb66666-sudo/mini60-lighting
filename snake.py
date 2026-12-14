# -*- coding: utf-8 -*-
"""贪吃蛇：蛇在 61 颗灯珠上自己爬、自己找吃的，吃到变长，撞死或铺满就炸一下重来。

为什么不按"格子"走：这把键盘的灯珠不在规则网格上（每行 14/14/13/12/8 颗，
键宽也不一样），硬套格子会跑到没有灯的位置。所以这里按真实坐标建一张"地图"：

  同一行的左右相邻键   → 连一条边
  上下相邻两行、且两个键帽在横向有重叠 → 连一条边

蛇只能沿这张图走，所以每一格都落在真键帽上；空格那种 6.25u 的大键
因为横向跨度长，会跟上一排 7 个键都连通，不会变成一个死胡同。

两种局：
  · 普通局（绝大多数）：最短路径找吃的，并且先算"吃完还活不活得下去"，
    活不下去就改为跟自己的尾巴走。这样不会一头扎进死角。
  · 冲关局（偶尔）：走一条把 61 颗键全串起来的固定路线（一行扫完拐下
    一行、S 形扫到底），一路吃过去，能真的铺满整把键盘。所以偶尔会看到"通关"。

食物一旦放下就**不会移动**：如果被自己的身体围住暂时走不到，蛇会绕着
自己的身体找缺口进去（身体一直在动，围着它的那一段总会让开），
而不是把食物挪到别处。新食物也只会放在离蛇头 4 步以外的地方，
不会凭空出现在蛇头边上。

蛇绝不会走到自己身上：每一步只在"空格 + 即将让开的尾巴"里挑，
路被完全堵死时才判定撞死（这是被围死，不是咬到自己）。

死亡特效（约 1.4 秒）：整块键盘闪两下白 → 出现一个纯红大叉（从中间长出来）
→ 淡出 → 随机换个地方重生。铺满通关时，叉换成深绿对勾。
"""
import colorsys
import math
import random
import time

import keymap as KM

N = KM.NKEY
POS = KM.POS

BG = (0, 0, 0)
HEAD = (255, 255, 255)          # 蛇头：纯白，跟黑底反差最大
# 蛇身不做单一颜色了：脖子最亮（偏青绿），一路往尾巴变暗、偏蓝绿，
# 再叠一层"一节亮一节暗"的明暗带。这样蛇长到几十节时，
# 看亮度的走向就知道哪边是头、哪边是尾，也能数得清节。
BODY_A = (0, 255, 130)          # 脖子：最亮的春绿
BODY_B = (0, 60, 150)           # 尾巴：暗蓝绿（亮度只剩约 1/4，但还看得见）
BODY_BAND = 0.07                # 相邻两节的明暗差（做出分节感）

FOOD = (255, 60, 0)             # 食物：橙红

# ---------------------------------------------------------------- 静态配色版（scheme='solid'）
# 用户最后定的方案：**亮着的格子颜色一直不变，蛇走过之后就灭**。
#
# 关键点：蛇身颜色和时间无关 —— 同一颗键这一帧是什么色，下一帧还是什么色，
# 只有"亮 / 不亮"在变。所以画面上唯一的动态就是：蛇头那边一颗颗亮起来，
# 尾巴那边一颗颗灭下去。眼睛不用追着变色看，整条蛇的位移一眼就看得出来。
# （前面试过的两种都错在这里：彩虹身颜色跟着节数走、流动亮带颜色跟着时间走，
#  都会让"同一个格子"的颜色一直在变，反而盖住了动作。）
BODY_SOLID = (0, 230, 80)       # 蛇身：亮绿（黑底上最跳，和纯白蛇头也分得开）
FADE_OUT = 0.18                 # 尾巴离开后这一格从亮到灭用多久（约 3 帧，看得出"走过去"）
#   设 0 就是硬灭；0.18 秒是"留一点余像"的短拖尾，太长会让尾巴看着发粘。
# 'map' 变体：每颗键有**自己固定的一格颜色**（按横向位置取青蓝→紫），
# 亮起时永远是这个色，跟蛇走到哪、走多长都没关系。
MAP_HUE = (0.50, 0.78)          # 青蓝 → 紫（只用两个色相，不会花成彩虹）

# 食物乱闪用的七色（只给食物用，蛇身不用这套）
FLASH_COLORS = (
    (255, 0, 0),        # 红
    (255, 120, 0),      # 橙
    (255, 235, 0),      # 黄
    (0, 255, 60),       # 绿
    (0, 235, 255),      # 青
    (40, 110, 255),     # 蓝
    (170, 0, 255),      # 紫
)
# 闪烁顺序故意打乱：相邻两下跳得远，才像"乱闪"而不是慢慢变色
FLASH_ORDER = (0, 3, 5, 1, 6, 2, 4)     # 红→绿→蓝→橙→紫→黄→青
# 食物闪的节奏：**每一帧换一个颜色**，这就是最高频率。
# 不再用"多少秒一跳"来算 —— 那是按时间切的，帧率一变就露馅：2.4G 实测只有
# 8~10 帧/秒时，0.065 秒的节拍会让它每帧跳一格，看着并不快；改成数帧以后，
# 帧率提到多少，闪的频率就跟着到多少（现在 2.4G 跑 25 帧/秒）。
FOOD_FLASH_NOTE = '每帧换一色（= 帧率上限）'


def _build_map(h0, h1, sat=0.95, val=1.0):
    """每颗键固定一格颜色：按横向位置在 h0→h1 之间取色相。

    跟蛇走到哪、身体多长都无关 —— 同一个键永远同一个色，
    所以整条蛇亮起来时颜色是"钉在键盘上"的，蛇滑过去才看得清。
    """
    out = []
    for x, _y in POS:
        u = min(1.0, max(0.0, x / 15.0))
        r, g, b = colorsys.hsv_to_rgb(h0 + (h1 - h0) * u, sat, val)
        out.append((int(r * 255), int(g * 255), int(b * 255)))
    return out


BODY_MAP = _build_map(*MAP_HUE)


def _mix_body(u, band):
    """蛇身某一节的颜色：从 BODY_A 插到 BODY_B，再乘一节亮一节暗的明暗带。

    三个通道都插值（以前只算 G/B、R 恒为 0，所以换偏红偏黄的配色出不来）。
    """
    return tuple(max(0, min(255, int((BODY_A[c] + (BODY_B[c] - BODY_A[c]) * u) * band)))
                 for c in range(3))
MARK_X = (255, 0, 0)            # 失败：纯红的大叉
MARK_V = (0, 255, 0)            # 通关：纯绿（黑底上最亮最正，不偏青也不偏黄）

START_LEN = 2                   # 开局（和每次重生）蛇只有 2 节，吃到食物才变长
STEP = 0.30                     # 每走一格用多少秒

DEATH_FLASH = 0.44              # 闪两下白用掉的时间
MARK_GROW = 0.26                # 叉 / 勾从起点长出来的时间
MARK_HOLD = 0.42                # 长全后停一下
MARK_FADE = 0.26                # 淡出
DEATH_TOTAL = DEATH_FLASH + MARK_GROW + MARK_HOLD + MARK_FADE

# 一条把 61 颗键全部串起来、不重复的路线（起点 Esc，终点 FN）。
# 走法跟真蛇一样：从左往右扫一行，到右端拐下去，再从右往左扫下一行，
# 一路 S 形扫到底。所以身体永远是"一条连续的路"。
#
# 以前那条路线是深度优先搜出来的，会"下一行、马上又翻回上一行"，
# 在灯上看就是蛇从自己身上压过去 —— 用户说的"穿过自己身体"就是它。
HP = (list(range(0, 14))          # 第 1 行 Esc → BkSp
      + list(range(27, 13, -1))   # 第 2 行 \ → Tab（从右往左）
      + list(range(28, 41))       # 第 3 行 Caps → Enter
      + list(range(52, 40, -1))   # 第 4 行 RShft → LShft（从右往左）
      + list(range(53, 61)))      # 第 5 行 LCtrl → FN
assert len(HP) == N and len(set(HP)) == N


def _spans():
    """每个键的键帽横向区间 (x0, x1)，用真实键宽算"""
    out = []
    for r, n in enumerate(KM.ROWS):
        x = 0.0
        for c in range(n):
            w = KM.ROW_WIDTHS[r][c] if c < len(KM.ROW_WIDTHS[r]) else 1.0
            out.append((r, x, x + w))
            x += w
    return out


SPANS = _spans()


def _build_adj():
    adj = [set() for _ in range(N)]
    for i in range(N):
        ri, a0, a1 = SPANS[i]
        for j in range(i + 1, N):
            rj, b0, b1 = SPANS[j]
            if ri == rj and abs(j - i) == 1:
                adj[i].add(j)
                adj[j].add(i)
            elif abs(ri - rj) == 1:
                # 两个条件都要满足，否则会出现"斜着跨一大截"的连边，
                # 在灯上看就是蛇断了一节（比如 X 直接连到空格中心，差 3u）
                overlap = min(a1, b1) - max(a0, b0)
                dx = abs(POS[i][0] - POS[j][0])
                if overlap >= 0.15 and dx <= 1.30:
                    adj[i].add(j)
                    adj[j].add(i)
    return [sorted(s) for s in adj]


ADJ = _build_adj()

# 通关路线上每两格必须是相邻的（不然蛇会"跳"过去，中间漏一格）
assert all(b in ADJ[a] for a, b in zip(HP, HP[1:])), '路线上有两格不相邻'


def _line_x(a, b, y):
    """线段在 y 这一行的 x 坐标"""
    (x0, y0), (x1, y1) = a, b
    if abs(y1 - y0) < 1e-9:
        return x0
    return x0 + (y - y0) * (x1 - x0) / (y1 - y0)


# 叉 / 勾的两条线段（键位坐标：x 0~15，y 0~4，y 轴向下）
_LINES = {
    # 叉：两条对角线各占 2 格宽（每行左右各取 2 颗相邻键），
    # 落在 x 2.6~12.4 之间，避开最边角的 LCtrl / FN，笔画连成粗带。
    False: [((2.6, 0.0), (12.4, 4.0)), ((12.4, 0.0), (2.6, 4.0))],
    # 勾：短边陡（T→H→N 几乎垂直往下），长边缓（N→K→P→= 斜到右上），
    # 压在 y 0~3 这 4 行里，绕开底行那颗 6.25 格宽的空格。
    True: [((6.0, 0.2), (7.5, 3.0)), ((7.5, 3.0), (14.2, -0.6))],
}
# 每条线每行取几颗键、允许的最大横向偏差
# 叉：每行左右各 2 颗（粗笔画）；勾：每行 1 颗（细笔画）。
_MARK_SPEC = {False: (2, 1.0), True: (1, 2.4)}
# 个别行单独覆盖：叉的底行（y=4）两边各只留 1 颗。
# 底行是那一排 1.25 格的修饰键，取 2 颗会在左右两端各拖出一小截，
# 看着像叉子多了两条腿。
_ROW_TAKE = {False: {4: 1}, True: {}}
# 这几行每条线再去掉**最外侧**的那一颗。
# 只去掉最上面一排（y=0）左右两端顶到边的 2 和 = —— 原来这两颗
# 在 x=2.5 / 12.5，比底部还宽，两臂显得又长又散；去掉后叉顶收进来一档。
# 第二排（R T I O）保留，否则顶部会窄得和底部不成比例。
_ROW_DROP = {False: {0}, True: set()}
# 图案从哪一点长出来：叉从正中间，勾从下面那个折点
_ANCHOR = {False: (7.5, 2.0), True: (7.5, 3.0)}


def _build_mark(won):
    """算出这个图案要点亮哪几颗键，返回 [(离起点的距离, 键序号), ...]

    以前是"点亮离笔画够近的所有键"：一条斜线会同时扫到小半行的键，
    糊成一块厚色块，认不出形状。
    现在先在坐标里画理想线段，然后**每条线在每一行只取最近的
    per_line 颗键**：叉取 2 颗（2 格宽的粗笔画），勾取 1 颗（细笔画）。
    """
    per_line, maxoff = _MARK_SPEC[won]
    got = set()
    for a, b in _LINES[won]:
        ylo, yhi = min(a[1], b[1]), max(a[1], b[1])
        for y in range(5):
            if not (ylo - 0.01 <= y <= yhi + 0.01):
                continue
            row = [k for k in range(N) if int(round(POS[k][1])) == y]
            if not row:
                continue
            x = _line_x(a, b, y)
            row.sort(key=lambda i: abs(POS[i][0] - x))
            take = _ROW_TAKE[won].get(y, per_line)
            picked = row[:take]
            if y in _ROW_DROP[won] and len(picked) > 1:
                # 线在左半就丢最左那颗，在右半就丢最右那颗
                if x < 7.5:
                    picked.remove(min(picked, key=lambda i: POS[i][0]))
                else:
                    picked.remove(max(picked, key=lambda i: POS[i][0]))
            for k in picked:
                if abs(POS[k][0] - x) <= maxoff:
                    got.add(k)
    ax, ay = _ANCHOR[won]
    return sorted((math.hypot(POS[k][0] - ax, POS[k][1] - ay), k) for k in got)


MARKS = {False: _build_mark(False), True: _build_mark(True)}


class Snake:
    """自动玩的贪吃蛇，render(now) 按时间推进"""

    def __init__(self, interval=STEP, body_len=START_LEN, seed=None,
                 quest=0.10, mistake=0.10, one_way=False, win_hold=None,
                 scheme='classic', body=None, fade=FADE_OUT):
        self.interval = interval
        self.body_len = body_len
        self.scheme = scheme          # 'classic' = 原来那套青绿渐变；'solid' = 单色身；'map' = 每格固定色（都是走过即灭）
        self.body_color = tuple(body) if body else BODY_SOLID   # 只在 'solid' 用
        self.fade = fade              # 只在 'solid' 用：尾巴离开后多久灭干净（0 = 硬灭）
        self._prev_body = []          # 上一帧身体占的格子，用来发现"刚空出来的格子"
        self._trail = {}              # 格子 -> 空出来的时刻
        self._frame_i = 0             # 出过多少帧（食物按它换色，一帧一个）
        self.quest = quest            # 每局开成"冲关局"的概率（以前 0.22 太常见，
                                      # 冲关局的食物只能贴在前方一格上，看着很假）
        self.mistake = mistake        # 普通局每步"不看安全"的概率
        self.one_way = one_way        # True = 冲关局永远走同一个方向（Esc 起、逐行往右扫）
        self.win_hold = win_hold      # 通关绿勾多停一会儿（默认和红叉一样 0.42 秒）
        self.rnd = random.Random(seed)
        self.t0 = None
        self.k = 0
        self.body = []
        self.food = 0
        self.mode = 'free'
        self.hp_i = 0
        self.qpath = list(HP)
        self.dead_at = None
        self.dead_pos = (7.5, 2.0)
        self.won = False
        self.deaths = 0
        self.wins = 0
        self._hunger = 0              # 连续多少步没吃到东西
        self._stuck = 0               # 食物连续多少步"走不到"
        self._caged = 0               # 被自己关进小口袋的步数
        self._reset()

    # ---------------- 状态 ----------------
    def _reset(self):
        self.dead_at = None
        self.won = False
        self._hunger = 0
        self._stuck = 0
        self._caged = 0
        self._prev_body = []          # 重生时清掉上一局的残影，别在别的格子上留一条假尾巴
        self._trail = {}
        if self.rnd.random() < self.quest:
            self.mode = 'quest'
            # 冲关局：这条路只能单向走一遍，走到头正好铺满。
            # 以前是 % N 绕回起点，绕的那一下头会从 FN 瞬移到 Esc ——
            # 身体在灯上就断成两截，看着像"从自己身上穿过去"。现在不绕。
            self.qpath = list(HP) if self.one_way else (
                HP[::-1] if self.rnd.random() < 0.5 else list(HP))
            self.hp_i = self.body_len - 1          # 身体已经"走进"这条路了
            self.body = [self.qpath[self.hp_i - j] for j in range(self.body_len)]
            self.food = self._food_ahead()
        else:
            self.mode = 'free'
            # 随机走一条"不重复"的路当身体。偶尔会走进死胡同（凑不够节数），
            # 以前就直接 break，导致开局比设定长度短 —— 看起来就像"蛇只有两节"。
            # 现在凑不够就整条重来，最多试 60 次（实际一两次就成）。
            body = []
            for _try in range(60):
                body = [self.rnd.randrange(N)]
                prev = None
                while len(body) < self.body_len:
                    cur = body[-1]
                    nxt = [n for n in ADJ[cur] if n != prev and n not in body]
                    if not nxt:
                        break
                    prev = cur
                    body.append(self.rnd.choice(nxt))
                if len(body) >= self.body_len:
                    break
            self.body = body
            self.food = self._new_food()

    def _dist_map(self, target):
        """从 target 出发、**无视蛇身**的步数表（绕路用）

        只在 61 个格子上跑 BFS，一帧都算不上开销。
        """
        if target is None:
            return {}
        d = {target: 0}
        q = [target]
        while q:
            c = q.pop(0)
            for n in ADJ[c]:
                if n not in d:
                    d[n] = d[c] + 1
                    q.append(n)
        return d

    def _new_food(self, min_dist=4):
        """食物只放在蛇头真的能走到的空格里，而且不要贴着蛇头。

        以前是在全键盘随便挑（食物会凭空出现在自己围死的一圈里，永远吃不到），
        后来改成"可达空格里等概率挑" —— 但这样有一半机会落在蛇头旁边几格，
        看着就很假。现在先要求离蛇头的步数 ≥ min_dist，把"紧贴着蛇头"
        那一圈排除掉；够远的格子不够用时才放宽。
        """
        head = self.body[0]
        body_set = set(self.body)
        seen = {head}
        q = [head]
        while q:
            c = q.pop()
            for n in ADJ[c]:
                if n not in seen and n not in body_set:
                    seen.add(n)
                    q.append(n)
        free = [k for k in seen if k not in body_set]
        if not free:
            # 蛇头被自己封在一个小口袋里，摸不到外面 —— 食物还是得有一颗，
            # 先随便放在空格上，等袋子开了再吃（以前这里返回 None，
            # 键盘上就一颗食物都没有，看着像坏了）。
            free = [k for k in range(N) if k not in body_set]
            if not free:
                return None                      # 真铺满了，没地方放
            return self.rnd.choice(free)
        dist = self._dist_map(head)
        far = [k for k in free if dist.get(k, 0) >= min_dist]
        return self.rnd.choice(far or free)

    def _approach(self, pool, away=False):
        """食物被自己的身体围住、暂时走不过去时怎么走。

        真实贪吃蛇里食物是不会动的 —— 蛇只能绕开自己的身体去找它。
        （以前这里直接把食物换个位置，玩家就会看见"食物自己挪了地方"。）

        走法：**先保命，再靠拢**。先只看"走完身后空间最大"的那一档邻居
        （不然一头扎进死角就闷死了），同档里再挑离食物最近的。
        away=True 时反过来挑最远的 —— 一直贴着身体蹭会把那道墙越蹭越结实，
        先走开把身体拖走，那边才通得了。
        """
        if not pool:
            return None
        # 先保命：摸得到尾巴 = 没被围死，只在这样的邻居里挑
        safe = [n for n in pool if self._reach_tail(n)]
        pool = safe or pool
        space = {n: self._space_after(n) for n in pool}
        widest = max(space.values())
        top = [n for n in pool if space[n] >= widest - 1]
        dist = self._dist_map(self.food)

        def d(n):
            return dist.get(n, 999)
        best = max(d(n) for n in top) if away else min(d(n) for n in top)
        return self.rnd.choice([n for n in top if d(n) == best])

    def _food_ahead(self):
        """冲关局：食物就放路线上的下一格。

        一格一格吃过去，走到最后一格时身体正好铺满 61 颗 —— 通关是必然的。
        （以前随机放前 1~2 格，偶尔会跳过一格没吃到，蛇就会在原地兜圈。）
        """
        if self.hp_i + 1 >= N:
            return None
        return self.qpath[self.hp_i + 1]

    def _bfs(self, src, dst, blocked):
        """最短路径，返回 [src, ..., dst]；走不通返回 None"""
        if dst is None:
            return None
        if src == dst:
            return [src]
        prev = {src: None}
        queue = [src]
        while queue:
            cur = queue.pop(0)
            for nxt in ADJ[cur]:
                if nxt in prev or (nxt in blocked and nxt != dst):
                    continue
                prev[nxt] = cur
                if nxt == dst:
                    path = [dst]
                    while prev[path[-1]] is not None:
                        path.append(prev[path[-1]])
                    return path[::-1]
                queue.append(nxt)
        return None

    def _space_after(self, nxt):
        """假设走到 nxt 这一步，之后蛇头还能摸到多少空格（越大越安全）"""
        nb = [nxt] + self.body
        if nxt != self.food:
            nb.pop()                 # 没吃到就缩尾巴
        body_set = set(nb[1:])
        seen = {nxt}
        q = [nxt]
        while q:
            c = q.pop()
            for n in ADJ[c]:
                if n not in seen and n not in body_set:
                    seen.add(n)
                    q.append(n)
        return len(seen)

    def _reach_tail(self, nxt):
        """走到 nxt 之后，蛇头还能不能摸到自己的尾巴（能就说明没被围死）"""
        nb = [nxt] + self.body
        if nxt != self.food:
            nb.pop()
        if len(nb) < 2:
            return True
        blk = set(nb[1:-1])
        return self._bfs(nxt, nb[-1], blk) is not None

    def _free_next(self, blocked):
        """普通局走一步：先想着吃，吃不安全就跟尾巴，实在走不到就绕路"""
        head = self.body[0]
        if len(self.body) == 2:
            # 只有两节时"尾巴"就是脖子，走上去等于原地掉头 180°，
            # 看着像蛇咬自己。真蛇不会倒着走，这里也禁掉。
            blocked = set(blocked) | {self.body[1]}

        path = self._bfs(head, self.food, blocked)

        if path and len(path) > 1:
            cand = path[1]
            # 饿急了：太久没吃到东西就冒险去吃。
            # 不然会卡在"贴着尾巴转圈"的局面里，长度再也不涨，看着像死机。
            if self._hunger > 45:
                return cand
            # 偶尔"犯傻"：不算安全，直接抄最短路径。
            # 全都不犯傻的话，蛇能一直贴着尾巴转圈、永远不死，
            # 那就再也看不到失败特效了 —— 留一点失误才像在玩。
            if self.rnd.random() < self.mistake:
                return cand
            need = len(self.body) + (1 if cand == self.food else 0)
            # 吃完之后还能活动开，或者还能摸到尾巴，才去吃；否则会把自己堵死
            if self._space_after(cand) >= need or self._reach_tail(cand):
                return cand

        # 走不到食物（被自己的身体围住了）：**绝不挪食物**，改成绕着身体走过去。
        if path:
            self._stuck = 0

        legal = [n for n in ADJ[head] if n not in blocked]
        if len(self.body) > 1:                 # 不许原地掉头（视觉上等于咬自己）
            legal = [n for n in legal if n != self.body[1]]
        if not legal:
            return None

        if not path:
            self._stuck += 1
            # 绕十几步还进不去，就反过来先走远：贴着身体蹭只会把那道墙
            # 越蹭越结实，走开把身体拖走，那边才通得了
            nxt = self._approach(legal, away=self._stuck > 14)
            if nxt is not None:
                return nxt

        # 跟尾巴：尾巴这一格下一步就让开了，是最稳的退路
        tail = self.body[-1]
        if len(self.body) > 2:
            blk = set(self.body[1:-1]) | {head}
            p2 = self._bfs(head, tail, blk)
            if p2 and len(p2) > 1 and p2[1] in legal:
                return p2[1]
        # 都不行：挑一个身后空间最大的邻居（同样大的随机挑，避免固定绕圈）
        cands, best_s = [], -1
        for n in legal:
            s = self._space_after(n)
            if s > best_s:
                cands, best_s = [n], s
            elif s == best_s:
                cands.append(n)
        return self.rnd.choice(cands) if cands else None

    def step(self):
        """走一步。返回 True 表示死了或通关（dead_at 由 render 补上）"""
        head = self.body[0]
        blocked = set(self.body[:-1])        # 尾巴这一格马上会让开，可以走

        if self.mode == 'free':
            # 被自己的身体彻底关进一个三四格的小口袋：真贪吃蛇到这一步就结束了。
            # 不这样判定的话，蛇会在那个小口袋里永远绕圈 —— 不长大、不死、
            # 食物也永远吃不到，看上去就像卡死了。
            space = self._space_after(head)
            if space <= 5 and len(self.body) + space < N - 2:
                self._caged += 1
                if self._caged > 8:
                    self.dead_pos = POS[head]
                    self.won = False
                    return True
            else:
                self._caged = 0

        if self.mode == 'quest':
            if self.hp_i + 1 >= N:           # 路线走到头了（正常到不了这里）
                self.mode = 'free'
                nxt = self._free_next(blocked)
            else:
                self.hp_i += 1
                nxt = self.qpath[self.hp_i]
        else:
            nxt = self._free_next(blocked)

        if nxt is None:                      # 一头撞死自己
            self.dead_pos = POS[head]
            self.won = False
            return True

        self.body.insert(0, nxt)
        if nxt == self.food:
            self._hunger = 0
            if len(self.body) >= N:          # 铺满整把键盘：通关
                self.dead_pos = POS[nxt]
                self.won = True
                return True
            self.food = self._food_ahead() if self.mode == 'quest' else self._new_food()
        else:
            self.body.pop()
            self._hunger += 1
        return False

    # ---------------- 死亡 / 通关特效 ----------------
    def _hold(self):
        """通关时绿勾多停一会儿（方便盯着看），死亡还是原来的短停"""
        if self.won and self.win_hold:
            return self.win_hold
        return MARK_HOLD

    def _total(self):
        return DEATH_FLASH + MARK_GROW + self._hold() + MARK_FADE

    def _mark_frame(self, el):
        """白闪之后的叉（失败）/ 勾（通关）"""
        cols = [BG] * N
        t = el - DEATH_FLASH
        grow = min(1.0, t / MARK_GROW)
        hold = self._hold()
        if t > MARK_GROW + hold:
            fade = max(0.0, 1.0 - (t - MARK_GROW - hold) / MARK_FADE)
        else:
            fade = 1.0
        if fade <= 0.0:
            return cols

        color = MARK_V if self.won else MARK_X
        marks = MARKS[self.won]
        if not marks:
            return cols
        # 从起点往外长：近的键先亮，远的后亮
        reach = grow * (marks[-1][0] + 0.01)
        for d, k in marks:
            if d > reach:
                continue
            cols[k] = (int(color[0] * fade), int(color[1] * fade), int(color[2] * fade))
        return cols

    def _death_frame(self, el, now):
        if el < DEATH_FLASH:
            # 白闪两下
            phase = (el / DEATH_FLASH) * 2.0
            on = (phase % 1.0) < 0.55
            return [(255, 255, 255) if on else BG] * N
        return self._mark_frame(el)

    # ---------------- 出帧 ----------------
    def _food_color(self, now):
        """食物颜色。经典版是恒定橙红；配色版**每帧换一个颜色**。

        按帧数走，不按秒走：出多少帧就闪多少次，等于帧率上限（2.4G 现在 25 帧/秒）。
        """
        if self.scheme == 'classic':
            return FOOD
        self._frame_i += 1
        return FLASH_COLORS[FLASH_ORDER[self._frame_i % len(FLASH_ORDER)]]

    def _key_color(self, k):
        """这一格亮起来时该是什么颜色（跟时间无关，永远同一个值）。

        'solid'：整条蛇一个颜色；'map'：每颗键自己的固定色。
        这就是用户要的"同一个格子的颜色保持不变"。
        """
        if self.scheme == 'map':
            return BODY_MAP[k]
        return self.body_color

    def _update_trail(self, now):
        """记下这一帧"刚刚空出来"的格子，顺便把已经灭干净的清掉。

        蛇身是静态配色，画面上的动作全靠"哪一格刚亮、哪一格刚灭"，
        所以这里只维护这个集合，不碰颜色。
        """
        body_set = set(self.body)
        for k in self._prev_body:
            if k not in body_set:
                self._trail[k] = now
        self._prev_body = list(self.body)
        if self._trail:
            dead = [k for k, t in self._trail.items()
                    if k in body_set or now - t >= self.fade]
            for k in dead:
                del self._trail[k]

    def render(self, now=None):
        now = time.time() if now is None else now
        if self.t0 is None:
            self.t0 = now

        # 死亡动画播完就重生
        if self.dead_at is not None:
            el = now - self.dead_at
            if el < self._total():
                return self._death_frame(el, now)
            if self.won:
                self.wins += 1
            self.deaths += 1
            self._reset()
            self.t0, self.k = now, 0

        target = int((now - self.t0) / self.interval)
        guard = 0
        while self.k < target and guard < 400:
            died = self.step()
            self.k += 1
            guard += 1
            if died:
                self.dead_at = self.t0 + self.k * self.interval
                return self._death_frame(max(0.0, now - self.dead_at), now)
        if self.k < target:
            self.k = target                   # 挂了很久就别追帧了，直接对齐

        if self.scheme in ('solid', 'map'):
            self._update_trail(now)

        cols = [BG] * N

        # 残影（只在 'solid'）：蛇刚走过、现在已经空出来的格子，按剩余时间从亮到灭。
        # 这是"走过之后才熄灭"的那一下，尾巴才有"扫过去"的感觉，不是硬切黑。
        if self.scheme in ('solid', 'map') and self._trail:
            for k, t0 in self._trail.items():
                u = 1.0 - (now - t0) / self.fade if self.fade > 0 else 0.0
                if u > 0:
                    c = self._key_color(k)
                    cols[k] = (int(c[0] * u), int(c[1] * u), int(c[2] * u))

        # 食物：经典版是橙红恒定色（不呼吸，免得食物本身一闪一闪）；
        # 配色版反过来，就是让食物按固定节奏快速乱闪各种颜色，一眼能盯住它。
        if self.food is not None:
            cols[self.food] = self._food_color(now)

        # 蛇身：经典版脖子最亮、一路往尾巴变暗（颜色跟着"第几节"走）；
        # 配色版反过来 —— 每颗键亮着的时候颜色固定不变，只有亮/灭在变，
        # 所以动作（头那边亮起来、尾巴那边灭下去）才看得清楚。
        n = len(self.body)
        span = float(max(1, n - 2))            # 脖子(i=1) 到 尾巴(i=n-1)
        for i, k in enumerate(self.body):
            if i == 0:
                cols[k] = HEAD
                continue
            if self.scheme in ('solid', 'map'):
                cols[k] = self._key_color(k)
                continue
            t = (i - 1) / span                 # 0 = 脖子，1 = 尾巴
            u = t ** 0.9                       # 前段降得慢一点，脖子那片更亮
            band = 1.0 + (BODY_BAND if i % 2 else -BODY_BAND)
            cols[k] = _mix_body(u, band)
        return cols


if __name__ == '__main__':
    print('键数 %d，连边 %d 条' % (N, sum(len(a) for a in ADJ) // 2))
    print('通关路线每两格都相邻:', all(b in ADJ[a] for a, b in zip(HP, HP[1:])),
          ' 长度', len(HP))
    for won, tag in ((False, '红叉'), (True, '绿勾')):
        print('%-3s 用 %2d 颗键: %s'
              % (tag, len(MARKS[won]), ' '.join(KM.NAME[k] for _, k in MARKS[won])))
    s = Snake(seed=7)
    t = 0.0
    lengthmax = 0
    for _ in range(9000):              # 模拟 2700 秒
        t += 0.3
        s.render(t)
        lengthmax = max(lengthmax, len(s.body))
    print('模拟 2700 秒：结束 %d 次，通关 %d 次，最长身体 %d 节'
          % (s.deaths, s.wins, lengthmax))
