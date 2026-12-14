# -*- coding: utf-8 -*-
"""MINI60 键位表：Windows 虚拟键码 -> 灯效帧里的键序号

帧内键序是行优先：第 1 行 14 个、第 2 行 14 个、第 3 行 13 个、第 4 行 12 个、第 5 行 8 个，共 61。
每个键给出物理坐标 (x, y)，单位是"一个标准键宽 = 1u"，整把键盘宽 15u、高 5u。
坐标取的是键帽中心，按真实 60% 配列的键帽宽度算（空格 6.25u、Backspace 2u、
Tab 1.5u、RShift 2.75u …），不是每格一样大 —— 灯珠就在键帽中心，所以这个坐标
就是灯珠的实际位置，扩散距离、爱心这类图案都靠它。
"""

ROWS = [14, 14, 13, 12, 8]
NKEY = 61

# 每一行的键，按从左到右顺序写 VKey
ROW_KEYS = [
    # 第 1 行：Esc 1..0 - = Backspace
    [0x1B, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x30, 0xBD, 0xBB, 0x08],
    # 第 2 行：Tab Q W E R T Y U I O P [ ] \
    [0x09, 0x51, 0x57, 0x45, 0x52, 0x54, 0x59, 0x55, 0x49, 0x4F, 0x50, 0xDB, 0xDD, 0xDC],
    # 第 3 行：Caps A S D F G H J K L ; ' Enter
    [0x14, 0x41, 0x53, 0x44, 0x46, 0x47, 0x48, 0x4A, 0x4B, 0x4C, 0xBA, 0xDE, 0x0D],
    # 第 4 行：LShift Z X C V B N M , . / RShift
    [0xA0, 0x5A, 0x58, 0x43, 0x56, 0x42, 0x4E, 0x4D, 0xBC, 0xBE, 0xBF, 0xA1],
    # 第 5 行：LCtrl LWin LAlt Space RAlt RCtrl App FN
    [0xA2, 0x5B, 0xA4, 0x20, 0xA5, 0xA3, 0x5D, 0x00],
]

# 每行键帽宽度（单位 u）。一行加起来必须正好 15u。
ROW_WIDTHS = [
    [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2],                      # Esc … Backspace 2u
    [1.5, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1.5],                  # Tab 1.5u … \ 1.5u
    [1.75, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2.25],                   # Caps 1.75u … Enter 2.25u
    [2.25, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2.75],                      # LShift 2.25u … RShift 2.75u
    [1.25, 1.25, 1.25, 6.25, 1.25, 1.25, 1.25, 1.25],                # Space 6.25u
]

# 键名（校准和日志用）
KEY_NAMES = [
    ["Esc", "1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "-", "=", "BkSp"],
    ["Tab", "Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P", "[", "]", "\\"],
    ["Caps", "A", "S", "D", "F", "G", "H", "J", "K", "L", ";", "'", "Enter"],
    ["LShft", "Z", "X", "C", "V", "B", "N", "M", ",", ".", "/", "RShft"],
    ["LCtrl", "LWin", "LAlt", "Space", "RAlt", "RCtrl", "App", "FN"],
]


def _build():
    """返回 (vk2idx, pos, name) 三张表，pos 是键帽中心（真实配列，单位 u）"""
    vk2idx = {}
    pos = [None] * NKEY
    name = [None] * NKEY
    k = 0
    for r, keys in enumerate(ROW_KEYS):
        n = ROWS[r]
        x = 0.0
        widths = ROW_WIDTHS[r]
        for c, vk in enumerate(keys[:n]):
            w = widths[c] if c < len(widths) else 1.0
            pos[k] = (round(x + w / 2.0, 3), float(r))
            name[k] = KEY_NAMES[r][c] if c < len(KEY_NAMES[r]) else str(vk)
            if vk:
                vk2idx.setdefault(vk, k)
            x += w
            k += 1
    return vk2idx, pos, name


VK2IDX, POS, NAME = _build()

# Raw Input 对某些修饰键可能只给"不区分左右"的通用码，补上映射（指向左边那个）
for _generic, _left in ((0x10, 0xA0), (0x11, 0xA2), (0x12, 0xA4)):
    _i = VK2IDX.get(_left)
    if _i is not None:
        VK2IDX.setdefault(_generic, _i)

# 反查：键序号 -> 键名（FK/FN 这类没有标准 VKey 的，靠这个兜底显示）
IDX2NAME = {i: NAME[i] for i in range(NKEY)}


def lookup(vk):
    """按键 -> 键序号，找不到返回 None"""
    return VK2IDX.get(vk)


if __name__ == "__main__":
    for i in range(NKEY):
        print("%2d  %-6s x=%4.1f y=%d" % (i, NAME[i], POS[i][0], POS[i][1]))
