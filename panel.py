# -*- coding: utf-8 -*-
"""本地设置面板：只绑 127.0.0.1，改参数实时生效。

kbld.py 启动时起一个后台线程跑它；托盘菜单「设置面板」会打开浏览器。
所有写操作都走 Player.set_tuning / save_settings，和托盘菜单用的是同一套。
"""
import json
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import palette
import reactive
import keymap as KM

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL_HTML = os.path.join(HERE, 'panel.html')


def style_groups():
    out = []
    for group, items in palette.menu_groups():
        out.append({
            'group': group,
            'items': [{'key': k, 'short': s, 'label': palette.label(k)}
                      for k, s in items],
        })
    return out


def effect_list():
    return [{'key': k, 'label': v[0]} for k, v in reactive.EFFECTS.items()]


def state_of(player):
    # 当前底色原本的换色周期，面板用它算「现在几秒换一批」
    try:
        inst = palette.provider(player.base_style)
        base_hold = getattr(inst, 'hold', None)
    except Exception:
        base_hold = None
    return {
        'status': player.status,
        'backend': player.backend or '-',
        'fps': round(player.fps, 1),
        'frames_sent': player.frames_sent,
        'mode': player.mode,
        'idle_dark': bool(player.idle_dark),
        'base_style': player.base_style,
        'effect': player.effect_key,
        'base_hold': base_hold,
        'colors': [list(c) for c in (player.last_cols or [])],
        'pos': [[round(KM.POS[k][0], 3), round(KM.POS[k][1], 3)]
                for k in range(KM.NKEY)],
        'widths': [w for row in KM.ROW_WIDTHS for w in row],
        'tuning': dict(player.tuning),
        'styles': style_groups(),
        'effects': effect_list(),
    }


def apply_change(player, data):
    """面板提交的改动。返回是否至少有一项被接受。"""
    changed = False
    style = data.get('base_style')
    if isinstance(style, str) and style in palette.STYLES:
        player.base_style = style
        player.save_settings()
        changed = True
    eff = data.get('effect')
    if isinstance(eff, str) and eff in reactive.EFFECTS:
        player.effect_key = eff
        player.apply_tuning()          # 重建特效实例，带上当前参数
        player.save_settings()
        changed = True
    tuning = data.get('tuning')
    if isinstance(tuning, dict):
        for key, value in tuning.items():
            if player.set_tuning(key, value):
                changed = True
    return changed


class Handler(BaseHTTPRequestHandler):
    player = None

    def log_message(self, *args):
        pass                            # 不要往控制台刷访问日志

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_GET(self):
        path = self.path.split('?')[0]
        if path.startswith('/api/state'):
            self._send(200, json.dumps(state_of(self.player), ensure_ascii=False))
        elif path in ('/', '/index.html'):
            try:
                with open(PANEL_HTML, 'rb') as f:
                    self._send(200, f.read(), 'text/html; charset=utf-8')
            except Exception as e:
                self._send(500, 'panel.html 读不到: %s' % e, 'text/plain; charset=utf-8')
        else:
            self._send(404, 'not found', 'text/plain; charset=utf-8')

    def do_POST(self):
        if not self.path.startswith('/api/set'):
            self._send(404, 'not found', 'text/plain; charset=utf-8')
            return
        try:
            n = int(self.headers.get('Content-Length') or 0)
            data = json.loads(self.rfile.read(n) or b'{}')
        except Exception:
            self._send(400, json.dumps({'ok': False, 'error': 'bad json'}))
            return
        try:
            ok = apply_change(self.player, data)
        except Exception as e:
            self._send(500, json.dumps({'ok': False, 'error': str(e)},
                                       ensure_ascii=False))
            return
        self._send(200 if ok else 400,
                   json.dumps({'ok': ok, 'state': state_of(self.player)},
                              ensure_ascii=False))


def start(player, port):
    """起面板线程。端口被占就返回 None（不影响灯效）。"""
    Handler.player = player
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    except OSError:
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name='panel', daemon=True).start()
    return srv


def open_panel(port):
    try:
        webbrowser.open('http://127.0.0.1:%d/' % port)
    except Exception:
        pass
