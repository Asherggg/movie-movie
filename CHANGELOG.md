# 版本修改记录

## v1.2.0 (2026-08-14)

### 新增
- **通知制式过滤**：`targets.json` 每个目标新增可选字段 `notify_tp`，仅列表中的制式（如 `["IMAX2D"]`）的新增场次才触发飞书推送和桌面通知；不填或 `[]` 表示全部推送（向后兼容）

### 修改
- 通知逻辑从硬编码 `IMAX2D` 改为读取 `target.notify_tp` 配置

---

## v1.1.0 (2026-08-7)

### 新增
- **多影院 + 多影片支持**：通过 `targets.json` 配置文件定义多个监控目标（城市+影院+影片），每个目标独立维护状态
- 命令行参数 `--config` 指定配置文件路径
- `CITY_MAP` 城市名→cityId 映射表（40+ 城市）
- 影院名模糊匹配解析（通过 `cinemaList` API 分页搜索）
- 通知/日志添加来源标注（城市·影院）

### 修改
- 所有全局参数统一收敛到 `.env`（`INTERVAL`、`JITTER`、`BRIEF_INTERVAL`、`LOG_RETENTION_DAYS`、`LOG_RISK_MAX_BYTES`）
- `targets.json` 不再包含 `interval`/`brief_interval`/`log_retention_days`
- 配置优先级：CLI 参数 > `.env` > 代码默认值
- `_load_dotenv()` 改用 `__file__` 绝对路径，不依赖 CWD
- 抓取间隔精确控制：`sleep = max(0, interval - elapsed + jitter)`

### 修复
- `INTERVAL < 10` 时被 `max(10, ...)` 强制拉高的问题
- `.env` 不在 CWD 时加载失败的问题

---

## v1.0.0 (2026-08-7)

### 新增
- 猫眼移动端 API 排片抓取（`m.maoyan.com/ajax/cinemaDetail`）
- 观影日期 + 场次信息提取（时间/厅/制式/语言）
- 新增场次检测（基于 `seqNo` 集合对比）
- 飞书自定义机器人推送（签名校验 + @所有人）
- Windows 桌面通知（winotify）
- 整点排片简报（飞书卡片）
- 风控检测：403 / 非JSON / 缺showData，含指数退避（60s→600s）
- 三层日志：排片快照 jsonl（按天分文件）、risk.log（按大小轮转）、过期日志自动清理
- Docker 部署支持（Dockerfile + docker-compose.yml）
- `.env` 零依赖加载
- 命令行参数（`--once`、`--interval`、`--no-notify`、`--no-feishu` 等）