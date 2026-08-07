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
├── .env                 # 飞书密钥（不入镜像）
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
开始监控「奥德赛」排片
  影院 ID : 37534   poi : 1153113439
  ...
  系统通知: 开    飞书推送: 已启用（@所有人）
==================================================================
[2026-08-07 10:07:50]  影院: MOViE MOViE 影城（前滩太古里店）
影片: 奥德赛  ...
📺 观影日期（4 个）: 2026-08-08 / 2026-08-09 / ...
ℹ️ 首次抓取，以上为当前排片基线。
```

看到「飞书推送: 已启用」即环境变量注入成功。首轮建立基线不推送飞书；之后检测到新增场次才会推送到群里。

---

## 4. 日常运维命令

```bash
cd /root/maoyan-odyssey

docker compose ps                 # 查看运行状态
docker logs -f maoyan-odyssey     # 实时日志
docker logs --tail 100 maoyan-odyssey   # 最近 100 行

docker compose restart            # 重启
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

这是国内服务器拉取 Docker Hub 被墙的问题。报错出现在 BuildKit 的 metadata 阶段。**最有效的解法是先手动 pull 基础镜像**：

**① 手动拉取基础镜像（强烈推荐，能直接绕过 metadata 卡住）**
```bash
# 依次尝试各源，哪个能拉下就用哪个（约 1-2 分钟）
docker pull docker.1panel.live/library/python:3.12-slim
# 不行就换：
docker pull swr.cn-north-4.myhuaweicloud.com/library/python:3.12-slim
docker pull docker.m.daocloud.io/library/python:3.12-slim
docker pull docker.1ms.run/library/python:3.12-slim
```
拉成功后，**把 Dockerfile 第 11 行的 `FROM` 改成你拉成功的那个源**（默认已是 `docker.1panel.live`），再 `docker compose up -d --build`。build 会直接复用本地已拉取的镜像，不再走 metadata 阶段。

**② 配置 Docker 镜像加速器（一劳永逸）**
```bash
sudo mkdir -p /etc/docker
sudo tee /etc/docker/daemon.json <<'EOF'
{
  "registry-mirrors": [
    "https://docker.1panel.live",
    "https://docker.m.daocloud.io",
    "https://docker.1ms.run",
    "https://hub-mirror.c.163.com"
  ]
}
EOF
sudo systemctl daemon-reload
sudo systemctl restart docker
```
配置后可用标准写法 `FROM python:3.12-slim`（Docker 会自动走加速器）。

**③ 验证**
```bash
docker info | grep -A6 "Registry Mirrors"    # 确认加速器已生效
docker images | grep python                   # 确认基础镜像已拉取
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
1. 确认 `.env` 里三个变量正确（`docker exec maoyan-odyssey env | grep FEISHU`）
2. 看容器日志有无「飞书推送失败」提示
3. 飞书机器人安全设置若开了「自定义关键词」，关键词需包含卡片内容里的词（如"奥德赛"）
