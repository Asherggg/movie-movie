# 猫眼「奥德赛」排片监控

> 每 N 秒抓取一次猫眼影院排片，监控目标影片的新增场次，触发时推送 **飞书群聊通知** + **Windows 桌面通知**，并写入日志。支持 Docker 一键部署到轻量云服务器。

## 功能特性

- 🎬 **排片监控**：定时抓取指定影院的排片数据，提取目标影片的观影日期与场次
- 📨 **飞书群聊提醒**：检测到新增日期/场次时，推送交互卡片到飞书群（支持 @所有人、签名校验）
- 🔔 **桌面通知**：Windows 下弹 Toast 通知（服务器端自动降级，仅靠飞书）
- 🛡️ **风控检测**：自动识别 403 / 验证码页 / 静默拦截等风控信号，输出日志并指数退避
- 📝 **日志持久化**：按天记录排片快照（JSONL）+ 独立风控日志
- 🐳 **Docker 部署**：一键容器化，开机自启、日志卷持久化

## 快速开始

### 本地运行

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置飞书通知（复制模板并填入你的密钥）
cp .env.example .env
#   编辑 .env 填入 FEISHU_WEBHOOK / FEISHU_SECRET

# 3. 直接运行（需先设置环境变量，或见下文 Docker 方式）
#    Windows PowerShell:
$env:FEISHU_WEBHOOK="https://open.feishu.cn/open-apis/bot/v2/hook/your-token"
$env:FEISHU_SECRET="your-secret"
python main.py

#    Linux/macOS:
export FEISHU_WEBHOOK="https://open.feishu.cn/open-apis/bot/v2/hook/your-token"
export FEISHU_SECRET="your-secret"
python main.py
```

### Docker 部署（推荐用于云服务器）

详见 [DEPLOY.md](DEPLOY.md)。核心三步：

```bash
# 服务器上
git clone https://gitee.com/perbright/movie-movie.git
cd movie-movie
cp .env.example .env && vi .env     # 填入飞书密钥
docker compose up -d --build
docker logs -f movie-movie           # 查看日志
```

> ⚠️ 国内服务器若构建时报 `python:3.12-slim: not found`，是 Docker Hub 被墙。Dockerfile 已默认用华为云镜像源；如仍失败，按 [DEPLOY.md 第5节](DEPLOY.md#5-常见问题) 配置镜像加速器或切换 FROM 源。

## 命令行参数

```bash
python main.py [选项]

  --cinema ID         影院 ID（默认 37534，MOViE MOViE 前滩太古里店）
  --poi POI           poi 参数（默认 1153113439）
  --movie NAME        目标影片名（默认「奥德赛」）
  --interval N        抓取间隔秒数（默认 10）
  --once              只抓一次后退出（测试用）
  --no-notify         关闭 Windows 桌面通知
  --feishu-webhook URL    飞书 Webhook 地址（或环境变量 FEISHU_WEBHOOK）
  --feishu-secret SECRET  飞书签名密钥（或环境变量 FEISHU_SECRET）
  --feishu-at-all     飞书推送时 @所有人
  --no-feishu         临时关闭飞书推送
  --brief-interval N  整点简报间隔秒数（默认 3600，环境变量 BRIEF_INTERVAL）
  --no-brief          关闭整点简报
```

## 配置说明

飞书配置优先级：**命令行参数 > 环境变量 > 默认值**。Docker 部署时在 `.env` 文件配置，见 [.env.example](.env.example)。

| 环境变量 | 说明 | 示例 |
|---------|------|------|
| `FEISHU_WEBHOOK` | 飞书自定义机器人 Webhook 地址 | `https://open.feishu.cn/open-apis/bot/v2/hook/xxx` |
| `FEISHU_SECRET` | 签名校验密钥（开启签名校验时填） | `LLB7dG...` |
| `FEISHU_AT_ALL` | 是否 @所有人（1/0） | `1` |
| `BRIEF_INTERVAL` | 整点简报间隔秒数（0=关闭，默认 3600） | `1800` |
| `LOG_RETENTION_DAYS` | 排片日志保留天数（启动时清理旧文件，0=不清理） | `30` |
| `LOG_RISK_MAX_BYTES` | risk.log 单文件大小上限，超限轮转（默认 5MB） | `5242880` |

### 获取飞书 Webhook

1. 打开飞书群 → **设置** → **群机器人** → **添加机器人** → **自定义机器人**
2. 安全设置可选「签名校验」（则需记录密钥）或「自定义关键词」（填"奥德赛"等）
3. 复制生成的 Webhook 地址填入 `.env`

> ⚠️ `.env` 含密钥，已在 `.gitignore` 中排除，**切勿提交到仓库**。

## 风控机制

猫眼对高频访问有反爬限制，本程序做了多层防护：

| 风控信号 | 表现 | 处理 |
|---------|------|------|
| HTTP 403 | 直接拒绝访问 | 记录 `logs/risk.log` + 退避重试 |
| 非 JSON 响应 | 返回验证码/滑块页 | 同上 |
| 缺 showData 字段 | 正常 JSON 但被静默拦截 | 同上 |

- **退避策略**：单次请求内重试 2 次（退避递增）；连续风控时主循环指数退避（60s → 120s → …，上限 10 分钟）
- **随机抖动**：抓取间隔加 ±5 秒随机抖动，避免固定节奏被识别
- **风控日志**：所有风控事件写入 `logs/risk.log`，含时间、类型、状态码、响应片段，便于排查

## 日志

| 文件 | 内容 | 限制机制 |
|------|------|---------|
| `logs/maoyan_YYYYMMDD.jsonl` | 每轮排片快照（日期/场次/变更摘要），按天分文件 | 启动时清理超过 `LOG_RETENTION_DAYS` 天的旧文件（默认 30 天） |
| `logs/risk.log` | 风控事件记录 | 单文件超 `LOG_RISK_MAX_BYTES`（默认 5MB）自动轮转为 `risk.log.1` |
| Docker stdout | `docker logs` 输出 | docker-compose 限制 10MB×3 文件轮转（最多 30MB） |

三层限制确保长期运行不会撑满磁盘。相关配置见 [.env.example](.env.example)。

## 项目结构

```
movie-movie/
├── main.py              # 主程序
├── requirements.txt     # Python 依赖
├── Dockerfile           # Docker 镜像
├── docker-compose.yml   # 编排配置
├── .env.example         # 飞书配置模板（公开）
├── .env                 # 真实密钥（gitignore，不入库）
├── .gitignore
├── .dockerignore
├── DEPLOY.md            # 服务器部署文档
└── README.md
```

## 技术说明

- **数据源**：猫眼移动端接口 `m.maoyan.com/ajax/cinemaDetail`（PC 端有 403 反爬，移动端可用）
- **价格字段**：猫眼价格经字体加密（stonefont），难以稳定解密，故本工具聚焦"日期 + 场次时间/厅/制式/语言"
- **变化检测**：用场次唯一号 `seqNo` 集合对比前后两轮，精准识别新增/下架

## License

见 [LICENSE](LICENSE)。
