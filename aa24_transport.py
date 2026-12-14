# -*- coding: utf-8 -*-
"""AA24 adapter for the MINI60 2.4G receiver's FF60/Usage 0x61 HID interface.

The renderer stays transport-agnostic: send_frame() accepts the same 61 RGB tuples
as the wired AA32 path. This module owns only wireless framing, differential writes,
and orderly restoration of the user's pre-run lighting state.
"""
import statistics
import time


REPORT_SIZE = 32
REPORT_ID_PREFIX = b"\x00"
DATA_OFFSET = 8
PAYLOAD_SIZE = 24
TABLE_SIZE = 512
SLOT_COUNT = 128
CUSTOM_MODE = 0x14


class AA24Transport:
    def __init__(self, dev, led_ids, logger=None):
        self.dev = dev
        self.led_ids = list(led_ids)
        if len(self.led_ids) != 61 or len(set(self.led_ids)) != 61:
            raise ValueError("AA24 backend needs 61 unique physical LED IDs")
        if any(not isinstance(slot, int) or slot < 0 or slot >= SLOT_COUNT
               for slot in self.led_ids):
            raise ValueError("physical LED ID outside AA24 0..127 table")
        self.logger = logger or (lambda _msg: None)
        self.original_effect = None
        self.original_table = None
        self.table_valid = False   # 原表是否是合法的 0..127 索引表（见 open()）
        self.current = {}
        self._last_write = {}      # 槽位 -> 上次写它的帧序号（决定下一帧先发哪组）
        self._seq = 0              # 单调递增的帧序号；不能用 time.time()，几帧之内会撞值
        self.ready = False
        self.mode_changed = False
        self.table_modified = False
        self.closed = False

    def _packet(self, cmd, addr, payload=b"", last=True):
        if len(payload) > PAYLOAD_SIZE:
            raise ValueError("AA24 payload exceeds 24 bytes")
        p = bytearray(REPORT_SIZE)
        p[0] = 0xAA
        p[1] = cmd
        p[2] = len(payload)
        p[3] = addr & 0xFF
        p[4] = (addr >> 8) & 0xFF
        p[5] = 0
        p[6] = 1 if last else 0
        p[7] = 0
        p[DATA_OFFSET:DATA_OFFSET + len(payload)] = payload
        return bytes(p)

    def _wait_ack(self, cmd, addr, timeout=0.60):
        # The official client correlates input reports by command, not by address.
        # Keep exactly one request outstanding and discard unrelated input reports.
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            remain = max(1, int((deadline - time.perf_counter()) * 1000))
            raw = self.dev.read(REPORT_SIZE, min(remain, 80))
            if not raw:
                continue
            b = bytes(raw)
            if len(b) == REPORT_SIZE + 1 and b[0] == 0:
                b = b[1:]
            if len(b) >= DATA_OFFSET and b[0] == 0x55 and b[1] == cmd:
                return b
        raise TimeoutError("AA%02X ACK timeout at address 0x%04X" % (cmd, addr))

    def _transact(self, cmd, addr, payload=b"", last=True, retries=2):
        p = self._packet(cmd, addr, payload, last)
        started = time.perf_counter()
        for attempt in range(retries + 1):
            written = self.dev.write(REPORT_ID_PREFIX + p)
            if written != REPORT_SIZE + 1:
                raise IOError("HID short write: %r (expected 33)" % (written,))
            try:
                self._wait_ack(cmd, addr)
                return (time.perf_counter() - started) * 1000.0
            except TimeoutError:
                if attempt >= retries:
                    raise
        raise AssertionError("unreachable")

    def _read_chunk(self, cmd, addr, n, last, retries=2):
        p = self._packet(cmd, addr, bytes(n), last)
        started = time.perf_counter()
        for attempt in range(retries + 1):
            written = self.dev.write(REPORT_ID_PREFIX + p)
            if written != REPORT_SIZE + 1:
                raise IOError("HID short write: %r (expected 33)" % (written,))
            try:
                reply = self._wait_ack(cmd, addr)
                data = reply[DATA_OFFSET:DATA_OFFSET + n]
                if len(data) != n:
                    raise IOError("AA%02X response data short at 0x%04X: %d/%d" %
                                  (cmd, addr, len(data), n))
                return data, (time.perf_counter() - started) * 1000.0
            except TimeoutError:
                if attempt >= retries:
                    raise
        raise AssertionError("unreachable")

    def _read(self, cmd, size):
        out = bytearray()
        for addr in range(0, size, PAYLOAD_SIZE):
            n = min(PAYLOAD_SIZE, size - addr)
            data, _ = self._read_chunk(cmd, addr, n, last=(addr + n == size))
            out.extend(data)
        if len(out) != size:
            raise IOError("AA%02X read length %d != %d" % (cmd, len(out), size))
        return bytes(out)

    def _write_table(self, table):
        if len(table) != TABLE_SIZE:
            raise ValueError("AA24 custom table must be exactly 512 bytes")
        times = []
        for addr in range(0, TABLE_SIZE, PAYLOAD_SIZE):
            payload = table[addr:addr + PAYLOAD_SIZE]
            ms = self._transact(0x24, addr, payload,
                                last=(addr + len(payload) == TABLE_SIZE))
            times.append(ms)
        return times

    def open(self):
        if self.ready or self.closed:
            raise RuntimeError("AA24 transport cannot be opened twice")
        self.original_effect = self._read(0x13, 16)
        original_table = self._read(0x14, TABLE_SIZE)

        bad_ids = [i for i in range(SLOT_COUNT)
                   if original_table[4 * i] != i]
        if bad_ids:
            # 2026-12-04 修复：设备不在自定义模式时，0x14 区根本没初始化，
            # 读回来是一堆会变的乱字节。旧代码要求「表必须先合法」才允许写，
            # 于是每次重试都读到空表、每次拒绝启动，程序永远起不来。
            # 现在：表无效 → 不当回滚快照，直接重建一张 id 0..127 的全黑表。
            self.logger("AA14 原表无效（%d 个槽位 id 不对，如 %s），视为空表："
                        "不备份、直接重建" % (len(bad_ids), bad_ids[:8]))
            self.original_table = None
            self.table_valid = False
            fresh = bytearray(TABLE_SIZE)
            for slot in range(SLOT_COUNT):
                fresh[4 * slot] = slot          # 槽位 id 索引，写一次就位
            self.table_modified = True          # 先置位：ACK 超时也可能已经写进去了
            self._write_table(bytes(fresh))
        else:
            self.original_table = original_table
            self.table_valid = True

        # We have a complete rollback snapshot before any mode or color write.
        if self.table_valid:
            self.current = {
                slot: tuple(self.original_table[4 * slot + 1:4 * slot + 4])
                for slot in self.led_ids
            }
        else:
            self.current = {slot: (0, 0, 0) for slot in self.led_ids}
        if self.original_effect[0] != CUSTOM_MODE:
            effect = bytearray(self.original_effect)
            effect[0] = CUSTOM_MODE
            effect[14] = 0xAA
            effect[15] = 0x55
            self.mode_changed = True  # Set first: a timed-out ACK may follow an applied write.
            self._transact(0x23, 0, bytes(effect))
            active_effect = self._read(0x13, 16)
            if active_effect[0] != CUSTOM_MODE:
                raise RuntimeError("AA23 did not switch the device to custom mode 0x14")
        self.ready = True
        self.logger("AA24 无线后端已就绪；原模式 0x%02X，%s" %
                    (self.original_effect[0],
                     "已备份 512 字节色表" if self.table_valid else "原表为空、已重建"))
        return self

    @staticmethod
    def _groups(changes):
        slots = sorted(changes)
        groups = []
        current = []
        for slot in slots:
            if current and (slot != current[-1] + 1 or len(current) >= 6):
                groups.append(current)
                current = []
            current.append(slot)
        if current:
            groups.append(current)
        return groups

    def _drain(self, limit=64):
        """把设备回上来的 ACK 全部读掉（非阻塞）。

        顶帧率时不再逐包等 ACK，但回包还是得读走：否则 IN 端点会积压，
        后面真正需要 ACK 的操作（切模式 / 恢复色表）就会先读到一堆过期回包。
        """
        for _ in range(limit):
            try:
                raw = self.dev.read(REPORT_SIZE, 0)     # timeout=0 → 非阻塞
            except Exception:
                return
            if not raw:
                return

    def send_frame(self, colors, wait_ack=True, force=False, max_packets=None):
        """发一帧。

        wait_ack：**默认 True，不要关**。关掉就没有流控，`dev.write()` 会在接收器
        缓冲区满之后永久阻塞（2026-11-21 实测卡死过一次，只能强杀进程）。
        force：无视本地缓存全量重发（纠错用；只在不等 ACK 的模式下需要）。
        max_packets：本帧最多发几个包，剩下的留到下一帧 —— 一帧塞太多包同样会把
        写操作堵住（死亡特效一次要改 61 个键，正好是这种突发）。
        """
        if not self.ready or self.closed:
            raise RuntimeError("AA24 transport is not open")
        if len(colors) != len(self.led_ids):
            raise ValueError("frame has %d colors; expected %d" %
                             (len(colors), len(self.led_ids)))
        desired = {slot: tuple(max(0, min(255, int(v))) for v in colors[i])
                   for i, slot in enumerate(self.led_ids)}
        changes = {slot: color for slot, color in desired.items()
                   if force or self.current.get(slot) != color}
        if not changes:
            return {"changed": 0, "packets": 0, "ack_ms": []}

        latencies = []
        groups = self._groups(changes)
        if max_packets and len(groups) > max_packets:
            # 2026-12-04 修复：原来直接 groups[:max_packets]，每次都从槽位号最小的
            # 那组开始取。61 个键的槽位不连续，分成 15 组，每帧只发 3 组 ——
            # 结果永远是 Esc + 数字行那 13 个键在更新，其余 48 个键（Tab/字母/
            # Shift/空格）永远轮不上，表现为「只有前两排会闪」。
            # 现在按「这组里最久没被写过的槽位」排序，自动轮转，所有键都能更新。
            groups.sort(key=lambda g: min(self._last_write.get(s, -1) for s in g))
            groups = groups[:max_packets]
        self._seq += 1
        seq = self._seq
        for group in groups:
            payload = bytearray()
            for slot in group:
                payload.extend((slot, *changes[slot]))
            # Mark before send: an ACK timeout can occur after the device applied it.
            self.table_modified = True
            if wait_ack:
                ms = self._transact(0x24, group[0] * 4, bytes(payload), last=True)
            else:
                p = self._packet(0x24, group[0] * 4, bytes(payload), last=True)
                written = self.dev.write(REPORT_ID_PREFIX + p)
                if written != REPORT_SIZE + 1:
                    raise IOError("HID short write: %r (expected 33)" % (written,))
                ms = 0.0
            latencies.append(ms)
            for slot in group:
                self.current[slot] = changes[slot]
                self._last_write[slot] = seq
        if not wait_ack:
            self._drain()
        return {"changed": len(changes), "packets": len(groups), "ack_ms": latencies}

    def close(self):
        if self.closed:
            return
        self.closed = True
        errors = []
        if self.table_modified and self.original_table is not None:
            try:
                times = self._write_table(self.original_table)
                restored = self._read(0x14, TABLE_SIZE)
                if restored != self.original_table:
                    offsets = [i for i, (a, b) in enumerate(zip(self.original_table, restored))
                               if a != b]
                    raise IOError("AA14 restore mismatch at %d bytes; first offsets %s" %
                                  (len(offsets), offsets[:12]))
                self.table_modified = False
                self.logger("AA24 原始 512 字节色表已恢复并逐字节验证；ACK 平均 %.1f ms" %
                            statistics.mean(times))
            except Exception as exc:
                errors.append("色表恢复失败: %s" % exc)
        elif self.table_modified:
            # 启动时原表本来就是空的（非自定义模式），没有东西可恢复
            self.table_modified = False
            self.logger("原表为空（启动时已重建），退出时跳过色表恢复")
        if self.mode_changed and self.original_effect is not None:
            try:
                self._transact(0x23, 0, self.original_effect)
                restored_effect = self._read(0x13, 16)
                if restored_effect != self.original_effect:
                    raise IOError("AA13 effect data does not match the saved original")
                self.mode_changed = False
                self.logger("AA13 原灯效模式已恢复")
            except Exception as exc:
                errors.append("原灯效模式恢复失败: %s" % exc)
        self.ready = False
        if errors:
            raise RuntimeError("；".join(errors))
