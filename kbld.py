# -*- coding: utf-8 -*-
"""MINI60 灯效常驻托盘程序

直接通过 HID 推流，不依赖狼蛛客户端。
托盘图标 -> 左键菜单：暂停/继续、换灯效、退出。
"""
import os
import sys
import time
import json
import socket
import threading
import traceback
import subprocess
import collections

import hid
from PIL import Image, ImageDraw
import pystray

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import push as P
import aa24_transport as wireless
import keymap as KM
import palette
import reactive
import panel
from keylisten import KeyListener

LOG = os.path.join(HERE, 'kbld.log')
CFG = os.path.join(HERE, 'kbld_config.json')
LOCK_PORT = 49777
VID, PID = 0x0C45, 0x80A2
PAGE = 0xFF68
DONGLE_VID, DONGLE_PID = 0x0C45, 0xFEFE
DONGLE_PAGE, DONGLE_USAGE = 0xFF60, 0x61
ANIM = os.path.join(HERE, 'anim_stagger.json')
PANEL_PORT = 8765          # 设置面板（只绑 127.0.0.1）

# 可调参数（都存在 kbld_config.json 的 tuning 段里）
# 这些旋钮和「选哪个样式」彻底解耦：换样式不会把速度/强度带跑。
DEFAULT_TUNING = {
    'brightness': 1.0,       # 全局亮度 0.15 ~ 1.0（合成完再乘，压在特效之后）
    'color_speed': 1.0,      # 底色换色速度倍率 0.25 ~ 3.0（>1 更快）
    'ripple_speed': 8.0,     # 暗环扩散速度 格/秒
    'ripple_dark': 1.0,      # 暗环强度 0 ~ 1
    'ripple_width': 0.95,    # 暗环半宽 格
    'idle_off_min': 0,       # 闲置多少分钟自动关灯省电，0 = 不关
}

# 每个旋钮的合法范围（面板和 API 都按这个夹紧，防止手抖填出天文数字）
TUNING_RANGE = {
    'brightness': (0.15, 1.0),
    'color_speed': (0.25, 3.0),
    'ripple_speed': (2.0, 20.0),
    'ripple_dark': (0.0, 1.0),
    'ripple_width': (0.3, 2.0),
    'idle_off_min': (0, 240),
}
FPS_ANIM = 1.0 / 0.065     # 播放 JSON 动画：官方客户端就是这个节拍，别动
FPS_LIVE = 1.0 / 0.065     # 实时模式：与官方客户端完全同节拍（65ms / 15.4fps）。
# 以前为了"错开相位"故意用 72ms，那是基于"少发包能减少撕裂"的错误假设。
# 官方抓包证明它每 65ms 把 5 个包**全部重写一遍**，一颗都不漏 —— 见下方注释。
#
# 2.4G AA24 是**按槽位差分写**，不是整帧 5 包，所以理论上没有 65ms 这个节拍限制。
#
# ⚠ 2026-11-21 21:36 试过把它提到 25 帧/秒并且发完不等 ACK，结果**卡死**：
#   不收 ACK 就没有节流，`dev.write()` 在接收器缓冲区满了以后**永久阻塞**，
#   工作线程卡在里面（日志里连 30 秒统计都没打出来），退出时恢复色表也卡在同一个
#   写操作上，进程只能强杀。结论：**AA24 必须逐包等 ACK**，ACK 本身就是流控。
#   想提高帧率只能减少每帧的包数（AA24_MAX_PACKETS），不能靠抢发。
FPS_AA24 = 1.0 / 0.065     # 2.4G 实时帧率（与 FPS_LIVE 同节拍）
AA24_WAIT_ACK = True       # 必须 True：False 会让 HID 写阻塞，见上面的卡死记录
AA24_MAX_PACKETS = 3       # 每帧最多发几个包；超出的留到下一帧（一帧塞爆同样会堵）
AA24_FULL_EVERY = 2.0      # 仅 wait_ack=False 时用：全量重发兜底
CHECK_EVERY = 2.0          # 秒，后台设备监视轮询间隔（不得在推流线程执行）
KEEP_FRAMES = 5            # 某个包这么多帧没发过就补发一次（5 帧 ≈ 0.36 秒，5 帧轮一圈）
# 为什么不能关：键盘固件会把自己很久没收到数据的那一片灯**整个熄掉**，
# 等蛇爬到那里再写，就会先黑一段、然后闪两下才亮回来（用户 18:02 描述的
# "彻底暗一会，然后闪两下"）。所以不动的包也要按低频轮着写一遍，让灯保持"热"的。


def log(msg):
    line = time.strftime('[%Y-%m-%d %H:%M:%S] ') + str(msg)
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 512 * 1024:
            os.replace(LOG, LOG + '.old')
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def load_cfg():
    try:
        with open(CFG, 'r', encoding='utf-8') as f:
            return json.load(f) or {}
    except Exception:
        return {}


def save_cfg(d):
    try:
        with open(CFG, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log('保存设置失败: %s' % e)


def aula_running():
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq Aula Hub.exe'],
                             capture_output=True, timeout=5,
                             startupinfo=si,
                             creationflags=0x08000000).stdout
        return b'Aula Hub.exe' in out
    except Exception:
        return False


# ---------------------------------------------------------------- 图标

KEYS = [(6, 6), (6, 6), (6, 6), (5, 5), (4, 4)]
PALETTE = [(255, 78, 78), (74, 214, 130), (86, 152, 255), (255, 198, 60), (240, 240, 240)]


def make_icon(color=(80, 210, 120)):
    img = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([1, 12, 62, 51], radius=7, fill=(24, 26, 32, 255))
    y = 17
    for i, (cols, rows_) in enumerate(KEYS):
        x = 7
        for j in range(cols):
            c = PALETTE[i] if (i + j) % 3 == 0 else tuple(int(v * 0.45) for v in PALETTE[i])
            d.rounded_rectangle([x, y, x + 6, y + 4], radius=1, fill=c + (255,))
            x += 8
        y += 6
    d.ellipse([48, 44, 60, 56], fill=color + (255,), outline=(16, 16, 20, 255))
    return img


# ---------------------------------------------------------------- 播放器

class Player:
    def __init__(self):
        self.frames = []
        self.anim_name = ''
        self.dev = None
        self.dev_path = None
        self.backend = None
        self.aa24 = None
        self.worker = None
        self.lock = threading.Lock()
        self._device_lost = threading.Event()
        self._watch_stop = threading.Event()
        self._watcher = None
        self.paused = False
        self.running = True
        self.status = '启动中'
        self.frames_sent = 0
        self._bad_frames = 0
        self._warned = False
        self._aa24_frames = 0
        self._aa24_packets = 0
        self._aa24_changed = 0
        self._last_full = 0.0              # 上一次全量重发（自愈）的时刻
        self.anim_path = ANIM
        self.mode = 'live'                 # 'live' 实时合成 / 'anim' 固定动画
        self.base_style = palette.DEFAULT   # 底色（palette.py）
        self.effect_key = reactive.DEFAULT  # 特效（reactive.py）
        self.tuning = dict(DEFAULT_TUNING)  # 可调参数（见 DEFAULT_TUNING）
        self.effect = reactive.make(self.effect_key)
        self.calib = False                  # 键位校准
        self.pressed = set()                # 当前按住的键（校准用）
        self.listener = None
        self._unknown_vk = set()
        self.last_activity = time.time()    # 最后一次按键（闲置关灯用）
        self.idle_dark = False              # 是否已因闲置关灯
        self.fps = 0.0                      # 最近若干帧的实测帧率（面板显示用）
        self._fps_marks = collections.deque(maxlen=24)
        self.last_cols = None               # 上一帧真正发出去的 61 个颜色（面板预览用）
        self.load_anim(ANIM)
        self.load_settings()

    # ---- 按键监听
    def start_listener(self):
        if self.listener:
            return
        self.listener = KeyListener(self.on_key, log=log)
        ok = self.listener.start()
        if ok:
            log('已接管按键监听，实时模式可用')
        else:
            log('按键监听启动失败，实时模式不会响应按键')

    def on_key(self, vk, down, devname):
        if down:
            self.last_activity = time.time()
            if self.idle_dark:
                self.idle_dark = False
                log('按键唤醒，恢复灯效')
        idx = KM.lookup(vk)
        if idx is None:
            if down and vk not in self._unknown_vk:
                self._unknown_vk.add(vk)
                log('收到未映射的按键 VKey=0x%02X（已记下，用于补表）' % vk)
            return
        if down:
            self.pressed.add(idx)
        else:
            self.pressed.discard(idx)
        self.effect.on_key(idx, down)
        if down and self.calib:
            log('校准：按了 %s（键序号 %d）' % (KM.NAME[idx], idx))

    # ---- 设置
    def load_settings(self):
        c = load_cfg()
        if c.get('base_style') in palette.STYLES:
            self.base_style = c['base_style']
        if c.get('effect') in reactive.EFFECTS:
            self.effect_key = c['effect']
        saved = c.get('tuning')
        if isinstance(saved, dict):
            for k, v in saved.items():
                if k in DEFAULT_TUNING and isinstance(v, (int, float)):
                    self.tuning[k] = float(v)
        self.apply_tuning()
        if c.get('mode') in ('live', 'anim'):
            self.mode = c['mode']
        log('设置：底色=%s  特效=%s  模式=%s'
            % (palette.label(self.base_style), reactive.label(self.effect_key), self.mode))
        self.log_tuning()
        self.save_settings()

    def log_tuning(self):
        t = self.tuning
        idle = ('%d 分钟' % t['idle_off_min']) if t['idle_off_min'] else '关'
        log('参数：亮度 %.0f%%  换色速度 %.2fx  暗环 强度 %.0f%%/速度 %.1f/厚度 %.2f  闲置关灯 %s'
            % (t['brightness'] * 100, t['color_speed'],
               t['ripple_dark'] * 100, t['ripple_speed'], t['ripple_width'], idle))

    def _effect_kw(self):
        """把面板上的三个滑块翻译成当前特效认的参数。

        三个滑块（速度/强度/厚度）对不同特效的物理含义不同：
          ripple       厚度 = 环的半宽
          splash       厚度 = 尾巴长度的倍率（×3.4，默认 0.95 → 3.2 格）
          splash-sharp 厚度 = 尾巴倍率（×2.1）+ 前缘（×0.5）
        所以换特效不用改参数，默认值就已经是各自最好看的形状。
        """
        t = self.tuning
        speed = float(t['ripple_speed'])
        dark = float(t['ripple_dark'])
        w = float(t['ripple_width'])
        if self.effect_key == 'splash':
            return {'speed': speed, 'dark': dark, 'tail': 3.4 * w}
        if self.effect_key == 'splash-sharp':
            return {'speed': speed, 'dark': dark,
                    'tail': 2.1 * w, 'lead': 0.5 * w}
        return {'speed': speed, 'dark': dark, 'width': w}

    def apply_tuning(self):
        """把 tuning 里的值真正应用到渲染链上（改参数后调用）。"""
        palette.set_speed(self.tuning['color_speed'])
        self.effect = reactive.make(self.effect_key, **self._effect_kw())
        self._sync_keep()

    def _mark_frame(self):
        """记录一帧的时间戳，算最近 24 帧的实测帧率（面板显示用）。"""
        now = time.time()
        self._fps_marks.append(now)
        if len(self._fps_marks) >= 2:
            span = self._fps_marks[-1] - self._fps_marks[0]
            if span > 0:
                self.fps = (len(self._fps_marks) - 1) / span

    def set_tuning(self, key, value):
        """面板调参入口：改一项，立刻生效并落盘。返回是否被接受。"""
        if key not in DEFAULT_TUNING:
            return False
        try:
            value = float(value)
        except (TypeError, ValueError):
            return False
        lo, hi = TUNING_RANGE.get(key, (None, None))
        if lo is not None:
            value = max(lo, min(hi, value))
        if key == 'idle_off_min':
            value = int(value)
        self.tuning[key] = value
        self.apply_tuning()
        self.save_settings()
        log('调参：%s = %s' % (key, value))
        return True

    def save_settings(self):
        save_cfg({'base_style': self.base_style,
                  'effect': self.effect_key,
                  'mode': self.mode,
                  'tuning': dict(self.tuning)})

    def set_base(self, key):
        if key not in palette.STYLES:
            return
        self.base_style = key
        self._sync_keep()
        self.save_settings()
        log('底色换成 %s' % palette.label(key))

    def set_effect(self, key):
        if key not in reactive.EFFECTS:
            return
        self.effect_key = key
        self.effect = reactive.make(key)
        self._sync_keep()
        self.save_settings()
        log('特效换成 %s' % reactive.label(key))

    def _sync_keep(self):
        """告诉特效：爱心那几格是"主角"，别把它压暗（否则纯红就变深红了）"""
        if hasattr(self.effect, 'keep'):
            if str(self.base_style).startswith('heart'):
                self.effect.keep = set(palette.HEART_KEYS)
            else:
                self.effect.keep = set()

    def compose(self, now, anim_frame=None):
        """把底色和特效合成为最终一帧。

        anim_frame 不为空时用它当底色（这样特效也能叠在固定动画上）。
        """
        if self.calib:
            cols = [(0, 0, 0)] * KM.NKEY
            for k in self.pressed:
                cols[k] = (255, 0, 0)
            return cols
        base = anim_frame if anim_frame is not None else palette.render(self.base_style, now)
        out = self.effect.apply(list(base), now)
        b = self.tuning.get('brightness', 1.0)
        if b < 0.999:
            # 亮度压在最后：特效的压暗比例不会被它带跑
            out = [(int(r * b), int(g * b), int(bb * b)) for r, g, bb in out]
        return out

    def mode_label(self):
        if self.calib:
            return '键位校准中'
        head = '固定动画（%s）' % self.anim_name if self.mode != 'live' else '实时合成'
        return '%s · %s + %s' % (head, palette.label(self.base_style),
                                 reactive.label(self.effect_key))

    # ---- 灯效文件
    def load_anim(self, path):
        try:
            name, speed, frames = P.load_json(path)
            if not frames:
                raise ValueError('没有帧数据')
            with self.lock:
                self.frames = frames
                self.anim_name = name or os.path.basename(path)
                self.anim_path = path
            log('载入灯效 %s  %d 帧' % (self.anim_name, len(frames)))
            return True
        except Exception as e:
            log('载入灯效失败 %s: %s' % (path, e))
            return False

    # ---- 设备
    def find_device(self):
        """Prefer the original wired FF68 endpoint; accept only the verified FF60 dongle."""
        devs = P.light_devices()
        for d in devs:
            if d.get('usage_page') == PAGE:
                return 'wired', d
        matches = [d for d in devs
                   if d.get('vendor_id') == DONGLE_VID
                   and d.get('product_id') == DONGLE_PID
                   and d.get('usage_page') == DONGLE_PAGE
                   and d.get('usage') == DONGLE_USAGE]
        if len(matches) == 1:
            return 'aa24', matches[0]
        if len(matches) > 1:
            return 'ambiguous', None
        return None, None

    def find_path(self):
        kind, d = self.find_device()
        return d.get('path') if d is not None and kind in ('wired', 'aa24') else None

    def close_dev(self):
        if self.aa24 is not None:
            backend = self.aa24
            self.aa24 = None
            try:
                backend.close()
            except Exception as e:
                log('AA24 关闭/恢复失败: %s' % e)
                self.set_status('无线状态恢复失败，检查 kbld.log')
        if self.dev is not None:
            try:
                self.dev.close()
            except Exception:
                pass
        self.dev = None
        self.dev_path = None
        self.backend = None

    def dongle_only(self):
        """Whether the verified 2.4G AA24 endpoint is the selected device."""
        kind, _d = self.find_device()
        return kind == 'aa24'

    def open_dev(self):
        kind, d = self.find_device()
        if kind == 'ambiguous':
            self.set_status('发现多个 2.4G 灯效接口，已安全停止')
            return False
        if d is None:
            if P.light_devices():
                self.set_status('检测到设备，但不是已验证的 FF68/FF60 灯效接口')
            else:
                self.set_status('未检测到键盘')
            return False
        if kind == 'aa24' and aula_running():
            self.set_status('请先退出 AULA Hub，释放 2.4G 灯效接口')
            return False
        path = d['path']
        try:
            dev = hid.device()
            dev.open_path(path)
            dev.set_nonblocking(1 if kind == 'wired' else 0)
        except Exception as e:
            log('打开键盘/接收器失败: %s' % e)
            self.set_status('键盘或接收器接口被占用')
            return False
        self.dev = dev
        self.dev_path = path
        self.backend = kind
        try:
            if kind == 'wired':
                # Preserve the existing FF68/AA32 handshake exactly.
                P.enter_live_mode(dev)
                log('已连接有线 FF68，沿用原 AA32 实时灯效路径')
                self.set_status('正在播放')
            else:
                self.aa24 = wireless.AA24Transport(dev, P.IDS, logger=log)
                self.aa24.open()
                log('已连接 2.4G FF60/Usage 0x61，启用 AA24 差分输出')
                self.set_status('2.4G AA24 播放中')
        except Exception as e:
            log('灯效后端初始化失败: %s' % e)
            self.close_dev()
            self.set_status('灯效接口初始化失败，查看 kbld.log')
            return False
        return True

    def _watch_devices(self):
        """设备枚举与进程查询放到监视线程，不能阻塞 15.4 FPS 的灯效循环。"""
        while not self._watch_stop.wait(CHECK_EVERY):
            watched_path = self.dev_path
            if watched_path is not None:
                try:
                    found_path = self.find_path()
                    if found_path != watched_path and self.dev_path == watched_path:
                        self._device_lost.set()
                except Exception:
                    pass
            if self.dev_path is not None and not self._warned and aula_running():
                self._warned = True
                log('注意：狼蛛客户端在运行，可能抢占灯效')

    def set_status(self, s):
        if s != self.status:
            self.status = s
            log('状态: %s' % s)

    # ---- 主循环
    def run(self):
        if self._watcher is None:
            self._watcher = threading.Thread(target=self._watch_devices,
                                            name='device-watch', daemon=True)
            self._watcher.start()
        last_stat = time.time()
        next_at = time.time()
        idx = 0
        prev_cols = None       # 上一帧颜色：只发变化包，见 push.push_frame
        frame_no = 0
        last_sent = [0] * len(P.FRAME_WINDOWS)   # 每个包最后一次发出去是第几帧
        last_frame_start = None
        max_frame_gap_ms = max_active_gap_ms = 0.0
        max_compose_ms = max_push_ms = max_work_ms = 0.0
        late_frames = active_late_frames = active_frames = 0
        while self.running:
            try:
                if self.dev is None:
                    if not self.open_dev():
                        time.sleep(1.5)
                        continue
                    next_at = time.time()
                    idx = 0
                    prev_cols = None       # 重连后必须整帧重发
                    last_frame_start = None
                    if not self.running:
                        break

                if self.paused:
                    last_frame_start = None
                    time.sleep(0.15)
                    continue

                live = (self.mode == 'live')
                with self.lock:
                    frames = self.frames
                if not live and not frames:
                    last_frame_start = None
                    time.sleep(0.5)
                    continue

                now = time.time()
                if self._device_lost.is_set():
                    self._device_lost.clear()
                    log('键盘已断开')
                    self.close_dev()
                    self.set_status('未检测到键盘')
                    continue

                frame_started = time.perf_counter()
                frame_gap_ms = None
                if last_frame_start is not None:
                    frame_gap_ms = (frame_started - last_frame_start) * 1000.0
                    max_frame_gap_ms = max(max_frame_gap_ms, frame_gap_ms)
                    if frame_gap_ms > 100.0:
                        late_frames += 1
                last_frame_start = frame_started
                compose_started = time.perf_counter()
                # 闲置关灯：长时间没按键就发全黑并停止渲染，等按键唤醒。
                # AA24 是差分写，全黑只发一次，之后没有变化就不会再发包 —— 真的省电。
                idle_min = self.tuning.get('idle_off_min', 0)
                if idle_min and not self.idle_dark \
                        and now - self.last_activity > idle_min * 60:
                    self.idle_dark = True
                    log('闲置 %d 分钟，关灯省电（按任意键恢复）' % idle_min)
                if self.idle_dark:
                    cols = [(0, 0, 0)] * KM.NKEY
                    interval = 1.0 / (FPS_AA24 if self.backend == 'aa24' else FPS_LIVE)
                    self.set_status('闲置关灯（按任意键恢复）')
                elif live:
                    cols = self.compose(now)
                    interval = 1.0 / (FPS_AA24 if self.backend == 'aa24' else FPS_LIVE)
                else:
                    fr = frames[idx % len(frames)]
                    idx += 1
                    cols = self.compose(now, fr)
                    interval = 1.0 / FPS_ANIM
                compose_ms = (time.perf_counter() - compose_started) * 1000.0
                max_compose_ms = max(max_compose_ms, compose_ms)
                effect_active = self.effect.active(now)
                if effect_active:
                    active_frames += 1
                    if frame_gap_ms is not None:
                        max_active_gap_ms = max(max_active_gap_ms, frame_gap_ms)
                        if frame_gap_ms > 100.0:
                            active_late_frames += 1

                push_started = time.perf_counter()
                # 以下 AA32 全量五包的说明仅适用于有线 FF68；2.4G 单独走 AA24 差分后端。
                #
                # 根因（对照官方抓包 hidlog.txt）：键盘对每个数据包的第 1 颗灯不是
                # 立刻生效的，它要等这个包下一次被写入时才落到灯上（等于每包第 1 颗
                # 走的是"上一次收到的这份数据"）。官方客户端每 65ms 把 5 包全部重发
                # 一遍，所以那个"上一次"永远只早 65ms，肉眼看不出来。
                #
                # 我们前几轮为了"减少撕裂"改成只发变化包，结果某个包可能几秒不被写，
                # 它第 1 颗灯手里的"上一次数据"就是几秒前的 → 这个包一被写，那颗灯
                # 先跳回几秒前的颜色、再被下一帧纠正 —— 这就是"颜色变也闪、不变也闪"。
                # 用户报的 Esc / 退格 / [ / L / 逗号，正好是 5 个包各自的第 1~2 颗。
                #
                # 所以：full=True（5 包全发），并且不再需要保活 / 变化检测 / 限流。
                if self.backend == 'aa24':
                    # Every effect reaches the same 61-RGB renderer; only the wire format differs.
                    # force 只在"不等 ACK"模式下用；等 ACK 时每次写都有确认，不需要全量重发。
                    force = (not AA24_WAIT_ACK) and now - self._last_full >= AA24_FULL_EVERY
                    if force:
                        self._last_full = now
                    stats = self.aa24.send_frame(cols, wait_ack=AA24_WAIT_ACK,
                                                 force=force, max_packets=AA24_MAX_PACKETS)
                    self._aa24_frames += 1
                    self._aa24_packets += stats['packets']
                    self._aa24_changed += stats['changed']
                    self.frames_sent += 1 if stats['changed'] else 0
                    bad = 0
                else:
                    # Preserve the existing wired FF68/AA32 full-frame path unchanged.
                    bad = P.push_frame(self.dev, cols, None, True)
                    if not bad:
                        for i in P.LAST_SENT:
                            last_sent[i] = frame_no
                    prev_cols = None if bad else cols
                    self.frames_sent += 1

                push_ms = (time.perf_counter() - push_started) * 1000.0
                max_push_ms = max(max_push_ms, push_ms)
                work_ms = (time.perf_counter() - frame_started) * 1000.0
                max_work_ms = max(max_work_ms, work_ms)
                self.last_cols = cols           # 面板的实时预览画的就是这一帧
                self._mark_frame()

                if now - last_stat > 30:
                    last_stat = now
                    if self.backend == 'aa24':
                        log('AA24 30 秒: %d 渲染帧 / %d 包 / %d 个键位变更'
                            % (self._aa24_frames, self._aa24_packets, self._aa24_changed))
                        self._aa24_frames = self._aa24_packets = self._aa24_changed = 0
                        max_frame_gap_ms = max_active_gap_ms = 0.0
                        max_compose_ms = max_push_ms = max_work_ms = 0.0
                        late_frames = active_late_frames = active_frames = 0
                    else:
                        st = P.STAT
                        log('有线推流 30 秒: %d 帧 / %d 包, 失败 %d 帧 / %d 包'
                            % (st['frames'], st['pkts'], st['bad_frames'], st['bad_pkts']))
                        log('有线时延 30 秒: 帧间隔最大 %.1fms（扩散中 %.1fms），合成最大 %.1fms，写包最大 %.1fms，帧工作最大 %.1fms，>100ms %d 次（扩散中 %d 次 / %d 帧）'
                            % (max_frame_gap_ms, max_active_gap_ms, max_compose_ms,
                               max_push_ms, max_work_ms, late_frames,
                               active_late_frames, active_frames))
                        st['frames'] = st['pkts'] = st['bad_frames'] = st['bad_pkts'] = 0
                        max_frame_gap_ms = max_active_gap_ms = 0.0
                        max_compose_ms = max_push_ms = max_work_ms = 0.0
                        late_frames = active_late_frames = active_frames = 0

                # AA24 waits for each ACK; drop overdue ticks instead of replaying stale frames.
                if bad:
                    self._bad_frames += 1
                    if self._bad_frames >= 15:
                        log('连续 %d 帧写入失败，重新握手' % self._bad_frames)
                        self._bad_frames = 0
                        self.close_dev()
                        self.set_status('重新连接中')
                        continue
                else:
                    self._bad_frames = 0

                next_at += interval
                d = next_at - time.time()
                if d > 0:
                    time.sleep(d)
                elif self.backend == 'aa24':
                    next_at = time.time()
                elif d < -0.6:              # 有线路径仍沿用原来的落后重对齐规则
                    next_at = time.time()

                playing = '2.4G AA24 播放中' if self.backend == 'aa24' else '正在播放'
                if self.status != playing and not self.paused:
                    self.set_status(playing)
            except Exception as e:
                log('推流异常: %s | %s' % (e, traceback.format_exc(limit=1)))
                self.close_dev()
                self.set_status('重新连接中')
                time.sleep(1.0)
        # Run restore/close only after the pump no longer has an in-flight HID request.
        self.close_dev()

    def stop(self):
        self.running = False
        self._watch_stop.set()
        watcher = self._watcher
        if watcher and watcher.is_alive() and watcher is not threading.current_thread():
            watcher.join()
        worker = self.worker
        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join()
        self.close_dev()
        if self.listener:
            self.listener.stop()


# ---------------------------------------------------------------- 托盘

def build_menu(player):
    """菜单文字全部用 lambda：pystray 只会在打开菜单时求值，
    求值发生在界面线程里，后台推流线程不碰任何界面对象。"""

    def toggle_pause(icon, item):
        player.paused = not player.paused
        player.set_status('已暂停' if player.paused else '正在播放')

    def switch_mode(icon, item):
        if player.mode == 'live':
            player.mode = 'anim'
            player.calib = False
            log('切到固定动画模式: %s' % player.anim_name)
        else:
            player.mode = 'live'
            log('切到实时合成模式')
        player.effect.clear()
        player.save_settings()

    def toggle_calib(icon, item):
        player.calib = not player.calib
        if player.calib:
            player.mode = 'live'
            player.effect.clear()
            log('进入键位校准模式：按下的键会亮红')
        else:
            player.pressed.clear()
            log('退出键位校准模式')

    def clear_ripples(icon, item):
        player.effect.clear()

    def pick_base(key):
        def _do(icon, item):
            player.set_base(key)
        return _do

    def pick_effect(key):
        def _do(icon, item):
            player.set_effect(key)
        return _do

    def reload_anim(icon, item):
        ok = player.load_anim(player.anim_path)
        try:
            icon.notify('已重新载入 %s' % player.anim_name if ok else '载入失败，见日志',
                        'MINI60 灯效')
        except Exception:
            pass

    def open_folder(icon, item):
        os.startfile(HERE)

    def show_panel(icon, item):
        panel.open_panel(PANEL_PORT)

    def pick_idle(minutes):
        def _do(icon, item):
            player.set_tuning('idle_off_min', minutes)
        return _do

    def quit_app(icon, item):
        log('用户退出')
        player.stop()
        icon.stop()

    # 底色按分组做成二级菜单（爱心 / 少女系 / 随机 / 彩虹 / 纯色 / 贪吃蛇 / 顺序），
    # 平铺 40 项一列太长，翻起来费劲。分组和顺序都由 palette.menu_groups() 给。
    def base_group(grp, items):
        sub = [pystray.MenuItem(
            short,
            pick_base(k),
            checked=(lambda key: lambda i: player.base_style == key)(k),
            radio=True) for k, short in items]
        return pystray.MenuItem(grp, pystray.Menu(*sub))

    base_items = [base_group(grp, items) for grp, items in palette.menu_groups()]

    effect_items = [pystray.MenuItem(
        label,
        pick_effect(k),
        checked=(lambda key: lambda i: player.effect_key == key)(k),
        radio=True) for k, (label, _cls) in reactive.EFFECTS.items()]

    idle_items = [pystray.MenuItem(
        txt,
        pick_idle(v),
        checked=(lambda m: lambda i: int(player.tuning.get('idle_off_min', 0)) == m)(v),
        radio=True) for v, txt in [(0, '不关'), (15, '15 分钟'), (30, '30 分钟'),
                                   (60, '1 小时'), (120, '2 小时')]]

    return pystray.Menu(
        pystray.MenuItem(lambda i: 'MINI60 灯效  ·  %d 帧已推送' % player.frames_sent,
                         None, enabled=False),
        pystray.MenuItem(lambda i: '状态：' + player.status, None, enabled=False),
        pystray.MenuItem(lambda i: '模式：' + player.mode_label(), None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('打开设置面板…', show_panel, default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('颜色底色', pystray.Menu(*base_items)),
        pystray.MenuItem('按键特效', pystray.Menu(*effect_items)),
        pystray.MenuItem('闲置关灯', pystray.Menu(*idle_items)),
        pystray.MenuItem('清空扩散', clear_ripples),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(lambda i: '切到固定动画' if player.mode == 'live' else '切到实时合成',
                         switch_mode),
        pystray.MenuItem(lambda i: '键位校准：%s' % ('开' if player.calib else '关'),
                         toggle_calib),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(lambda i: '继续播放' if player.paused else '暂停（冻结画面）', toggle_pause),
        pystray.MenuItem('重新载入动画文件', reload_anim),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('打开程序文件夹', open_folder),
        pystray.MenuItem('退出', quit_app),
    )


def single_instance():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(('127.0.0.1', LOCK_PORT))
        s.listen(1)
        return s
    except OSError:
        return None


def install_hooks():
    def excepthook(tp, val, tb):
        log('未捕获异常: %s' % ''.join(traceback.format_exception(tp, val, tb)))

    def threadhook(args):
        log('线程异常 %s: %s' % (getattr(args.thread, 'name', '?'),
                                ''.join(traceback.format_exception(
                                    args.exc_type, args.exc_value, args.exc_traceback))))

    sys.excepthook = excepthook
    try:
        threading.excepthook = threadhook
    except Exception:
        pass


def main():
    lock = single_instance()
    if lock is None:
        log('已有实例在运行，退出本次启动')
        return

    install_hooks()
    player = Player()
    icon = pystray.Icon('mini60', make_icon(), 'MINI60 灯效', build_menu(player))

    srv = panel.start(player, PANEL_PORT)
    if srv is not None:
        log('设置面板已就绪: http://127.0.0.1:%d/' % PANEL_PORT)
    else:
        log('设置面板端口 %d 被占用，面板不可用（灯效不受影响）' % PANEL_PORT)

    player.start_listener()
    player.worker = threading.Thread(target=player.run, name='pump', daemon=True)
    player.worker.start()

    # 陀螺仪：后台线程找串口，插上就有数据；没插就安静停在 idle
    try:
        import motion
        motion.start()
        log('陀螺仪监听已启动（%s）' % motion.source())
    except Exception:
        log('陀螺仪监听启动失败: %s' % traceback.format_exc())

    log('托盘程序启动')

    try:
        icon.run()
    except Exception:
        log('托盘异常退出: %s' % traceback.format_exc())
    finally:
        player.stop()
    log('退出完成')


if __name__ == '__main__':
    main()
