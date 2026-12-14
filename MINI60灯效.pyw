# -*- coding: utf-8 -*-
"""MINI60 灯效启动器

真正的主程序是同目录的 `kbld.py`（同时支持有线 FF68 与 2.4G AA24 两种后端）。
这里只是让「双击 MINI60灯效.pyw」这个习惯继续可用：
用 pythonw 运行本文件 → 直接进入 kbld.py 的主循环。

旧的独立实现（只支持有线、VID 0x80A2）已归档到
`_archive/legacy/MINI60灯效_旧版_有线FF68.pyw`，不要再改回来。
"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

if __name__ == '__main__':
    runpy.run_path(os.path.join(HERE, 'kbld.py'), run_name='__main__')
