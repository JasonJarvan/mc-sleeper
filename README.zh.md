# mc-sleeper

轻量级 Minecraft 服务器休眠唤醒代理。服务器无人时自动关闭节省资源，玩家连接时自动启动 — 客户端无需任何改动。

## 工作原理

```
玩家连接 :25565
    │
    ▼
 mc-sleeper (TCP 代理)
    │
    ├── 服务器停止 → 返回"正在唤醒" → 启动容器 → 玩家重连
    │
    └── 服务器运行 → 透明代理 → 正常游戏
    │
    └── 无人 10 分钟 → 自动停止容器
```

玩家只需连接 `服务器IP:25565`，代理对客户端完全透明。

## 功能特性

- **自动休眠** — 无人在线超过设定时间后自动停止 Docker 容器
- **自动唤醒** — 玩家尝试连接时自动启动服务器
- **透明代理** — 客户端无需任何修改
- **MC 协议消息** — 向连接的玩家显示"正在唤醒"等状态提示
- **轻量** — 内存占用约 8MB，纯 Python，除 `mcstatus` 外无外部依赖

## 环境要求

- Python 3.8+
- Docker
- `mcstatus`（`pip install mcstatus`）— 用于查询在线人数

## 快速开始

```bash
# 克隆
git clone https://github.com/JasonJarvan/mc-sleeper.git
cd mc-sleeper

# 配置（编辑 mc-sleeper.py 顶部）
#   CONTAINER         — Docker 容器名称
#   LISTEN_PORT       — 玩家连接端口（默认 25565）
#   SERVER_PORT       — 容器映射的主机端口（默认 25566）
#   IDLE_TIMEOUT_MINUTES — 空闲多少分钟后自动关服（默认 10）

# 运行
python3 mc-sleeper.py
```

## Docker Compose 配置

容器需要映射到不同的主机端口，让 mc-sleeper 能绑定 25565：

```yaml
services:
  mc:
    image: itzg/minecraft-server
    ports:
      - "25566:25565"  # 主机端口:容器端口 — 不能用 25565:25565
    # ...
```

## 以 systemd 服务运行

```ini
# ~/.config/systemd/user/mc-sleeper.service
[Unit]
Description=Minecraft Server Sleeper
After=docker.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /path/to/mc-sleeper.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now mc-sleeper.service
```

## 配置参数

编辑 `mc-sleeper.py` 顶部：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `CONTAINER` | `mc182` | Docker 容器名 |
| `LISTEN_PORT` | `25565` | 玩家连接端口 |
| `SERVER_PORT` | `25566` | 容器映射的主机端口 |
| `IDLE_TIMEOUT_MINUTES` | `10` | 空闲自动关服时间（分钟） |
| `CHECK_INTERVAL_SECONDS` | `60` | 空闲检测间隔（秒） |
| `START_TIMEOUT_SECONDS` | `180` | 服务器启动超时（秒） |

## 测试

```bash
cd test/

# 完整测试（会停启服务器，约 2 分钟）
python3 test_sleeper.py

# 仅测试状态代理（不停服）
python3 test_sleeper.py --skip-wake
```

## 许可证

MIT
