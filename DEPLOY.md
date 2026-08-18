# 部署到轻量云服务器（Docker）

> 目标服务器：2核2G内存40G硬盘，Ubuntu/Debian 系统
> 部署方式：Docker + docker-compose，开机自启、日志持久化

## 0. 项目文件结构

```
moviemovie/
├── main.py              # 爬虫主程序
├── requirements.txt     # Python 依赖（仅 requests）
├── Dockerfile           # 镜像构建
├── docker-compose.yml   # 编排配置
├── .env                 # 运行参数（抓取间隔等，不入镜像）
├── bots.json            # 飞书机器人配置（volume 挂载，不入镜像）
├── targets.json         # 监控目标配置（volume 挂载，不入镜像）
├── .dockerignore
└── logs/                # 运行日志（volume 挂载，自动生成）
```

---

## 1. 服务器安装 Docker（Ubuntu/Debian）

SSH 登录服务器后执行（使用阿里云镜像加速）：

```bash
# 一键安装 Docker（含 compose 插件）
curl -fsSL https://get.docker.com | bash -s docker --mirror Aliyun

# 启动并设置开机自启
sudo systemctl enable --now docker

# 验证
docker --version
docker compose version
```

> CentOS 系统同样可用上面的命令；若 `curl` 没装：`sudo apt install -y curl`（Ubuntu）或 `sudo yum install -y curl`（CentOS）。

---

## 2. 上传项目文件到服务器

在**本地 Windows** 终端执行（把 `用户名@服务器IP` 换成你的）：

```bash
# 用 scp 上传整个目录
scp -r e:/AI/moviemovie 用户名@服务器IP:/root/maoyan-odyssey
```

或者，在服务器上用 `git clone`（如果你已推到仓库）。本项目文件很小，scp 最快。

> Windows 上 `scp` 已自带（Win10+）。也可用 WinSCP / FinalShell 等图形工具拖拽上传。

上传后在服务器确认：

```bash
cd /root/maoyan-odyssey
ls -la   # 应看到 main.py Dockerfile docker-compose.yml .env requirements.txt
```

> `.env`、`bots.json`、`targets.json` 含密钥/个人配置，**不入 git 仓库**。若用 `git clone` 方式上传，需手动生成：
> ```bash
> cp .env.example .env && vi .env
> cp bots.json.example bots.json && vi bots.json
> cp targets.json.example targets.json && vi targets.json
> ```
> 这三个文件**必须先存在**，否则 docker-compose 挂载时会把挂载点当成目录创建，导致启动异常。

---

## 3. 启动容器

```bash
cd /root/maoyan-odyssey

# 构建镜像并后台启动
docker compose up -d --build
```

首次构建会拉取 python:3.12-slim 镜像（约 1-2 分钟）。完成后查看状态：

```bash
docker compose ps              # 应为 running 状态
docker logs -f maoyan-odyssey  # 实时查看日志，Ctrl+C 退出查看
```

正常应看到类似输出：

```
开始监控，共 1 个目标
  抓取间隔: 10s（±0s 抖动）  超时: 15s  重试: 2
  系统通知: 关    飞书推送: 已启用（2 个机器人）
  整点简报: 每 3600s
  [1] 奥德赛@MOViE MOViE  (cinemaId=37534 → bot:['default'])
==================================================================
[2026-08-18 10:07:50]  影院: MOViE MOViE 影城（前滩太古里店）
影片: 奥德赛  ...
📺 观影日期（4 个）: 2026-08-19 / 2026-08-20 / ...
ℹ️ 首次抓取，以上为当前排片基线。
```

看到「飞书推送: 已启用（N 个机器人）」即 `bots.json` 加载成功。首轮建立基线不推送飞书；之后检测到新增场次才会推送到群里。

---

## 4. 日常运维命令

```bash
cd /root/maoyan-odyssey

docker compose ps                 # 查看运行状态
docker logs -f maoyan-odyssey     # 实时日志
docker logs --tail 100 maoyan-odyssey   # 最近 100 行

docker compose restart            # 重启（改配置 .env/bots.json/targets.json 后用它）
docker compose stop               # 停止
docker compose down               # 停止并删除容器（镜像/日志保留）
docker compose up -d --build      # 改代码后重新构建并启动

# 查看日志文件（每行一条 JSON，按天分文件）
ls logs/
tail -n 5 logs/maoyan_$(date +%Y%m%d).jsonl
```

容器已配置 `restart: unless-stopped`，**服务器重启后会自动拉起**，无需额外操作。

---

## 5. 常见问题

**Q: 构建报错 `failed to resolve source metadata` / `python:3.12-slim: not found` / `load metadata for ... failed`？**

这是国内服务器拉取 Docker Hub 被墙的问题。**首选方案是配置镜像加速器**，配好后 Dockerfile 的标准写法 `FROM python:3.12-slim` 即可自动走加速拉取。

**① 配置 Docker 镜像加速器（推荐，一劳永逸）**
```bash
sudo mkdir -p /etc/docker
sudo tee /etc/docker/daemon.json <<'EOF'
{
  "registry-mirrors": [
    "https://docker.1panel.live",
    "https://docker.m.daocloud.io",
    "https://docker.1ms.run"
  ]
}
EOF
sudo systemctl daemon-reload
sudo systemctl restart docker
```
配置后重新 `docker compose up -d --build` 即可。

**② 验证加速器是否生效**
```bash
docker info | grep -A6 "Registry Mirrors"    # 应显示配置的镜像源
```

**③ 备选：手动 pull 绕过 metadata 卡住**
若加速器配了仍卡在 metadata 阶段，先手动拉基础镜像，build 时会复用本地镜像：
```bash
docker pull python:3.12-slim          # 走加速器拉取
# 若仍失败，临时用带源前缀的地址手动拉，再 tag 回标准名：
# docker pull docker.1panel.live/library/python:3.12-slim
# docker tag  docker.1panel.live/library/python:3.12-slim  python:3.12-slim
```

> 已知不稳定/失效的源（2026年实测）：`hub-mirror.c.163.com`、`dockerhub.icu`、`dockerpull.org`、`registry.docker-cn.com` 连接失败，不要用。

**Q: 拉取镜像很慢？**
同上，配置镜像加速器即可。清华源 pip 已在 Dockerfile 内配置，pip 装依赖不会慢。

**Q: 想改抓取间隔（默认 10 秒）？**
编辑 `docker-compose.yml`，取消 `command` 行注释并改数值，然后 `docker compose up -d`。

**Q: 磁盘空间 / 日志清理？**
日志按天生成，每天约 1-2MB，40G 硬盘可存数年。如需定期清理 30 天前的日志：
```bash
find /root/maoyan-odyssey/logs -name "*.jsonl" -mtime +30 -delete
```

**Q: 飞书收不到通知？**
1. 确认 `bots.json` 配置正确（`docker exec maoyan-odyssey cat /app/bots.json`），并检查 `targets.json` 里的 `bot` 字段引用了正确的机器人名
2. 看容器日志有无「飞书推送失败」提示，启动横幅的「飞书推送: 已启用（N 个机器人）」应显示 N>0
3. 飞书机器人安全设置若开了「自定义关键词」，关键词需包含卡片内容里的词（如"奥德赛"）

**Q: 改了 `bots.json` / `targets.json` / `.env` 后怎么生效？**
配置以 volume 挂载，**无需重建镜像**，重启容器即可：
```bash
docker compose restart
```
