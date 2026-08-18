# -*- coding: utf-8 -*-
"""
猫眼排片监控爬虫（多影院 + 多影片）
================================================================
功能     : 通过 targets.json 配置多个监控目标（城市+影院+影片），定时抓取
           排片，提取观影日期与场次；检测新增场次时推送飞书告警，并按周期
           发送排片简报。也支持单目标命令行模式（向后兼容）。
数据源   : 猫眼移动端接口
           - m.maoyan.com/ajax/cinemaList  按城市+影院名解析 cinemaId
           - m.maoyan.com/ajax/cinemaDetail 按 cinemaId 查排片
           （PC 端 www.maoyan.com 有 403 反爬，移动端接口可用）
依赖     : requests   (pip install requests)

说明     : 价格字段 sellPr 为猫眼字体加密(stonefont)，难以稳定解密，故本工具
           聚焦「观影日期 + 场次时间/厅/制式/语言」，不显示价格。
用法     :
    python main.py                         # 读 targets.json 多目标监控
    python main.py --config my.json        # 指定配置文件
    python main.py --once                  # 只抓一次（测试用）
    python main.py --movie 奥德赛 --cinema 37534   # 单目标命令行模式
"""

import argparse
import json
import os
import random
import sys
import time
from datetime import datetime


def _load_dotenv(path=None):
    """零依赖加载 .env 文件，注入 os.environ。忽略注释和空行。

    默认查找 main.py 所在目录下的 .env（不依赖 CWD）。"""
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, _, v = line.partition("=")
                    k, v = k.strip(), v.strip()
                    if k and v and k not in os.environ:
                        os.environ[k] = v
    except FileNotFoundError:
        pass   # .env 不存在时静默跳过，依赖自带默认值

try:
    import requests
except ImportError:
    print("缺少依赖 requests，请先安装:  pip install requests")
    sys.exit(1)

_load_dotenv()   # 启动时加载 .env，注入 os.environ（Docker 下 env_file 也会设置）

# Windows 终端默认 GBK 编码，无法输出 emoji/部分中文，强制重配为 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Windows 系统通知（Toast）。winotify 为纯 Python、无额外依赖，Win10/11 可用。
try:
    from winotify import Notification, audio
    _HAS_WINOTIFY = True
except ImportError:
    _HAS_WINOTIFY = False


# ============== 默认配置（可被命令行参数 / .env 覆盖） ==============
CINEMA_ID  = "37534"
POI        = "1153113439"
MOVIE_NAME = "奥德赛"
TIMEOUT    = 15        # 单次请求超时（秒）
RETRY      = 2         # 失败重试次数
API_URL    = "https://m.maoyan.com/ajax/cinemaDetail"
LOG_DIR    = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
BEEP_ON_NEW = True     # 发现新增场次时弹系统通知（--no-notify 可关闭）

# 以下参数来自 .env 环境变量，命令行 --interval / --brief-interval 可覆盖
INTERVAL          = int(os.environ.get("INTERVAL", "10"))
JITTER            = int(os.environ.get("JITTER", "0"))
BRIEF_INTERVAL    = int(os.environ.get("BRIEF_INTERVAL", "3600"))
LOG_RETENTION_DAYS = int(os.environ.get("LOG_RETENTION_DAYS", "30"))
LOG_RISK_MAX_BYTES  = int(os.environ.get("LOG_RISK_MAX_BYTES", str(5 * 1024 * 1024)))

# 飞书群聊提醒。配置放在 bots.json，每个 target 通过 bot 字段引用机器人名。
# CLI 单目标模式下可用 --feishu-webhook/--feishu-secret 临时覆盖。
BOTS_CONFIG = {}          # 启动时由 _load_bots() 填充
CLI_BOT = None            # CLI --feishu-webhook 传入的临时 bot（dict 或 None）
FEISHU_AT_ALL = False     # 废弃，保留兼容；由 bot.at_all 替代

# 运行时开关（由 main() 根据 CLI 参数设置）
_NO_BRIEF = False      # --no-brief 时为 True，关闭整点简报
# ==========================================================

# 猫眼城市名 -> cityId 映射（常用城市；未收录的可直接在 targets.json 填 cityId 数字）。
# cityId 来源于猫眼，长期稳定。
CITY_MAP = {
    "北京": 1, "上海": 10, "深圳": 30, "广州": 20, "杭州": 50,
    "天津": 40, "武汉": 57, "成都": 59, "重庆": 71, "南京": 55,
    "苏州": 64, "西安": 42, "长沙": 70, "沈阳": 43, "青岛": 60,
    "郑州": 131, "大连": 44, "东莞": 32, "宁波": 65, "厦门": 76,
    "福州": 73, "无锡": 63, "合肥": 58, "昆明": 85, "哈尔滨": 45,
    "济南": 53, "佛山": 33, "长春": 47, "温州": 66, "石家庄": 41,
    "南宁": 87, "南昌": 81, "贵阳": 86, "太原": 48, "乌鲁木齐": 95,
    "呼和浩特": 49, "兰州": 88, "银川": 93, "西宁": 89, "海口": 75,
    "三亚": 109, "拉萨": 96, "珠海": 84, "中山": 82, "保定": 127,
}

CINEMA_LIST_URL  = "https://m.maoyan.com/ajax/cinemaList"
# API_URL（cinemaDetail）已在下方 fetch 中使用，保持兼容
# 默认多目标配置文件：绝对路径，不依赖 CWD（与 _load_bots/_load_dotenv 一致）
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "targets.json")

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
      "Mobile/15E148 Safari/604.1")


def build_headers(cinema_id, poi=""):
    """构建请求头。poi 可选（多目标模式下影院解析时无 poi）。"""
    referer = (f"https://m.maoyan.com/cinema/{cinema_id}?poi={poi}"
               if poi else f"https://m.maoyan.com/cinema/{cinema_id}")
    return {
        "User-Agent": UA,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": referer,
        "X-Requested-With": "XMLHttpRequest",
    }


def fetch(session, cinema_id, poi=""):
    """抓取影院排片数据，返回解析后的 dict；失败重试 RETRY 次。

    poi 可选；多目标模式下影院由名称解析得到，仅传 cinemaId 即可。
    风控检测：猫眼被风控时通常返回 HTTP 403、空 showData、或 HTML 验证页。
    命中时打印风控日志并抛出异常，由调用方决定是否进入退避等待。
    """
    params = {"cinemaId": cinema_id, "movieId": 0}
    if poi:
        params["poi"] = poi
    headers = build_headers(cinema_id, poi)
    last_err = None
    for attempt in range(1, RETRY + 2):
        try:
            resp = session.get(API_URL, params=params, headers=headers,
                               timeout=TIMEOUT)
            # --- 风控信号1：HTTP 403 / 其它非 2xx ---
            if resp.status_code == 403:
                msg = (f"[风控] 猫眼返回 403 Forbidden - 疑似触发访问频率限制。"
                       f"当前状态码={resp.status_code}")
                print(msg)
                _log_risk("403_forbidden", resp.status_code, resp.text[:300])
                last_err = RuntimeError(msg)
            elif resp.status_code >= 400:
                msg = f"[风控] HTTP 异常: {resp.status_code}"
                print(msg)
                _log_risk("http_error", resp.status_code, resp.text[:300])
                last_err = RuntimeError(msg)
            else:
                # --- 解析 JSON ---
                try:
                    data = resp.json()
                except ValueError:
                    # --- 风控信号2：返回 HTML 验证页而非 JSON ---
                    msg = "[风控] 返回内容非 JSON（疑似验证码/滑块页）"
                    print(msg)
                    _log_risk("non_json", resp.status_code, resp.text[:300])
                    last_err = RuntimeError(msg)
                else:
                    # --- 风控信号3：JSON 正常但缺 showData（被静默拦截）---
                    if "showData" not in data:
                        msg = f"[风控] 响应缺少 showData 字段（疑似被静默拦截）: {str(data)[:200]}"
                        print(msg)
                        _log_risk("missing_showdata", resp.status_code,
                                  json.dumps(data, ensure_ascii=False)[:300])
                        last_err = RuntimeError(msg)
                    else:
                        return data
            # 命中风控或异常，退避后重试
            if attempt <= RETRY:
                backoff = 3 * attempt       # 命中风控后等更久一点
                print(f"  → 退避 {backoff}s 后重试（第 {attempt}/{RETRY} 次）")
                time.sleep(backoff)
        except requests.RequestException as e:
            # 网络层异常（超时/连接错误），不算风控
            last_err = e
            if attempt <= RETRY:
                time.sleep(2 * attempt)
    raise last_err


def resolve_city_id(city):
    """城市名 -> cityId。city 已是数字则直接返回；名称查 CITY_MAP，未命中返回 None。"""
    if isinstance(city, int):
        return city
    s = str(city).strip()
    if s.isdigit():
        return int(s)
    return CITY_MAP.get(s)


def resolve_cinema_id(session, city_id, cinema_name):
    """通过城市影院列表接口分页查找匹配影院名，返回 (cinemaId, 完整影院名)。

    影院名采用包含匹配（cinema_name 是 cinema 实际名称的子串即命中）。
    匹配到多个时取第一个并警告；查不到返回 (None, None)。
    """
    matched = []
    for offset in range(0, 1000, 20):   # 最多翻 50 页 = 1000 家
        try:
            params = {
                "day": datetime.now().strftime("%Y-%m-%d"),
                "offset": offset, "limit": 20,
                "districtId": -1, "lineId": -1, "hallType": -1,
                "brandId": -1, "serviceId": -1, "areaId": -1,
                "stationId": -1, "item": "", "updateShowDay": "true",
                "reqId": 0, "cityId": city_id,
            }
            resp = session.get(CINEMA_LIST_URL, params=params,
                               headers={"User-Agent": UA,
                                        "Referer": "https://m.maoyan.com/cinemas",
                                        "X-Requested-With": "XMLHttpRequest"},
                               timeout=TIMEOUT)
            data = resp.json()
        except Exception:
            break
        cinemas = data.get("cinemas", [])
        if not cinemas:
            break
        for c in cinemas:
            if cinema_name in c.get("nm", ""):
                matched.append((c["id"], c["nm"]))
        if not data.get("paging", {}).get("hasMore"):
            break
        time.sleep(0.3)   # 翻页间短暂停顿，避免过快
    if not matched:
        return None, None
    if len(matched) > 1:
        print(f"  ⚠️  影院名「{cinema_name}」匹配到 {len(matched)} 家，"
              f"取第一个：{matched[0][1]}（其余：{[m[1] for m in matched[1:3]]}）")
    return matched[0]


def load_config(path):
    """加载 targets.json 多目标配置。返回 dict，至少含 targets 列表。"""
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    targets = cfg.get("targets", [])
    if not isinstance(targets, list) or not targets:
        raise ValueError(f"配置文件 {path} 中 targets 为空或格式错误")
    return cfg


def _load_bots(path=None):
    """加载 bots.json 飞书机器人配置。返回 {bot_name: {webhook, secret, at_all}}。

    文件不存在时返回空 dict（飞书推送全部静默跳过）。
    CLI 模式下若文件不存在，依赖 _resolve_bot 回退到 CLI_BOT。
    """
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bots.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    # 过滤掉以 _ 开头的注释字段，其余每个 key 就是一个 bot
    bots = {}
    for k, v in cfg.items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and v.get("webhook"):
            bots[k] = {
                "webhook": v.get("webhook", ""),
                "secret":  v.get("secret", ""),
                "at_all":  v.get("at_all", False),
            }
    return bots


def _resolve_bot(target):
    """根据 target.bot_name 从 BOTS_CONFIG 查找机器人配置。

    bot_name 可以是字符串或列表；返回 bot dict 列表（可能为空）。
    若未找到任何 bot，回退到 CLI 临时 bot。"""
    bot_names = target.bot_name
    if isinstance(bot_names, str):
        bot_names = [bot_names]
    if not bot_names:
        bot_names = ["default"]
    bots = []
    for name in bot_names:
        bot = BOTS_CONFIG.get(name)
        if bot and bot.get("webhook"):
            bots.append(bot)
    if not bots and CLI_BOT and CLI_BOT.get("webhook"):
        bots.append(CLI_BOT)
    return bots


def _log_risk(kind, status_code, snippet):
    """将风控事件写入 logs/risk.log，单文件超过阈值则轮转（保留1个 .1 备份）。"""
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, "risk.log")
    line = (f"[{datetime.now():%Y-%m-%d %H:%M:%S}] kind={kind} "
            f"status={status_code} snippet={snippet!r}\n")
    try:
        # 写入前检查大小，超限则轮转：risk.log -> risk.log.1
        try:
            if os.path.getsize(path) >= LOG_RISK_MAX_BYTES:
                os.replace(path, path + ".1")
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def extract_movie(data, name):
    """从 showData.movies 中按名称找到目标影片。返回 (movie_dict, cinema_name)。"""
    cinema_name = data.get("cinemaData", {}).get("nm", "未知影院")
    for m in data.get("showData", {}).get("movies", []):
        if m.get("nm") == name:
            return m, cinema_name
    return None, cinema_name


def parse_shows(movie):
    """
    解析影片排片。
    返回:
        dates  : [{showDate, dateShow, sessions:[{tm,lang,tp,hall,seq}]}]  按日期升序
        seq_set: 所有场次 seqNo 的集合（用于变化检测）
    """
    dates = []
    seq_set = set()
    for s in movie.get("shows", []):
        sessions = []
        for p in s.get("plist", []):
            sess = {
                "tm":   p.get("tm", ""),
                "lang": p.get("lang", ""),
                "tp":   p.get("tp", ""),
                "hall": p.get("th", ""),
                "seq":  p.get("seqNo", ""),
            }
            sessions.append(sess)
            if sess["seq"]:
                seq_set.add(sess["seq"])
        dates.append({
            "showDate": s.get("showDate", ""),
            "dateShow": s.get("dateShow", ""),
            "sessions": sessions,
        })
    dates.sort(key=lambda x: x["showDate"])
    return dates, seq_set


def diff(prev_dates, prev_seq, curr_dates, curr_seq):
    """对比上一轮，返回变化信息。"""
    prev_date_set = {d["showDate"] for d in prev_dates}
    curr_date_set = {d["showDate"] for d in curr_dates}
    return {
        "new_dates": sorted(curr_date_set - prev_date_set),
        "new_seq":   curr_seq - prev_seq,
        "gone_seq":  prev_seq - curr_seq,
    }


def render(movie, cinema_name, dates, changes, is_initial, elapsed, location=""):
    """生成终端输出文本。location 为「城市·影院简称」用于多目标区分。"""
    loc_tag = f"  [{location}]" if location else ""
    L = ["=" * 66]
    L.append(f"[{datetime.now():%Y-%m-%d %H:%M:%S}]  影院: {cinema_name}{loc_tag}")
    L.append(f"影片: {movie.get('nm')}  (id={movie.get('id')})  "
             f"抓取耗时: {elapsed:.2f}s")
    date_str = "  /  ".join(d["showDate"] for d in dates) if dates else "无排片"
    L.append(f"📺 观影日期（{len(dates)} 个）: {date_str}")
    L.append("")
    for d in dates:
        label = d["dateShow"] or d["showDate"]
        if not d["sessions"]:
            L.append(f"  ▸ {label}   (暂无场次)")
            continue
        L.append(f"  ▸ {label}   ({len(d['sessions'])} 场)")
        for s in d["sessions"]:
            new_flag = "  ★新增" if (not is_initial and s["seq"] in changes["new_seq"]) else ""
            L.append(f"      {s['tm']:<6} {s['tp']:<8} {s['lang']:<4} {s['hall']}{new_flag}")
    # 变更摘要
    if is_initial:
        L.append("")
        L.append("ℹ️ 首次抓取，以上为当前排片基线。")
    else:
        if changes["new_dates"]:
            L.append("")
            L.append("🔔 新增日期: " + "  /  ".join(changes["new_dates"]))
        if changes["new_seq"]:
            L.append(f"🔔 新增场次: {len(changes['new_seq'])} 场")
        if changes["gone_seq"]:
            L.append(f"⚠️  已下架/售罄场次: {len(changes['gone_seq'])} 场")
        if not (changes["new_dates"] or changes["new_seq"] or changes["gone_seq"]):
            L.append("变更: 无")
    L.append("=" * 66)
    return "\n".join(L)


def write_log(movie, cinema_name, dates, changes, cinema_id=""):
    """写入日志（jsonl，按天分文件）。多目标时文件名含 cinema_id 以区分。"""
    os.makedirs(LOG_DIR, exist_ok=True)
    suffix = f"_{cinema_id}" if cinema_id else ""
    path = os.path.join(LOG_DIR, f"maoyan{suffix}_{datetime.now():%Y%m%d}.jsonl")
    record = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "cinema": cinema_name,
        "cinemaId": cinema_id,
        "movie": movie.get("nm"),
        "movieId": movie.get("id"),
        "dates": [d["showDate"] for d in dates],
        "dateCount": len(dates),
        "sessions": [{"date": d["showDate"], **s}
                     for d in dates for s in d["sessions"]],
        "changes": {
            "new_dates": changes["new_dates"],
            "new_seq_count": len(changes["new_seq"]),
            "gone_seq_count": len(changes["gone_seq"]),
        },
    }
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def cleanup_old_logs():
    """启动时清理 logs/ 下超过 LOG_RETENTION_DAYS 天的排片快照 jsonl 文件。

    文件名格式：maoyan_YYYYMMDD.jsonl 或 maoyan_{cinemaId}_YYYYMMDD.jsonl。
    risk.log 由 _log_risk 按大小轮转，此处不处理。
    """
    if LOG_RETENTION_DAYS <= 0:
        return  # <=0 表示不清理
    import glob
    cutoff = time.time() - LOG_RETENTION_DAYS * 86400
    removed = 0
    # 匹配 maoyan_*.jsonl（单目标）与 maoyan_{id}_*.jsonl（多目标）
    patterns = ["maoyan_*.jsonl", "maoyan_*_*.jsonl"]
    seen = set()
    for pat in patterns:
        for f in glob.glob(os.path.join(LOG_DIR, pat)):
            if f in seen:
                continue
            seen.add(f)
            try:
                if os.path.getmtime(f) < cutoff:
                    os.remove(f)
                    removed += 1
            except OSError:
                pass
    if removed:
        print(f"  🧹 已清理 {removed} 个超过 {LOG_RETENTION_DAYS} 天的旧日志文件")


def notify(title, body):
    """弹 Windows 系统通知（Toast）。winotify 缺失时回退到控制台响铃。"""
    if not BEEP_ON_NEW:
        return
    if _HAS_WINOTIFY:
        try:
            toast = Notification(
                app_id="猫眼排片监控",
                title=title,
                msg=body,
                duration="short",
            )
            toast.set_audio(audio.Default, loop=False)
            toast.show()
            return
        except Exception as e:
            print(f"  (系统通知发送失败，回退响铃: {e})")
    # 后备：仅在 Windows 终端响铃（服务器无桌面，响铃无意义，靠飞书通知）
    if sys.platform.startswith("win"):
        sys.stdout.write("\a")
        sys.stdout.flush()


def _feishu_sign(timestamp, secret):
    """飞书自定义机器人签名校验：HMAC-SHA256(timestamp + '\\n' + secret) 再 base64。"""
    import hmac
    import hashlib
    import base64
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"),
                         digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def _feishu_post(payload, bot):
    """发送飞书卡片，处理签名与响应校验。返回是否成功。

    bot 为 _resolve_bot() 返回的 dict，含 webhook, secret, at_all。"""
    if not bot or not bot.get("webhook"):
        return False
    if bot.get("secret"):
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = _feishu_sign(ts, bot["secret"])
    try:
        resp = requests.post(bot["webhook"], json=payload, timeout=10,
                             headers={"Content-Type": "application/json"})
        try:
            rj = resp.json()
        except Exception:
            rj = {}
        ok = (rj.get("StatusCode", 1) == 0) or (rj.get("code", 1) == 0)
        if not ok:
            print(f"  (飞书推送失败: {rj})")
            return False
        print("  ✓ 已推送飞书群聊")
        return True
    except Exception as e:
        print(f"  (飞书推送异常: {e})")
        return False


def send_feishu(movie_name, cinema_name, changes, dates, bots, location=""):
    """新增场次告警卡片。bots 为列表；失败不中断监控。"""
    if not bots:
        return False
    loc_tag = f"（{location}）" if location else ""
    # 构建公共内容（各机器人一致，仅 @所有人 前缀随机器人不同）
    lines = [f"**影院**：{cinema_name}{loc_tag}", f"**影片**：{movie_name}"]
    if changes["new_dates"]:
        lines.append(f"**新增日期**：{'、'.join(changes['new_dates'])}")
    if changes["new_seq"]:
        sess_lines = []
        for d in dates:
            for s in d["sessions"]:
                if s["seq"] in changes["new_seq"]:
                    sess_lines.append(
                        f"• {d['showDate'][5:]} {s['tm']}　{s['tp']}　{s['hall']}")
                    if len(sess_lines) >= 8:
                        break
            if len(sess_lines) >= 8:
                break
        more = ("" if len(changes["new_seq"]) <= len(sess_lines)
                else f"\n（共 {len(changes['new_seq'])} 场，仅展示前 {len(sess_lines)} 场）")
        lines.append("**新增场次**：")
        lines.append("\n".join(sess_lines) + more)
    content = "\n".join(lines)

    results = []
    for bot in bots:
        if not bot.get("webhook"):
            continue
        if bot.get("at_all"):
            bot_content = '<at user_id="all">所有人</at>\n' + content
        else:
            bot_content = content
        payload = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True, "enable_forward": True},
                "header": {
                    "title": {"tag": "plain_text",
                              "content": f"🔔「{movie_name}」有新排片！"},
                    "template": "orange",
                },
                "elements": [
                    {"tag": "div", "text": {"tag": "lark_md", "content": bot_content}},
                ],
            },
        }
        results.append(_feishu_post(payload, bot))
    return any(results)


def send_brief(movie_name, cinema_name, dates, bots, location=""):
    """整点简报卡片：发送当前完整排片快照。bots 为列表；为空时跳过。"""
    if not bots:
        return False
    loc_tag = f"（{location}）" if location else ""
    total = sum(len(d["sessions"]) for d in dates)
    lines = [f"**影院**：{cinema_name}{loc_tag}", f"**影片**：{movie_name}",
             f"**观影日期**：{len(dates)} 个　**总场次**：{total} 场",
             f"**更新时间**：{datetime.now():%Y-%m-%d %H:%M}"]
    if not dates:
        lines.append("（暂无排片）")
    else:
        lines.append("")
        for d in dates:
            label = d["dateShow"] or d["showDate"]
            if not d["sessions"]:
                lines.append(f"▸ {label}（暂无场次）")
                continue
            times = "、".join(s["tm"] for s in d["sessions"])
            lines.append(f"▸ {label}（{len(d['sessions'])}场）：{times}")
    content = "\n".join(lines)

    results = []
    for bot in bots:
        if not bot.get("webhook"):
            continue
        payload = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True, "enable_forward": True},
                "header": {
                    "title": {"tag": "plain_text",
                              "content": f"📋「{movie_name}」排片简报"},
                    "template": "blue",
                },
                "elements": [
                    {"tag": "div", "text": {"tag": "lark_md", "content": content}},
                ],
            },
        }
        results.append(_feishu_post(payload, bot))
    return any(results)


class Target:
    """一个监控目标的状态。多目标模式下每个目标独立维护。"""
    def __init__(self, city, cinema_name, movie_name, cinema_id="", poi="", notify_tp=None,
                 bot_name="default"):
        self.city = city                  # 城市名或 cityId（原始配置值）
        self.cinema_name_cfg = cinema_name  # 配置的影院名（用于解析/显示）
        self.movie_name = movie_name
        self.cinema_id = str(cinema_id) if cinema_id else ""
        self.poi = poi or ""
        self.cinema_name = ""             # 实际影院全名（抓取后填充）
        self.notify_tp = notify_tp        # 仅这些 tp 值触发推送；None/[] 表示全部推送
        self.bot_name = bot_name          # 引用 bots.json 中的机器人名
        # 运行时状态
        self.prev_dates = []
        self.prev_seq = set()
        self.is_initial = True
        self.last_brief_ts = 0.0

    @property
    def location(self):
        """用于通知/日志的来源标注：城市·影院简称。"""
        city = self.city if isinstance(self.city, str) else ""
        short = self.cinema_name or self.cinema_name_cfg
        if city and short:
            return f"{city}·{short}"
        return short or city

    @property
    def label(self):
        """终端显示用的简短标签。"""
        return f"{self.movie_name}@{self.cinema_name or self.cinema_name_cfg}"


def monitor_once(session, target):
    """对单个 target 执行一轮抓取。

    成功时更新 target.prev_dates / prev_seq / is_initial / cinema_name，
    返回 (是否成功, 是否触发简报)。
    """
    t0 = time.time()
    data = fetch(session, target.cinema_id, target.poi)
    elapsed = time.time() - t0
    movie, cinema_name = extract_movie(data, target.movie_name)
    target.cinema_name = cinema_name
    if movie is None:
        print(f"[{datetime.now():%H:%M:%S}] [{target.label}] 未找到影片"
              f"「{target.movie_name}」（可能尚未排片或已下映）  耗时 {elapsed:.2f}s")
        return False, False
    dates, seq_set = parse_shows(movie)
    changes = diff(target.prev_dates, target.prev_seq, dates, seq_set)

    # 过滤：按 target.notify_tp 筛选新增场次（None/[] = 全部推送）
    if target.notify_tp:
        notify_new_seq = {s["seq"] for d in dates for s in d["sessions"]
                          if s["seq"] in changes["new_seq"] and s["tp"] in target.notify_tp}
    else:
        notify_new_seq = changes["new_seq"]
    notify_changes = {
        "new_dates": changes["new_dates"],
        "new_seq":   notify_new_seq,
        "gone_seq":  changes["gone_seq"],
    }

    print(render(movie, cinema_name, dates, changes, target.is_initial, elapsed,
                 target.location))
    write_log(movie, cinema_name, dates, changes, target.cinema_id)
    bots = _resolve_bot(target)
    triggered = False
    if not target.is_initial and (notify_changes["new_dates"] or notify_changes["new_seq"]):
        # 构造桌面通知正文
        lines = []
        if notify_changes["new_dates"]:
            lines.append("新增日期: " + "、".join(notify_changes["new_dates"]))
        if notify_changes["new_seq"]:
            new_times = []
            for d in dates:
                for s in d["sessions"]:
                    if s["seq"] in notify_changes["new_seq"]:
                        new_times.append(f"{d['showDate'][5:]} {s['tm']}")
                        if len(new_times) >= 6:
                            break
                if len(new_times) >= 6:
                    break
            more = "" if len(notify_changes["new_seq"]) <= len(new_times) else f" 等{len(notify_changes['new_seq'])}场"
            lines.append("新增场次: " + "、".join(new_times) + more)
        title = f"🔔「{target.movie_name}」有新排片！"
        notify(title, "\n".join(lines))
        send_feishu(target.movie_name, cinema_name, notify_changes, dates, bots, target.location)
    # 更新状态
    target.prev_dates = dates
    target.prev_seq = seq_set
    target.is_initial = False
    # 简报判定
    if bots and not _NO_BRIEF and BRIEF_INTERVAL > 0:
        now_ts = time.time()
        if now_ts - target.last_brief_ts >= BRIEF_INTERVAL:
            triggered = True
    return True, triggered


def _init_targets(args, session):
    """根据 args 构建监控目标列表。

    优先级：--config 指定的 targets.json > 默认 targets.json（若存在）>
            CLI 单目标参数（--cinema/--movie，向后兼容）。
    targets.json 只定义监控目标；interval/brief_interval 等全局参数统一在 .env。
    返回 targets 列表。
    """
    config_path = args.config
    # 未显式指定 --config 时，若工作目录存在 targets.json 则自动使用
    if config_path is None and os.path.exists(CONFIG_FILE):
        config_path = CONFIG_FILE

    if config_path:
        cfg = load_config(config_path)
        targets = []
        for t in cfg.get("targets", []):
            city = t.get("city")
            cinema_name = t.get("cinema", "")
            movie_name = t.get("movie", "")
            cinema_id = t.get("cinema_id", "")
            poi = t.get("poi", "")
            notify_tp = t.get("notify_tp", None)
            bot_name = t.get("bot", "default")
            tgt = Target(city, cinema_name, movie_name, cinema_id, poi, notify_tp, bot_name)
            # 若无 cinema_id，则按城市+影院名解析
            if not tgt.cinema_id:
                city_id = resolve_city_id(city)
                if city_id is None:
                    print(f"  ✗ 跳过目标：城市「{city}」不在映射表，"
                          f"请在 targets.json 直接填 cityId 数字")
                    continue
                print(f"  解析影院：{city} / {cinema_name} ...")
                cid, full = resolve_cinema_id(session, city_id, cinema_name)
                if cid is None:
                    print(f"  ✗ 跳过目标：在城市「{city}」未找到影院「{cinema_name}」")
                    continue
                tgt.cinema_id = str(cid)
                tgt.cinema_name = full or cinema_name
                print(f"  ✓ 已定位：{full}（cinemaId={cid}）")
            else:
                print(f"  ✓ 使用配置 cinemaId={tgt.cinema_id}（{cinema_name}）")
            targets.append(tgt)
        return targets

    # 单目标 CLI 模式（向后兼容）
    tgt = Target("上海", "", args.movie, args.cinema, args.poi)
    tgt.cinema_name = f"cinemaId={args.cinema}"
    return [tgt]


def main(args):
    os.makedirs(LOG_DIR, exist_ok=True)
    cleanup_old_logs()              # 启动时清理过期日志
    session = requests.Session()

    # 加载飞书机器人配置
    global BOTS_CONFIG, CLI_BOT, BRIEF_INTERVAL, _NO_BRIEF
    BOTS_CONFIG = _load_bots()
    # CLI 覆盖：单目标模式下可用 --feishu-webhook/--feishu-secret 临时指定
    if args.feishu_webhook:
        CLI_BOT = {"webhook": args.feishu_webhook, "secret": args.feishu_secret or "",
                   "at_all": args.feishu_at_all}
    if args.no_feishu:
        BOTS_CONFIG = {}
        CLI_BOT = None
    if args.brief_interval is not None:
        BRIEF_INTERVAL = args.brief_interval
    if args.interval is not None:
        interval = args.interval
    else:
        interval = INTERVAL
    print("interval: {}".format(interval))

    if args.no_brief:
        _NO_BRIEF = True

    print("初始化监控目标...")
    targets = _init_targets(args, session)
    if not targets:
        print("✗ 没有有效的监控目标，退出。")
        return

    bot_count = len(BOTS_CONFIG)
    feishu_status = f"已启用（{bot_count} 个机器人）" if bot_count else "未配置"
    if CLI_BOT:
        feishu_status = "已启用（CLI 临时指定）"
    brief_status = f"每 {BRIEF_INTERVAL}s" if (bot_count and not _NO_BRIEF and BRIEF_INTERVAL > 0) else "关"

    print(f"\n开始监控，共 {len(targets)} 个目标")
    print(f"  抓取间隔: {interval}s（±{JITTER}s 抖动）  超时: {TIMEOUT}s  重试: {RETRY}")
    print(f"  日志目录: {LOG_DIR}")
    print(f"  系统通知: {'开' if BEEP_ON_NEW else '关'}    飞书推送: {feishu_status}")
    print(f"  整点简报: {brief_status}")
    for i, t in enumerate(targets, 1):
        bots = _resolve_bot(t)
        bot_label = f" → bot:{t.bot_name}" if bots else " (无推送)"
        print(f"  [{i}] {t.label}  (cinemaId={t.cinema_id}{bot_label})")
    print("-" * 66 + "\n")

    round_no = 0
    risk_streak = 0          # 连续风控失败计数，用于指数退避
    while True:
        round_no += 1
        t0 = time.time()     # 记录本轮起始时刻，用于精确间隔控制
        round_risk = False
        for target in targets:
            try:
                ok, brief_due = monitor_once(session, target)
                risk_streak = 0   # 任一目标成功即重置（保守起见按整体）
                if ok and brief_due:
                    print(f"[{datetime.now():%H:%M:%S}] 📋 [{target.label}] 发送整点简报...")
                    bots = _resolve_bot(target)
                    send_brief(target.movie_name, target.cinema_name,
                               target.prev_dates, bots, target.location)
                    target.last_brief_ts = time.time()
            except Exception as e:
                msg = str(e)
                if msg.startswith("[风控]"):
                    round_risk = True
                    print(f"[第{round_no}轮 {datetime.now():%H:%M:%S}] [{target.label}] {msg}")
                else:
                    print(f"[第{round_no}轮 {datetime.now():%H:%M:%S}] [{target.label}] 抓取失败: {e}")

        if args.once:
            break

        if round_risk:
            risk_streak += 1
            backoff = min(600, risk_streak * 60)
            print(f"  ⚠️  本轮触发风控，连续第 {risk_streak} 次，"
                  f"退避 {backoff}s 后再试（详见 logs/risk.log）")
            time.sleep(backoff)
        else:
            risk_streak = 0
            elapsed = time.time() - t0
            jitter = random.randint(-JITTER, JITTER)
            sleep_sec = max(0, interval - elapsed + jitter)
            time.sleep(sleep_sec)

    print("\n完成。")


def parse_args():
    p = argparse.ArgumentParser(description="猫眼排片监控爬虫（多影院+多影片）")
    p.add_argument("--config", default=None,
                   help="多目标配置文件 targets.json（默认自动检测当前目录）")
    # 单目标 CLI 模式（无 targets.json 时使用，向后兼容）
    p.add_argument("--cinema", default=CINEMA_ID, help=f"影院 ID（单目标模式，默认 {CINEMA_ID}）")
    p.add_argument("--poi", default=POI, help=f"poi 参数（单目标模式，默认 {POI}）")
    p.add_argument("--movie", default=MOVIE_NAME, help=f"目标影片名（单目标模式，默认「{MOVIE_NAME}」）")
    p.add_argument("--interval", type=int, default=None,
                   help=f"抓取间隔秒数（默认 {INTERVAL}）")
    p.add_argument("--once", action="store_true", help="只抓取一次后退出（测试用）")
    p.add_argument("--no-notify", action="store_true", help="关闭新增场次的系统通知")
    p.add_argument("--feishu-webhook", default=None,
                   help="飞书自定义机器人 Webhook 地址（或用环境变量 FEISHU_WEBHOOK）")
    p.add_argument("--feishu-secret", default=None,
                   help="飞书签名校验密钥（开启签名时使用，或环境变量 FEISHU_SECRET）")
    p.add_argument("--feishu-at-all", action="store_true", help="飞书推送时 @所有人")
    p.add_argument("--no-feishu", action="store_true", help="临时关闭飞书推送")
    p.add_argument("--brief-interval", type=int, default=None,
                   help=f"整点简报间隔秒数（默认 {BRIEF_INTERVAL}，即每小时一次）")
    p.add_argument("--no-brief", action="store_true", help="关闭整点简报")
    return p.parse_args()


if __name__ == "__main__":
    try:
        args = parse_args()
        if args.no_notify:
            BEEP_ON_NEW = False
        main(args)
    except KeyboardInterrupt:
        print("\n已停止监控。")
