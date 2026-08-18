# 猫眼排片监控

> 通过 `targets.json` 配置多个监控目标（**城市 + 影院 + 影片**），定时抓取猫眼排片，监控新增场次，触发时推送 **飞书群聊通知** + **Windows 桌面通知**，并按周期发送排片简报。支持 Docker 一键部署到轻量云服务器。

## 功能特性

- 🎬 **多目标监控**：一份配置同时监控多个影院的多部影片，各自独立检测
- 🔍 **影院自动定位**：配置填城市+影院名，程序自动通过猫眼接口解析 cinemaId
- 📨 **飞书群聊提醒**：新增场次实时告警 + 每小时排片简报（支持 @所有人、签名校验、多机器人）
- 🔔 **桌面通知**：Windows 下弹 Toast 通知（服务器端自动降级，仅靠飞书）
- 🛡️ **风控检测**：自动识别 403 / 验证码页 / 静默拦截等风控信号，输出日志并指数退避
- 📝 **日志持久化**：按天+影院记录排片快照（JSONL）+ 独立风控日志，自动清理过期
- 🐳 **Docker 部署**：一键容器化，开机自启、日志卷持久化

## 快速开始

### 1. 配置监控目标

复制配置模板并编辑：

```bash
cp targets.json.example targets.json
vi targets.json
```

```json
{
  "targets": [
    {
      "city": "上海",
      "cinema": "MOViE MOViE",
      "movie": "奥德赛",
      "notify_tp": ["IMAX2D"],
      "bot": "default"
    },
    {
      "city": "北京",
      "cinema": "CGV影城（合生汇店）",
      "movie": "奥德赛",
      "bot": ["default", "imax"]
    }
  ]
}
```

- `city`：城市中文名（见内置映射）或直接填 cityId 数字
- `cinema`：影院名（支持模糊匹配，如填"MOViE MOViE"即可匹配全称）
- `movie`：影片名（精确匹配）
- `notify_tp`（可选）：仅列表中的制式（如 `["IMAX2D"]`）的新增场次才推送；不填/`[]` = 全部推送
- `bot`（可选）：引用 `bots.json` 中的机器人名，字符串或数组；不填默认用 `default`

### 2. 配置飞书通知

```bash
cp bots.json.example bots.json
vi bots.json    # 填入各机器人的 webhook / secret
```

### 3. 运行

```bash
pip install -r requirements.txt
python main.py
```

> 不配置 targets.json 时，回退到单目标 CLI 模式（`--cinema 37534 --movie 奥德赛`），向后兼容。

### Docker 部署（推荐用于云服务器）

详见 [DEPLOY.md](DEPLOY.md)。核心三步：

```bash
# 服务器上
git clone https://gitee.com/perbright/movie-movie.git
cd movie-movie
cp .env.example .env && vi .env             # 运行参数（抓取间隔等）
cp bots.json.example bots.json && vi bots.json       # 飞书机器人
cp targets.json.example targets.json && vi targets.json  # 配置监控目标
docker compose up -d --build
docker logs -f movie-movie                   # 查看日志
```

> ⚠️ 国内服务器若构建时报 `python:3.12-slim: not found`，是 Docker Hub 被墙。按 [DEPLOY.md 第5节](DEPLOY.md#5-常见问题) 配置镜像加速器或手动拉取镜像。

## 命令行参数

```bash
python main.py [选项]

  --config FILE       多目标配置文件（默认自动检测 main.py 同目录 targets.json）
  --cinema ID         影院 ID（单目标模式，默认 37534）
  --poi POI           poi 参数（单目标模式）
  --movie NAME        目标影片名（单目标模式，默认「奥德赛」）
  --interval N        抓取间隔秒数（默认 10）
  --once              只抓一次后退出（测试用）
  --no-notify         关闭 Windows 桌面通知
  --feishu-webhook URL    飞书 Webhook 地址（单目标模式临时指定，覆盖 bots.json）
  --feishu-secret SECRET  飞书签名密钥（单目标模式临时指定）
  --feishu-at-all     飞书推送时 @所有人
  --no-feishu         临时关闭飞书推送
  --brief-interval N  整点简报间隔秒数（默认 3600，环境变量 BRIEF_INTERVAL）
  --no-brief          关闭整点简报
```

## 配置说明

**运行参数**（抓取间隔、简报周期等）放在 `.env`，见 [.env.example](.env.example)。**飞书机器人**放在 `bots.json`，见 [bots.json.example](bots.json.example)。

| 环境变量 | 说明 | 示例 |
|---------|------|------|
| `INTERVAL` | 抓取间隔秒数（默认 10） | `5` |
| `JITTER` | 间隔随机抖动 ±秒（0=精确，>0=反风控） | `0` |
| `BRIEF_INTERVAL` | 整点简报间隔秒数（0=关闭，默认 3600） | `1800` |
| `LOG_RETENTION_DAYS` | 排片日志保留天数（启动时清理旧文件，0=不清理） | `30` |
| `LOG_RISK_MAX_BYTES` | risk.log 单文件大小上限，超限轮转（默认 5MB） | `5242880` |

### 飞书机器人配置（bots.json）

每个机器人一个条目，`targets.json` 通过 `bot` 字段按名字引用：

```json
{
  "default": { "webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/xxx", "secret": "", "at_all": false },
  "imax":    { "webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/yyy", "secret": "", "at_all": true }
}
```

### 获取飞书 Webhook

1. 打开飞书群 → **设置** → **群机器人** → **添加机器人** → **自定义机器人**
2. 安全设置可选「签名校验」（则需记录密钥）或「自定义关键词」（填"奥德赛"等）
3. 复制生成的 Webhook 地址填入 `bots.json`

> ⚠️ `bots.json` 含密钥，已在 `.gitignore` 中排除，**切勿提交到仓库**。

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
| `logs/maoyan_{cinemaId}_YYYYMMDD.jsonl` | 每轮排片快照（按影院+天分文件） | 启动时清理超过 `LOG_RETENTION_DAYS` 天的旧文件（默认 30 天） |
| `logs/risk.log` | 风控事件记录 | 单文件超 `LOG_RISK_MAX_BYTES`（默认 5MB）自动轮转为 `risk.log.1` |
| Docker stdout | `docker logs` 输出 | docker-compose 限制单文件 10MB |

三层限制确保长期运行不会撑满磁盘。相关配置见 [.env.example](.env.example)。

## 项目结构

```
movie-movie/
├── main.py              # 主程序（多目标监控）
├── targets.json.example # 多目标配置模板（公开）
├── targets.json         # 真实监控目标（gitignore，不入库）
├── bots.json.example    # 飞书机器人配置模板（公开）
├── bots.json            # 真实机器人密钥（gitignore，不入库）
├── requirements.txt     # Python 依赖
├── Dockerfile           # Docker 镜像
├── docker-compose.yml   # 编排配置
├── .env.example         # 运行参数模板（公开）
├── .env                 # 真实运行参数（gitignore，不入库）
├── .gitignore
├── .dockerignore
├── DEPLOY.md            # 服务器部署文档
├── CHANGELOG.md         # 版本修改记录
└── README.md
```

## 技术说明

- **数据源**：猫眼移动端接口
  - `m.maoyan.com/ajax/cinemaList` 按"城市+影院名"解析 cinemaId
  - `m.maoyan.com/ajax/cinemaDetail` 按 cinemaId 查排片
  - （PC 端 www.maoyan.com 有 403 反爬，移动端可用）
- **城市映射**：内置约 50 个常用城市的 cityId 映射；未收录城市可在配置中直接填 cityId 数字
- **影院匹配**：影院名采用包含匹配，匹配多个时取第一个并警告；也可在配置直接填 `cinema_id` 跳过解析
- **价格字段**：猫眼价格经字体加密（stonefont），难以稳定解密，故本工具聚焦"日期 + 场次时间/厅/制式/语言"
- **变化检测**：用场次唯一号 `seqNo` 集合对比前后两轮，精准识别新增/下架

## License

见 [LICENSE](LICENSE)。
