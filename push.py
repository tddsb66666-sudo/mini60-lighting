import hid, json, re, time, sys, os

HERE = os.path.dirname(os.path.abspath(__file__))
VID, PID = 0x0C45, 0x80A2
# 有线：0C45:80A2 + 0xFF68
# 2.4G：接收器 0C45:FEFE「MINI 60 HE PRO Dongle」，灯效接口是 0xFF59（实测 20 帧 0 失败）
#       同一接收器上的 0xFF60 是别的用途，写进去 100% 失败，别用
# 260D:1108「2.4G Receiver」那三个页（FF02/03/04）实测也全是失败，留着只是兜底
LIGHT_PAGES = (0xFF68, 0xFF59, 0xFF60, 0xFF02, 0xFF03, 0xFF04)
PAGE_RANK = {0xFF68: 0, 0xFF59: 1}      # 0 = 有线，1 = 2.4G，其余排后面
RPT = 64
NKEY = 61
SKIP = set()                     # 以前固定跳过 13/27/41/55，现在照写（不影响其他键）
LAST_LEN = 0x18                  # 第 5 包发 24 字节：覆盖到 244~247，FN 才能亮
TEMPLATE = bytearray(open(os.path.join(HERE, 'frame_template.bin'), 'rb').read())

# 【2026-11-19 22:55 第 16 版：布局回到官方 5 包，真正的改动在写入方式】
#
# 前面 15 版全在改布局，全失败。回头查最基础的一处才发现：
# 设备是用**非阻塞模式**打开的，而发送时只检查"返回值不是 -1"就算成功。
#
#   dev.set_nonblocking(1)          ← 非阻塞
#   if n is None or n >= 0: ok      ← 写了一半也算成功
#
# 非阻塞的 HID 写允许**只写进去一部分**。一个包 65 字节（1 字节 report id + 64），
# 一旦某次只写进 40 字节，这个包尾部的 6 组数据就没了 —— 那 6 颗灯这一帧不更新，
# 保持上一帧的颜色。持续下去就是"某一批灯一直在闪，换布局就换一批"。
#
# 官方客户端是阻塞写，一次写完整包，所以它从来不出这个问题。
#
# 现在改成：阻塞写 + 返回值必须等于报文长度，否则重试。
# 布局同时回到官方抓包的 5 包（地址 0/56/112/168/224，长度 56/56/56/56/24）。
# ids 已挪到 build_frame 上方（第 17 版：61 颗 + 新格式），这里不再重复定义


def light_devices():
    """本机所有可能是灯效接口的 HID 设备，按优先级排好。

    有线模式下灯效接口是 VID/PID = 0C45:80A2、usage_page = 0xFF68。
    2.4G 接收器（260D:1108）没有 0xFF68，只有 0xFF02 / 0xFF03 / 0xFF04，
    所以这里放开找，排序规则：
      1) VID/PID 对得上、page = 0xFF68（有线，最稳）
      2) 其他带 0xFF68 的设备（换了 VID/PID 的接收器）
      3) 接收器的厂商页 0xFF02 / 0xFF03 / 0xFF04（2.4G 兜底，能不能控灯要实测）
    """
    got = []
    unknown = []
    for d in hid.enumerate():
        pg = d.get('usage_page') or 0
        exact = (d['vendor_id'], d['product_id']) == (VID, PID)
        name = '%s %s' % (d.get('product_string') or '', d.get('manufacturer_string') or '')
        if pg in LIGHT_PAGES:
            rank = PAGE_RANK.get(pg, 2)
            if rank == 2 and not re.search(r'MINI ?60|狼蛛|AULA|SONiX', name, re.I):
                rank = 3
            got.append(((rank, 0 if exact else 1), d))
        elif pg == 0 and (exact or re.search(r'MINI ?60|狼蛛|AULA|SONiX', name, re.I)):
            # Linux 的 hidraw 后端读不到 usage_page（HIDIOCGRAWINFO 只给 VID/PID），
            # 这时候 page 恒为 0。不能因此把设备全过滤掉 —— 先按 VID/PID 认下来，
            # 交给 open_dev 逐个试写，谁能写进去谁就是灯效接口。
            unknown.append(d)
    got.sort(key=lambda x: x[0])
    return [d for _r, d in got] + unknown


def open_dev(pages=None):
    """打开所有候选接口。page 未知（Linux）的也一起打开，让调用方试写挑。"""
    want = set(pages or LIGHT_PAGES)
    out = []
    seen = set()
    for d in light_devices():
        pg = d.get('usage_page') or 0
        if pg and pg not in want:
            continue
        path = d['path']
        if path in seen:
            continue
        seen.add(path)
        try:
            dev = hid.device()
            dev.open_path(path)
            dev.set_nonblocking(0)
            out.append((pg, dev))
        except Exception as e:
            print('打开 %r 失败: %s' % (path, e))
    return out


# 【2026-11-19 23:30 第 17 版：修掉两个从第 1 版就存在、一直没查的硬错误】
#
# 证据来源：官方客户端解包出来的 JS（asarext/dist_assets_D9v1Pp-7.js）
#
#   lm = (cmd, len, addr, data, reportSize, otherHeader, customHeader, lastFlag) => {
#       const c = new Uint8Array(reportSize).fill(0);
#       if (customHeader) { c.set(customHeader, 0); data && c.set(data, customHeader.length); return c; }
#       c[0] = 170;              // 0xAA
#       c[1] = cmd;
#       c[2] = len;
#       c[3] = addr & 255;
#       c[4] = addr >> 8 & 255;
#       if (otherHeader) for (u < 3) c[5+u] = otherHeader[u];
#       (!otherHeader || otherHeader.length < 2 || otherHeader[1] === undefined)
#           && (c[6] = lastFlag ? 1 : 0);
#       data && c.set(data, 8);   // ← 数据从第 8 字节开始，不是第 5
#   }
#
# 抓包 hidlog.txt（1394 帧、6968 条 0x32）逐条核对，完全对得上：
#   · 每帧 5 包：addr 0/56/112/168/224，len 56/56/56/56/20
#   · 数据从 pkt[8] 开始：addr=0 那包 pkt[8..11] = 00 00 00 11（灯 0 Esc 的 R,G,B,id）
#   · pkt[6]（帧结束标记）只有最后一包是 1，1392/1392 次，其余 4 包恒为 0
#
# 我们以前的做法：pkt[5:5+len] = data，且从不设 pkt[6]。
#   → 每个包的数据整体错开 3 字节，设备按 4 字节一组解析时组边界全歪，
#     落在边界上的那几颗灯就永远对不上号（所以"换什么布局都是那几颗坏"）。
#   → 没有帧结束标记，设备永远不知道这帧发完了，永远处在"半帧"状态。
# 这两个错跟分包/节奏/颜色全无关，所以改 16 版布局一次都没碰到它。
RPT_DATA_OFS = 8        # 数据在这个字节开始（官方 lm() 的 c.set(r, 8)）


def send_packet(dev, addr, data, ln=None, last=False):
    """发一个数据包。last=True 表示这是整帧的最后一个包（pkt[6]=1）。"""
    if ln is None:
        ln = len(data)
    pkt = bytearray(RPT)
    pkt[0] = 0xAA
    pkt[1] = 0x32
    pkt[2] = ln & 0xFF
    pkt[3] = addr & 0xFF
    pkt[4] = (addr >> 8) & 0xFF
    pkt[5] = 0
    pkt[6] = 1 if last else 0      # 帧结束标记
    pkt[7] = 0
    pkt[RPT_DATA_OFS:RPT_DATA_OFS + len(data)] = data
    return dev.write(b'\x00' + bytes(pkt))


# 【2026-11-18 23:38 修正：没有帧头，那 4 个 00 就是 Esc 自己】
#
# 抓包第一帧开头 16 字节：00 00 00 00 | 11 00 00 00 | 12 00 00 00 | 13 00 00 00
# 我一开始把第一个 4 字节当成"帧头"，于是所有灯整体后移一颗：
#   灯 0（Esc）被写到偏移 4 → 设备当成灯 1（"1"键）→ Esc 永远黑
#   灯 1 写到偏移 8 → 覆盖灯 2 …… 每一颗都显示成前一格的颜色
# 用户实测"除了 Esc 都正常亮"，正好就是这个症状（错一颗，画面看着还是蛇）。
#
# 正确对照（按灯 k 在 4k 还原，id 序列和抓包逐颗一致）：
#   偏移   0  id 00  灯 0  Esc
#   偏移   4  id 11  灯 1  1
#   偏移   8  id 12  灯 2  2
#   ...
#   偏移 220  id 53  灯55  LAlt    ← 最后一包 len=20 从这里开始
#   偏移 240  id 55  灯60  FN
# 244 = 61 组 × 4 字节，不多一字节也不少一字节，正好等于官方整帧长度。
#
#   偏移 4k   灯 k 的 id
#   偏移 4k+1 R
#   偏移 4k+2 G
#   偏移 4k+3 B
FRAME_LEN = 4 * 61              # 244
IDS = [TEMPLATE[4 * k + 3] for k in range(61)]


def build_frame(colors):
    """colors: 61 个 (r,g,b) → 244 字节官方格式帧。

    每组 4 字节 = [id, R, G, B]，灯 k 从偏移 4k 开始，整帧没有额外帧头。
    """
    out = bytearray(FRAME_LEN)
    n = len(colors)
    for k in range(min(n, 61)):
        o = 4 * k
        r, g, b = colors[k]
        out[o] = IDS[k]
        out[o + 1] = r & 0xFF
        out[o + 2] = g & 0xFF
        out[o + 3] = b & 0xFF
    return out


def send_cmd(dev, cmd, addr, data, ln=None, last=True):
    """发命令包。数据同样从第 8 字节开始；last 默认 True（握手命令都是单包）。"""
    if ln is None:
        ln = len(data)
    pkt = bytearray(RPT)
    pkt[0] = 0xAA
    pkt[1] = cmd
    pkt[2] = ln & 0xFF
    pkt[3] = addr & 0xFF
    pkt[4] = (addr >> 8) & 0xFF
    pkt[5] = 0
    pkt[6] = 1 if last else 0
    pkt[7] = 0
    pkt[RPT_DATA_OFS:RPT_DATA_OFS + len(data)] = data
    return dev.write(b'\x00' + bytes(pkt))


def _fill_spec():
    """可选：读 buf_fill.json，往 0x12 / 0x14 这类缓冲里塞颜色（调试用）

    文件格式：{"cmd": 4626, "color": [255, 0, 0], "start": 0, "end": 504}
    cmd 用十进制（4626 = 0x12, 4628 = 0x14）。没有这个文件就什么都不做。
    """
    p = os.path.join(HERE, 'buf_fill.json')
    if not os.path.exists(p):
        return None
    try:
        d = json.load(open(p, encoding='utf-8'))
        d.setdefault('start', 0)
        d.setdefault('end', 504)
        return d
    except Exception:
        return None


def _apply_fill(dev, spec):
    if not spec:
        return
    cmd = int(spec.get('cmd', 0x12))
    r, g, b = spec.get('color', [0, 0, 0])
    payload = bytes([r, g, b, 0]) * 14          # 56 字节
    for a in range(spec['start'], spec['end'] + 1, 56):
        send_cmd(dev, cmd, a, payload, 0x38)


def enter_live_mode(dev):
    """复刻客户端进 GIF 页时的握手：0x10 查询 -> 清空 0x12 -> 0x13 切模式 -> 清空 0x14"""
    send_cmd(dev, 0x10, 0, bytes([0, 0, 1]), 0x38)
    time.sleep(0.06)
    for a in range(0, 504, 56):
        send_cmd(dev, 0x12, a, bytes(56), 0x38)
    send_cmd(dev, 0x12, 504, bytes([0, 1, 0, 0, 0, 0, 0, 0]), 0x08)
    time.sleep(0.06)
    # 关键：data[1]=0x01（不是 data[2]），与抓包逐字节一致
    send_cmd(dev, 0x13, 0, bytes([0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]), 0x10)
    time.sleep(0.04)
    _apply_fill(dev, _fill_spec())
    for a in range(0, 504, 56):
        send_cmd(dev, 0x14, a, bytes(56), 0x38)
    send_cmd(dev, 0x14, 504, bytes([0, 1, 0, 0, 0, 0, 0, 0]), 0x08)
    time.sleep(0.06)


# 每个数据包开头的 4 个字节会被设备吞掉（写进去不生效）。
#
# 【2026-11-19 18:29 实测推翻】上面这条是错的。
# 红点探针（probe_offset.py）把每个包的第一组刷成纯红、整盘刷白，实测红点落在
#   - (键11) / O (键23) / J (键35) / N (键47)
# 也就是每组数据都写到了它本该去的那颗灯上，**设备一个字节都没跳过**。
# 之前"13/27/41/55 永远点不亮"的结论，是把"包与包之间 2.2ms 太密、设备写不完"
# 误判成了"开头 4 字节被吞"，于是后面所有"前移 4 字节 / 窗口互相重叠"的补偿
# 全都在治一个不存在的病，反而让每颗灯被两个包重复写、制造出新的撕裂。
#
# 【2026-11-19 18:40 定案】每包的第一组颜色设备不认（写进去不落地），
# 但它**不是包头**——数据还是按地址顺序一颗一颗落到灯上的。
#
# 证据链：
#   · 旧布局（地址 0/56/112/168/224，每包 14 颗）→ 除第 13/27/41/55 号键外
#     位置全对，那四颗黑着 → 说明"每包第一组"被吃掉。
#   · 上一版把键按 13 颗重新排（跳过包头）→ 整条蛇的位置全错位 →
#     说明第一组并没有被"跳过"，后面的数据是紧接着地址顺序落的。
#
# 所以正确的做法是：**每包前面垫一组重复的颜色**，让被吃掉的那一组是废的。
# 垫什么都可以，这里垫"上一颗键的颜色" —— 万一它没被吃掉，写的也是同一颗键、
# 同一个颜色，两种情况下都不会出错。
#
#   包1 addr   0 → 组0=占位 / 组1..13 = 键  0..12   (56 字节)
#   包2 addr  52 → 组0=键12 / 组1..13 = 键 13..25   (56 字节)
#   包3 addr 104 → 组0=键25 / 组1..13 = 键 26..38
#   包4 addr 156 → 组0=键38 / 组1..13 = 键 39..51
#   包5 addr 208 → 组0=键51 / 组1..13 = 键 52..64（用到 60）
#
# 每包仍是 56 字节（5 字节指令头 + 56 = 61 ≤ 64 字节报文上限，不能再多）。
#
# 【2026-11-19 20:53 定案：每个包最前面两颗设备不落地】
# 这一版用户报的闪键是 10 颗，排出来完全整齐：
#   0/1（Esc、1）、13/14（BkSp、Tab）、27/28（\、CapsLock）、
#   41/42（LShft、Z）、55/56（LAlt、Space）
# 也就是**每个包的前两颗**，5 个包 × 2 = 10 颗，一颗不多一颗不少。
#
# 这同时解释了以前的全部现象：
#   · 官方 5 包布局下 BkSp(13)、\(27) 不亮 —— 它们正是各包第 1 颗；
#   · 我按"每包 13 颗"重排（只挪 4 字节）→ 整条蛇错位 —— 挪得不够；
#   · 上一版补丁包（8 字节）毫无效果 —— 8 字节正好就是"前两颗"，整包被吞。
#
# 所以每个包 = 2 颗牺牲位(8字节) + 12 颗真颜色。包要往前挪 8 字节，
# 让真颜色从第 3 颗开始落地；牺牲位填的是"它自己落点那颗灯"的颜色
# （上一段已经写过的重复值），万一没被吞也不会写错颜色。
#
# 【2026-11-19 21:0x 再修：吞的不是 2 颗，是 4 颗 = 16 字节】
# 上面那版实测仍有 4 颗键在闪：退格(13)、[(25)、](26)、L(37)。
# 把它们换成"在包里排第几颗"，位置完全整齐：
#
#   灯13 → 包2 的第 2 颗（包内字节  8）  ← 真颜色的第一颗
#   灯25 → 包3 的第 2 颗（包内字节  8）
#   灯26 → 包3 的第 3 颗（包内字节 12）
#   灯37 → 包4 的第 2 颗（包内字节  8）
#
# 而排在包内第 6 颗（字节 24）以后的灯，一颗都没报过。
# 反过来看"没闪"的那些也是同一个规律：灯11/12 被包1 的**末尾**又写了一遍，
# 所以它们就算在包2 头部被吞，屏幕上留下的仍是包1 写的正确颜色。
#
# 【2026-11-19 21:40 定论：包内第 8 组（字节 28~31）是坏位置，绕开它就行】
#
# 用户切「固定·整块同一暗白」后报的 8 颗闪灯，换算成灯号是：
#   0 Esc / 13 BkSp / 20 Y / 27 \ / 34 H / 41 LShft / 48 M / 55 LAlt
# 对照当时的布局（每包 14 组，起点 -1/6/13/20/27/34/41/47）：
#   13,20,27,34,41,48 全部 = **各包的第 8 颗（g=7）**，55 = 最后一包第 9 颗。
# 而各包的第 1~7 颗（g=0..6）用户一颗都没报过。
#
# 更早的"红点探针"实验也印证：当时把红点画在每包第 1 颗（g=0）上，
# 灯 11/23/35/47 全都正常亮红 —— 说明 **g=0 是好的，坏的只有 g=7**。
# 于是：**每包第 8 组（包内字节 28~31）设备不采纳**。
# 只要包长 14 组就必然踩到一次，所以之前无论怎么挪起点，总有"每个包的第 8 颗"在闪。
#
# 解法：把包砍成 7 组（28 字节）。7 组的包没有第 8 组，天然绕开坏位置；
# 每颗灯只被一个包写一次，位置落在 g=0..6，全在安全区。
# 包数 8 → 9，但总字节反而更少（248，和官方抓包一字节不差）。
#
# 【2026-11-19 21:51 第三次修正：每包开头是 **2 组**（8 字节）不能用】
#
# 上一版（每包 1 组垫子 + 6 颗真灯，真灯从 g=1 起）实测，用户报坏的键：
#   6(灯6) +(灯12) R(18) P(24) S(30) K(36) Z(42) M(48) Win(54) FN(60)
#   —— 正好 6/12/18/24/30/36/42/48/54/60，**每包的第 2 颗(g=1)**，一颗不差。
#
# 三次实测串起来，规律非常干净：
#   14 组包(2 组垫子) → 报 g=7   (g0,g1 是垫子，被吞也看不出来)
#    7 组包(0 组垫子) → 报 g=0   (整组彻底丢，灯直接黑)
#    7 组包(1 组垫子) → 报 g=1
# 也就是说：**每个包最前面 2 组固定被吃掉**，垫子放几组，坏位置就往后挪几格。
# （14 组包时 g0/g1 都是垫子，所以先暴露的是"包长超过 28 字节后第二个报文头"的 g=7。）
#
# 结论：每包 = 2 组垫子(g=0,1) + 5 组真灯(g=2..6)，包长固定 28 字节。
# 61 颗灯 → 12 个包。灯 0(Esc) 只能在包1 的 g=1 上（坏位置），物理上救不了：
# 要让灯 0 排到 g=2，包地址得是 -4，不存在。
#
#   包1  addr   0 len 28 → 灯 -1.. 5   真灯 0..5
#   包2  addr  20 len 28 → 灯  4..10
#   包3  addr  40 len 28 → 灯  9..15
#   包4  addr  60 len 28 → 灯 14..20
#   包5  addr  80 len 28 → 灯 19..25
#   包6  addr 100 len 28 → 灯 24..30
#   包7  addr 120 len 28 → 灯 29..35
#   包8  addr 140 len 28 → 灯 34..40
#   包9  addr 160 len 28 → 灯 39..45
#   包10 addr 180 len 28 → 灯 44..50
#   包11 addr 200 len 28 → 灯 49..55
#   包12 addr 220 len 28 → 灯 54..60
#
# 每颗灯只被一个包写真颜色，位置全在 g=1..6；地址最大 248，与官方 0~247 一致。
#
# 【2026-11-19 22:02 第 11 版：官方分包 + 每帧变化的"动态垫子"】
#
# 官方抓包的分包（hidlog.txt，5964 条全是这个样式）：
#   AA 32 38 00 00 / AA 32 38 38 00 / AA 32 38 70 00 / AA 32 38 A8 00 / AA 32 14 E0 00
#   = 地址 0/56/112/168/224，长度 56/56/56/56/20，正序，间隔 0~5ms，帧周期 ~76ms。
#
# 照抄官方后，用户报：退格13 / 反斜杠27 / 左Shift41 / 左Alt55 不亮 —— 这四颗
# **正好是包2/3/4/5 各自的第 1 颗灯**（包1 的第 1 颗是"灯 -1"，不存在，所以它没暴露，
# 紧接着的 Esc(灯0, 第 2 颗) 一直闪）。
#
# 十次实测归一，只有一个自洽的机制：
#   设备拿收到的包和它自己存的那份**逐组比对**，从**第一个不相同**的组开始往后写，
#   **而这一组会被吞掉**。
#   → 包内第一颗"新颜色"永远写不进去；只有包内靠后的灯才能落地。
#   → 7 组零垫子报 g0、1 组垫子报 g1、2 组垫子报 g2：都是"第一颗新灯"，完全吻合。
#   → 灯13 是"黑"而不是"闪"：它从第一帧起就没写进去过，影子缓冲里一直是初始值，
#     所以每帧它都是"第一个不同"，每帧都被吞 → 永远黑。
#   → 之前那个固定 +1 的补丁无效，是因为写进影子后下一帧就不"不同"了。
#
# 【2026-11-19 22:42 第 15 版：包间重叠 3 格，真颜色从第 4 格起】
#
# 22:40 用户报：Esc(0)、回退(13)、左大括号/左中括号(25)、L(37) —— 并且在加偏移的
# 那一版里"别的键也全在闪"（偏移在暗灰上肉眼可见，我自己制造的）。
#
# 把六次实测按"坏键在包内排第几格"排一遍：
#   垫 0 格 → g0；垫 1 格 → g1；垫 2 格 → g2；垫 6 格 → g7
#   → 坏点永远等于"这个包里第一个真正的新颜色"，加垫子只是把它往后推一格。
#   上一版（5 包，重叠 2 格）坏的是 g2 —— 因为 g2 那颗灯**前面没有任何包写过**，
#   被吞就是彻底没了。这是真正漏掉的一环。
#
# 第 15 版：每包步进 11 颗灯（44 字节），让**前三格都被前一个包覆盖**：
#
#   包1 addr   0 len 56 → 灯 -1..12   第2格=Esc  第3格=灯1   真灯  2..12
#   包2 addr  44 len 56 → 灯 10..23   前三格 10/11/12（包1 写过）真灯 13..23
#   包3 addr  88 len 56 → 灯 21..34   前三格 21/22/23（包2 写过）真灯 24..34
#   包4 addr 132 len 56 → 灯 32..45   前三格 32/33/34（包3 写过）真灯 35..45
#   包5 addr 176 len 56 → 灯 43..56   前三格 43/44/45（包4 写过）真灯 46..56
#   包6 addr 220 len 28 → 灯 54..60   前三格 54/55/56（包5 写过）真灯 57..60
#
# 这样每颗灯都有一个"被吞了也无所谓"的副本在邻包里，且邻包把它写在 g12/g13
# 这种绝对安全的位置。倒序发送（220 → 0）保证邻包是最后写的那个。
# 校验结果：灯 2..60 的最后一次写入全部在 g>=3；只剩 Esc(灯0, p1 g1)。
FRAME_WINDOWS = ((0, 56), (56, 56), (112, 56), (168, 56), (224, 20))
PKG_KEYS = ((0, 12), (13, 26), (27, 40), (41, 54), (55, 59))

PATCH_WINDOWS = ()

# 每颗灯由哪个包负责
COVER = [[] for _ in range(70)]
for _i, (_a, _l) in enumerate(FRAME_WINDOWS):
    for _g in range(_l // 4):
        _k = (_a - 4) // 4 + _g
        if 0 <= _k < 70:
            COVER[_k].append(_i)

# 推流统计（kbld 会定期打印，用来判断到底是"丢包"还是"撕裂"）
STAT = {'frames': 0, 'pkts': 0, 'bad_frames': 0, 'bad_pkts': 0}

# 上一次真正发出去的是哪几包（kbld 用它算"某包多久没发了"，做保活）
LAST_SENT = []

# 帧序号：只用来让"动态垫子"每帧抖一下（奇偶翻转蓝色最低位）。
FRAME_NO = 0

# 每包之间隔多久再发下一包。
#
# 按 hidlog.txt 重新统计了官方客户端（1192 帧）：
#   · 每帧固定 5 包，地址 0 / 56 / 112 / 168 / 224
#   · 一整帧 5 包只花 **9~10ms**（包间约 2.2ms），不是 4ms
#   · 帧周期 65ms（15.4fps），不是 66.7ms
#
# 这两个数字都要对上：一帧拖到 20ms 才发完，键盘刷新时容易只吃到前一半，
# 后发的包（第 4、5 包 = 右侧那一片键）就晚一拍，看上去在抖。
#
# 现在一帧 7 包，2.2ms 间隔会拖到 15.4ms，比官方一帧（9~10ms）长一半。
# 收到 1.9ms：整帧 13.3ms，尽量贴近官方的"一口气发完"。
# 再往下压（1.4ms）会开始丢包：kbld 每 30 秒报的失败数一旦不是 0 就说明踩底线了。
# 【2026-11-19 21:52 包间隔再压到 0.4ms】
# 包数 11 → 12，每包固定 USB 开销约 7~8ms（和字节数无关）。实测：
#   0.7ms → 96ms/帧；0.4ms → 86ms/帧；0.2ms → 86ms/帧（到底了，坏包都 0）。
# 取 0.4ms：86ms 一帧约 11.6fps，蛇会略微慢一点，但优先保证不闪。
# 【2026-11-19 21:58 包间隔回到官方的 2ms】
# 官方抓包：同帧相邻包间隔 0~5ms，5 包整帧约 10ms，帧周期约 76ms。
# 我们现在 5 包 × 2ms = 10ms，与官方一致。（之前为了让 12 个包赶在 65ms 内
# 而压到 0.4ms，现在包少了，不需要压。）
PACKET_GAP = 0.002

# 补丁包之间的间隔（很小：它们只有 8 字节，目的就是尽快把那颗边界灯重写一遍）
PATCH_GAP = 0.0012

# 每个包连发几遍。
# 键盘取缓冲的动作发生在"包还没搬完"的时刻，于是每包**最前面那一两颗**
# 会被读成上一帧的旧颜色 —— 用户报的 Esc(包1第1颗) / BkSp(包2第2颗) /
# [(包3第2颗) / L(包4第2颗) 全是这个位置。只发"变化的包"能减少机会，
# 但蛇扫到哪一行，那一行的包就每步都得重写，那两颗就跟着闪。
#
# 连发两遍：第二遍发出时，键盘缓冲里已经是新颜色了，就算第二遍又被劈，
# 劈出来的还是新颜色，肉眼看不出差别。代价是包数翻倍（本来只发 1~2 包/帧）。
DUP_SEND = 1                 # 连发遍数（实测连发两遍没有改善，回到 1）
DUP_GAP = 0.0025             # 两遍之间留 2.5ms，让第一遍先落进缓冲

# 因为"每帧最多发 1 包"而没来得及发的包，留到下一帧。
# 任何时刻一个刷新周期（65ms）内只写一次，键盘就不会在写一半的时候取缓冲。
PENDING = set()

def push_frame_old(dev, colors):
    """旧打包（不前移）：留作回退用。"""
    buf = build_frame(colors)
    bad = 0
    need = 4 + 4 * (len(colors) - 1) + 3 - 224
    last_len = 20 if need <= 20 else min(56, ((need + 3) // 4) * 4)
    for i in range(4):
        n = send_packet(dev, i * 56, buf[i * 56:(i + 1) * 56], 0x38)
        if n is not None and n < 0:
            bad += 1
    n = send_packet(dev, 224, buf[224:224 + last_len], last_len)
    if n is not None and n < 0:
        bad += 1
    return bad


def push_frame(dev, colors, prev=None, full=False, also=(), limit=0):
    """推一帧。返回写失败的包数（0 = 全部写进去了）。

    非阻塞模式下 write 失败不会抛异常，只返回 -1，所以要自己数。

    prev = 上一帧的颜色。给了就**只发内容真的变了的那几个包**。
    also = 额外要求一起发的包号（保活用，通常最多 1 个）。

    背景：键盘在包与包之间会取一次缓冲，一帧分 5 包发就必然有 4 个
    "半新半旧"的瞬间，被劈到的往往是每包的第 1~2 颗键 ——
    实测用户报的 Esc(包1第1颗) / BkSp(包2第2颗) / [(包3第2颗) / L(包4第2颗)
    全都对得上。单包写入是一次原子传输，键盘取不到"半个包"，
    所以只发变化包之后，绝大多数帧一包都不发，那几颗键就再没机会被劈开。
    full=True 强制发全部 5 包（只给回退和调试用，正常路径不再用它）。
    """
    buf = build_frame(colors)
    global FRAME_NO
    FRAME_NO += 1
    flip = FRAME_NO & 1        # 每帧在 0/1 之间翻转，给"动态垫子"用
    # 【第 17 版】每帧固定发全部 5 包，不再"只发变化的包"。
    #
    # 设备靠最后一包的 pkt[6]=1 判定"这一帧收齐了"。只发 1~2 个包时永远凑不出
    # 那个"最后一包"，设备就一直停在半帧状态 —— 没被刷到的那几颗灯就是
    # 用户看到的"持续闪黑"。官方 1392 帧全部是每帧完整 5 包，一包不少。
    todo = list(range(len(FRAME_WINDOWS)))
    # 按地址升序发（和官方客户端一致）。每颗灯都被两个包写，内容相同，
    # 所以先后顺序不影响最终颜色；升序只是让"后写的包"覆盖范围更靠后。
    # 【2026-11-19 21:58 恢复官方顺序：地址 0 → 56 → 112 → 168 → 224（正序）】
    # 官方抓包里就是严格升序，中间还夹着 0~5ms 的间隔。照抄。
    # 【2026-11-19 22:28 改回倒序发送：从最右的包发到最左的包】
    #
    # 现在包与包重叠 2 组（8 字节），重叠的那两格就是被设备吞掉的两格。
    # 必须让每颗灯**最后一次写入**落在安全位置（g>=2）：
    #   灯 11/12 先被包2 的 g0/g1 写（吞），再被包1 的 g12/g13 写 —— 倒序才能保证后者在后。
    #   灯 23/24 同理（包3 g0/g1 吞 → 包2 g12/g13 写）。
    # 倒序发送正好把"自己那个包"排在相邻包之后，全盘都是安全的最后一次。
    todo = sorted(todo)

    bad = 0
    # 【2026-11-19 21:40 恢复正序（和官方客户端一致）】
    # 倒序是为了让"每颗灯最后一次被写"落在靠后的位置，但实测升序/倒序症状一模一样，
    # 说明设备根本不在意我们发的先后。现在包之间零重叠，每颗灯只被写一次，顺序彻底无关。
    sendlist = [(FRAME_WINDOWS[i][0], FRAME_WINDOWS[i][1], PACKET_GAP) for i in todo]
    for _i, (addr, ln, gap) in enumerate(sendlist):
        # 最后一个包带帧结束标记（官方 1392 帧里 1392 次都是这样）
        is_last = (_i == len(sendlist) - 1)
        payload = bytearray(buf[addr:addr + ln])
        # 每包开头那一组：填成"本包第一颗真灯自己的颜色"。
        # 实测这几颗（Esc/退格/]/右Shift）会闪成"垫组"的颜色 —— 说明那组有时会
        # 落到本包第一颗真灯上。填成同一个颜色，落与不落都一样。
        # 逐包单独改，不动共享缓冲区，所以上一包最后一颗键的颜色不受影响。
        # 每包开头那一组：填成"它自己落点那颗灯"的颜色。
        # 组0 的落点是 (addr-4)/4（包1 落在不存在的灯 -1）。
        # 以前这里填的是"本包第一颗真灯"的颜色，落点差一颗 —— 万一这组真的落地，
        # 就会把上一包最后一颗灯染成隔壁的颜色，那就是肉眼看到的"闪"。
        # 填它自己落点的颜色，落与不落都不会错。
        # 【2026-11-19 22:02 动态垫子：把"第一个不同"钉死在包首那一组】
        #
        # 设备逐组比对、从第一个不同处开始写并吞掉该组。所以包首那一组必须
        # **每帧都不同**，它的"不同"才会一直抢在真灯前面被吞掉。
        # 之前用固定 +1 失败，就是因为第二帧起就"相同"了。
        #
        # 这里把包首组的蓝色最低位按帧号奇偶翻转（±1/255，肉眼不可见）。
        # 它落在上一包已经写对的灯上（包1 落在不存在的灯 -1），
        # 就算真写进去了，颜色也只差 1，看不出来。
        # 【2026-11-19 22:42 第 15 版：不再做任何偏移；包1 的第 2 格固定填极暗灰】
        #
        # 22:40 用户报"别的键也全在闪" —— 上一版把偏移做成 +16/+8，在暗灰(30)上
        # 亮度差 50%，只要没被吞就会肉眼可见地跳，等于我自己制造了闪烁。已撤掉。
        #
        # 现在的容错靠布局本身：每包的第 1/2/3 格都写"前一个包已经写对过的灯"
        # （包间重叠 3 格），这三格被吞掉任何几格都无损，真颜色从第 4 格起才登场。
        #
        # 唯一的例外是包1：
        #   第 1 格 = 灯 -1（不存在）
        #   第 2 格 = 灯 0（Esc）—— 它前面没有包，救不了，会稳定黑
        #   第 3 格 = 灯 1 —— 只要第 2 格"不是新颜色"，灯 1 就能落地
        # 所以这里把包1 第 2 格固定成 (8,8,8)：与清屏后的全黑一定不同，
        # 【2026-11-19 22:50 第 16 版】这里不再做任何特殊填充。
        # 同包镜像双写已经把每颗灯写了两遍，包内每一格都是有效数据。
        ok = False
        for _rep in range(DUP_SEND):
            for _try in range(3):
                n = send_packet(dev, addr, bytes(payload), ln, last=is_last)
                if n == RPT + 1:
                    ok = True
                    break
                time.sleep(0.001)
            if not ok:
                break
            if _rep + 1 < DUP_SEND:
                time.sleep(DUP_GAP)
        if not ok:
            bad += 1
        if gap:
            time.sleep(gap)
    STAT['frames'] += 1
    STAT['pkts'] += len(sendlist)
    LAST_SENT[:] = todo
    if bad:
        STAT['bad_frames'] += 1
        STAT['bad_pkts'] += bad
    return bad


def parse_color(s):
    m = re.findall(r'\d+', s)
    return (int(m[0]) & 255, int(m[1]) & 255, int(m[2]) & 255)


def load_json(path):
    d = json.load(open(path, encoding='utf-8'))
    flat = [parse_color(c) for c in d['data']]
    frames = [flat[i:i + NKEY] for i in range(0, len(flat), NKEY)]
    return d.get('name', '?'), d.get('speed', 60), frames


def main():
    if len(sys.argv) < 2:
        print('用法: push.py test | push.py play <json> [fps] [秒数]')
        return

    devs = open_dev()
    if not devs:
        print('没找到键盘（可能被狼蛛软件占用，先退出它）')
        return
    print('已连接接口: ' + ', '.join('0x%04X' % p for p, _ in devs))

    try:
        if sys.argv[1] == 'test':
            # 测试图案：每行一种颜色，从上到下 红 绿 蓝 黄 白
            rows = [(14, (255, 0, 0)), (14, (0, 255, 0)), (13, (0, 0, 255)),
                    (12, (255, 200, 0)), (8, (255, 255, 255))]
            cols = []
            for n, c in rows:
                cols.extend([c] * n)
            assert len(cols) == 61, len(cols)
            print('发送测试帧：第1行红 第2行绿 第3行蓝 第4行黄 第5行白')
            for pg, dev in devs:
                enter_live_mode(dev)
            print('已发送模式握手')
            t0 = time.time()
            secs = float(sys.argv[2]) if len(sys.argv) > 2 else 20
            while time.time() - t0 < secs:
                for pg, dev in devs:
                    push_frame(dev, cols)
                time.sleep(0.08)
            print('测试帧发送结束')
            return

        path = sys.argv[2]
        fps = float(sys.argv[3]) if len(sys.argv) > 3 else 12.5
        dur = float(sys.argv[4]) if len(sys.argv) > 4 else 0
        name, speed, frames = load_json(path)
        print('灯效 %s  speed=%s  %d 帧  %gfps' % (name, speed, len(frames), fps))
        for pg, dev in devs:
            enter_live_mode(dev)
        interval = 1.0 / fps
        t0 = time.time()
        i = 0
        while True:
            nxt = t0 + i * interval
            d = nxt - time.time()
            if d > 0:
                time.sleep(d)
            for pg, dev in devs:
                push_frame(dev, frames[i % len(frames)])
            i += 1
            if dur and time.time() - t0 > dur:
                break
        print('已播放 %.1f 秒, %d 帧' % (time.time() - t0, i))
    finally:
        for pg, dev in devs:
            try:
                dev.close()
            except Exception:
                pass


if __name__ == '__main__':
    main()
