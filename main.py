#!/usr/bin/env python3
"""
GTA6手机版 — 免费服务器 (Flask + SocketIO)
功能：云存档 / 在线排行榜 / 资源热更新 / 多人联机(WebSocket)

部署到 Render.com:
  1. push整个server目录到GitHub
  2. Render.com → New → Web Service → 连接GitHub
  3. Build Command: pip install -r requirements.txt
  4. Start Command: python main.py
  5. 免费套餐即可

本地测试: python main.py → http://localhost:5000
"""
import json
import time
import os
import threading
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_socketio import SocketIO, emit, join_room, leave_room

# ─── 初始化 ──────────────────────────────────────────────────

app = Flask(__name__)
app.config['SECRET_KEY'] = 'gta6-mobile-free-server-2024'
CORS(app)  # 允许跨域(安卓端直接HTTP请求)

socketio = SocketIO(app, cors_allowed_origins="*", async_mode='eventlet')

# ─── 内存数据存储 (免费方案: 不用数据库) ─────────────────────
# Render免费套餐: 内存512MB，重启后清空
# 存档数据量很小(<1KB/人)，几百玩家无压力
# 如需持久化，可换用 Render PostgreSQL 免费版

saves = {}       # {deviceId: {progress, money, x, z, timestamp}}
leaderboard = [] # [{name, score, money, timestamp}]
online_players = {}  # {sessionId: {name, x, y, z, rotY, vehicle}}

# 资源热更新: 放在 /assets 目录
ASSETS_DIR = os.path.join(os.path.dirname(__file__), 'assets')
os.makedirs(ASSETS_DIR, exist_ok=True)

# ─── A. 云存档 API ───────────────────────────────────────────

@app.route('/api/save', methods=['POST'])
def upload_save():
    """上传存档"""
    data = request.json
    device_id = data.get('deviceId', 'unknown')
    saves[device_id] = {
        'progress': data.get('progress', 0),
        'money': data.get('money', 500),
        'x': data.get('x', 0),
        'z': data.get('z', 0),
        'health': data.get('health', 100),
        'weapons': data.get('weapons', []),
        'timestamp': time.time()
    }
    return jsonify({'ok': True, 'msg': '存档上传成功'})

@app.route('/api/save/<device_id>', methods=['GET'])
def download_save(device_id):
    """下载存档"""
    if device_id in saves:
        return jsonify({'ok': True, 'data': saves[device_id]})
    return jsonify({'ok': False, 'msg': '无存档'}), 404

# ─── C. 排行榜 API ───────────────────────────────────────────

@app.route('/api/rank/upload', methods=['POST'])
def upload_score():
    """上传分数"""
    data = request.json
    entry = {
        'name': data.get('name', 'Player'),
        'score': data.get('score', 0),
        'money': data.get('money', 0),
        'timestamp': time.time()
    }
    leaderboard.append(entry)
    leaderboard.sort(key=lambda x: x['score'], reverse=True)
    # 只保留前1000
    if len(leaderboard) > 1000:
        leaderboard[:] = leaderboard[:1000]
    return jsonify({'ok': True, 'rank': next(
        (i+1 for i,e in enumerate(leaderboard) if e is entry), -1)})

@app.route('/api/rank/top/<int:n>', methods=['GET'])
def get_top(n):
    """获取前N名"""
    n = min(n, 100)
    return jsonify({'ok': True, 'data': leaderboard[:n]})

@app.route('/api/rank/around/<int:score>', methods=['GET'])
def get_around(score):
    """获取某分数附近的排名"""
    around = [e for e in leaderboard if abs(e['score'] - score) < 1000]
    return jsonify({'ok': True, 'data': around})

# ─── D. 资源热更新 API ──────────────────────────────────────

@app.route('/api/assets/manifest', methods=['GET'])
def asset_manifest():
    """获取可用资源列表"""
    files = []
    if os.path.isdir(ASSETS_DIR):
        for f in os.listdir(ASSETS_DIR):
            path = os.path.join(ASSETS_DIR, f)
            if os.path.isfile(path):
                files.append({
                    'name': f,
                    'size': os.path.getsize(path),
                    'mtime': os.path.getmtime(path)
                })
    return jsonify({'ok': True, 'assets': files})

@app.route('/api/assets/download/<filename>', methods=['GET'])
def download_asset(filename):
    """下载资源文件"""
    return send_from_directory(ASSETS_DIR, filename)

@app.route('/api/assets/upload', methods=['POST'])
def upload_asset():
    """上传资源(管理员用)"""
    if 'file' not in request.files:
        return jsonify({'ok': False, 'msg': '无文件'}), 400
    f = request.files['file']
    f.save(os.path.join(ASSETS_DIR, f.filename))
    return jsonify({'ok': True, 'msg': '上传成功'})

# ─── B. 多人联机 (WebSocket) ────────────────────────────────

@socketio.on('connect')
def on_connect():
    print(f"[WS] 客户端连接: {request.sid}")
    emit('connected', {'sid': request.sid, 'online': len(online_players)})

@socketio.on('disconnect')
def on_disconnect():
    if request.sid in online_players:
        name = online_players[request.sid].get('name', 'unknown')
        del online_players[request.sid]
        # 广播玩家离开
        emit('player_left', {'sid': request.sid, 'name': name}, broadcast=True)
        print(f"[WS] {name} 离开, 在线: {len(online_players)}")

@socketio.on('join')
def on_join(data):
    """玩家加入联机"""
    name = data.get('name', 'Player')
    online_players[request.sid] = {
        'name': name,
        'x': data.get('x', 0),
        'y': data.get('y', 0),
        'z': data.get('z', 0),
        'rotY': data.get('rotY', 0),
        'vehicle': data.get('vehicle', False),
        'lastUpdate': time.time()
    }
    # 广播新玩家加入
    emit('player_joined', {
        'sid': request.sid,
        'name': name,
        'online': len(online_players)
    }, broadcast=True)
    # 给新玩家发当前在线列表
    emit('online_list', {
        'players': {k: v for k, v in online_players.items() if k != request.sid}
    })
    print(f"[WS] {name} 加入, 在线: {len(online_players)}")

@socketio.on('move')
def on_move(data):
    """玩家位置更新"""
    if request.sid not in online_players:
        return
    p = online_players[request.sid]
    p['x'] = data.get('x', p['x'])
    p['y'] = data.get('y', p['y'])
    p['z'] = data.get('z', p['z'])
    p['rotY'] = data.get('rotY', p['rotY'])
    p['vehicle'] = data.get('vehicle', p['vehicle'])
    p['lastUpdate'] = time.time()
    # 广播给其他玩家(不回传给自己)
    emit('player_moved', {
        'sid': request.sid,
        'x': p['x'], 'y': p['y'], 'z': p['z'],
        'rotY': p['rotY'], 'vehicle': p['vehicle']
    }, broadcast=True, include_self=False)

@socketio.on('chat')
def on_chat(data):
    """聊天消息"""
    name = online_players.get(request.sid, {}).get('name', 'unknown')
    msg = data.get('msg', '')[:200]  # 限200字
    emit('chat_msg', {
        'name': name,
        'msg': msg,
        'timestamp': time.time()
    }, broadcast=True)

# ─── 清理超时玩家 (30秒无更新) ──────────────────────────────

def cleanup_timeout():
    while True:
        time.sleep(10)
        now = time.time()
        expired = [sid for sid, p in online_players.items()
                   if now - p['lastUpdate'] > 30]
        for sid in expired:
            name = online_players[sid].get('name', 'unknown')
            del online_players[sid]
            socketio.emit('player_left', {'sid': sid, 'name': name})
            print(f"[WS] 超时移除: {name}")

# ─── 健康检查 ──────────────────────────────────────────────

@app.route('/api/health', methods=['GET'])
def health():
    return jsonify({
        'ok': True,
        'online': len(online_players),
        'saves': len(saves),
        'leaderboard': len(leaderboard),
        'uptime': time.time(),
        'version': '1.0'
    })

# ─── 启动 ────────────────────────────────────────────────────

if __name__ == '__main__':
    # 启动超时清理线程
    t = threading.Thread(target=cleanup_timeout, daemon=True)
    t.start()
    port = int(os.environ.get('PORT', 5000))
    print(f"=== GTA6手机版服务器启动 ===")
    print(f"端口: {port}")
    print(f"健康检查: http://localhost:{port}/api/health")
    print(f"存档API:  http://localhost:{port}/api/save")
    print(f"排行榜:  http://localhost:{port}/api/rank/top/10")
    print(f"资源:    http://localhost:{port}/api/assets/manifest")
    print(f"WebSocket: ws://localhost:{port}")
    socketio.run(app, host='0.0.0.0', port=port)