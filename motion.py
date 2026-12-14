"""陀螺仪 / 加速度计状态 —— 给 palette 里的样式读。

数据源（自动挑第一个能用的）：
  1. 串口：ESP32 小板，USB VID 0x303A（Espressif）
     每行发  "x,y,s\\n"   三个浮点，范围 -1..1
       x = 左右倾斜（右为正）
       y = 前后倾斜（下/靠近自己为正）
       s = 晃动强度 0..1（板子自己算的，也可以不发）
  2. 模拟：motion.simulate(True)，没硬件时调样式用
  3. 静止：全 0，样式退化成静态

样式侧只需要：
    import motion
    mx, my = motion.tilt()     # -1..1
    s      = motion.shake()    # 0..1

线程只做"读串口 + 写状态"，渲染侧只读快照，不加锁也不阻塞。
超过 TIMEOUT 没新数据就当静止，拔线不会让灯卡在最后一帧。
"""

import math
import threading
import time

TIMEOUT = 0.8          # 秒；超过这么久没数据 → 视为静止
SMOOTH = 0.35          # 指数平滑系数（越大越跟手，越小越稳）
SHAKE_DECAY = 0.90     # 每 20ms 衰减一次

# ---- I2C 陀螺仪（树莓派 / Linux 板直连 MPU6050）----
I2C_BUS = 1            # 树莓派 Zero 2 W 的 GPIO I2C 是 bus 1
I2C_ADDR = 0x68        # MPU6050 默认地址（AD0 拉高是 0x69）
AXIS_X = 1             # 焊的方向不对就改这里：1 / -1
AXIS_Y = 1
TILT_RANGE = math.pi / 3   # ±60° 映射到 ±1
GYRO_FULL = 20000.0    # 陀螺仪满量程参考值，用来算"晃动强度"

_lock = threading.Lock()
_tilt = [0.0, 0.0]     # 平滑后的倾角
_shake = [0.0]
_stamp = [0.0]         # 最后一次收到数据的时间
_source = ['idle']     # idle / serial / sim
_thread = None
_stop = False


# ------------------------------------------------------------------ 对外
def tilt():
    """当前倾角 (-1..1, -1..1)。超时返回 (0,0)。"""
    with _lock:
        if time.time() - _stamp[0] > TIMEOUT:
            return (0.0, 0.0)
        return (_tilt[0], _tilt[1])


def shake():
    """晃动强度 0..1，会自己衰减。"""
    with _lock:
        if time.time() - _stamp[0] > TIMEOUT:
            return 0.0
        return _shake[0]


def source():
    with _lock:
        return _source[0]


def push(x, y, s=None):
    """外部直接灌一个姿态（模拟器 / 手动测试用）。"""
    _feed(x, y, s, stamp=True)


def simulate(on=True):
    """开/关内置模拟器：绕圈倾斜 + 周期性晃一下。"""
    global _thread, _stop
    if on:
        with _lock:
            if _source[0] == 'sim':
                return
        stop()
        _stop = False
        _source[0] = 'sim'
        _thread = threading.Thread(target=_sim_loop, daemon=True)
        _thread.start()
    else:
        stop()


def start(prefer=None):
    """起读取线程。

    prefer:
      'i2c'    → 板子上直接焊 MPU6050（树莓派 / Linux 板）
      'serial' → ESP32 小板从 USB 串口喂数据
      None     → 先试 I2C，不行再试串口
    """
    global _thread, _stop
    if _thread is not None and _thread.is_alive():
        return
    _stop = False
    target = _i2c_loop if prefer == 'i2c' else (
        _serial_loop if prefer == 'serial' else _auto_loop)
    _thread = threading.Thread(target=target, daemon=True)
    _thread.start()


def _auto_loop():
    """先看有没有 I2C 上的陀螺仪，没有就退到串口。"""
    global _stop
    if _i2c_probe():
        _i2c_loop()
    else:
        _serial_loop()


def _i2c_probe():
    """试探 0x68 有没有人应答（MPU6050 默认地址）。"""
    try:
        from smbus2 import SMBus
    except Exception:
        return False
    try:
        bus = SMBus(I2C_BUS)
        try:
            bus.read_byte_data(I2C_ADDR, 0x75)      # WHO_AM_I，MPU6050 回 0x68
            return True
        finally:
            bus.close()
    except Exception:
        return False



def stop():
    global _stop
    _stop = True


def status():
    with _lock:
        src = _source[0]
        fresh = (time.time() - _stamp[0]) <= TIMEOUT
    return '%-6s tilt=%+.2f,%+.2f  shake=%.2f  %s' % (
        src, _tilt[0], _tilt[1], _shake[0], 'live' if fresh else 'stale')


# ------------------------------------------------------------------ 内部
def _feed(x, y, s=None, stamp=True):
    """把一条原始数据平滑后写进状态。"""
    x = max(-1.0, min(1.0, float(x)))
    y = max(-1.0, min(1.0, float(y)))
    with _lock:
        ox, oy = _tilt
        nx = ox + (x - ox) * SMOOTH
        ny = oy + (y - oy) * SMOOTH
        _tilt[0] = nx
        _tilt[1] = ny
        # 倾角变化快 = 在晃（板子没发 s 的时候靠这个兜底）
        if s is None:
            d = math.hypot(nx - ox, ny - oy)
            s = min(1.0, d * 18.0)
        if s > _shake[0]:
            _shake[0] = min(1.0, float(s))
        if stamp:
            _stamp[0] = time.time()


def _decay():
    """shake 自己往下掉（由渲染侧按时间调用也行，这里用后台线程统一做）。"""
    with _lock:
        _shake[0] *= SHAKE_DECAY


def _parse(line):
    """'0.12,-0.34' 或 '0.12,-0.34,0.5' 或 'TILT 0.12 -0.34 0.5'"""
    t = line.strip()
    if not t:
        return None
    if t[0].isalpha():
        parts = t.split()
        if len(parts) < 3:
            return None
        t = ','.join(parts[1:])
    parts = t.replace(' ', ',').split(',')
    if len(parts) < 2:
        return None
    try:
        x = float(parts[0])
        y = float(parts[1])
        s = float(parts[2]) if len(parts) > 2 else None
    except ValueError:
        return None
    return (x, y, s)


def _find_port():
    try:
        import serial.tools.list_ports as lp
    except Exception:
        return None
    for p in lp.comports():
        if p.vid == 0x303A:            # Espressif 原生 USB
            return p.device
    for p in lp.comports():
        desc = (p.description or '').lower()
        if 'esp32' in desc or 'usb jtag' in desc or 'cdc' in desc:
            return p.device
    return None


def _s16(hi, lo):
    v = (hi << 8) | lo
    return v - 65536 if v >= 32768 else v


def _i2c_loop():
    """板子上直连 MPU6050：读 14 字节，算倾角 + 晃动，喂给状态。"""
    global _stop
    try:
        from smbus2 import SMBus
    except Exception:
        with _lock:
            _source[0] = 'idle'
        return
    bus = None
    while not _stop:
        if bus is None:
            try:
                bus = SMBus(I2C_BUS)
                bus.write_byte_data(I2C_ADDR, 0x6B, 0)      # 退出睡眠
                bus.write_byte_data(I2C_ADDR, 0x1C, 0x00)   # 加速度 ±2g
                bus.write_byte_data(I2C_ADDR, 0x1B, 0x00)   # 陀螺 ±250°/s
                with _lock:
                    _source[0] = 'i2c'
            except Exception:
                bus = None
                with _lock:
                    _source[0] = 'idle'
                time.sleep(1.0)
                continue
        try:
            d = bus.read_i2c_block_data(I2C_ADDR, 0x3B, 14)
            ax, ay, az = _s16(d[0], d[1]), _s16(d[2], d[3]), _s16(d[4], d[5])
            gx, gy, gz = _s16(d[8], d[9]), _s16(d[10], d[11]), _s16(d[12], d[13])
            x = AXIS_X * math.atan2(ax, az) / TILT_RANGE
            y = AXIS_Y * math.atan2(ay, az) / TILT_RANGE
            s = min(1.0, math.sqrt(gx * gx + gy * gy + gz * gz) / GYRO_FULL)
            _feed(x, y, s)
        except Exception:
            bus = None
            with _lock:
                _source[0] = 'idle'
            time.sleep(0.5)
            continue
        time.sleep(0.02)


def _serial_loop():
    global _stop
    while not _stop:
        port = _find_port()
        if not port:
            time.sleep(1.0)
            continue
        try:
            import serial
            ser = serial.Serial(port, 115200, timeout=0.05)
        except Exception:
            time.sleep(1.0)
            continue
        with _lock:
            _source[0] = 'serial'
        last_decay = time.time()
        try:
            while not _stop:
                raw = ser.readline()
                if raw:
                    v = _parse(raw.decode('ascii', 'ignore'))
                    if v:
                        _feed(*v)
                now = time.time()
                if now - last_decay > 0.02:
                    _decay()
                    last_decay = now
        except Exception:
            pass
        finally:
            try:
                ser.close()
            except Exception:
                pass
            with _lock:
                if _source[0] == 'serial':
                    _source[0] = 'idle'
        time.sleep(0.5)


def _sim_loop():
    """绕圈 + 每 4 秒晃一下，纯粹为了调样式。"""
    global _stop
    t0 = time.time()
    last_decay = t0
    while not _stop:
        now = time.time()
        el = now - t0
        x = 0.75 * math.sin(el * 0.9)
        y = 0.55 * math.cos(el * 0.6)
        s = 0.0
        if (el % 4.0) < 0.5:
            s = 0.9
        _feed(x, y, s)
        if now - last_decay > 0.02:
            _decay()
            last_decay = now
        time.sleep(0.02)


if __name__ == '__main__':
    import sys
    if '--sim' in sys.argv:
        simulate(True)
    else:
        start()
    try:
        for _ in range(60):
            print(status())
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
