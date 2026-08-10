# -*- coding: utf-8 -*-
"""
猫眼「奥德赛」排片监控爬虫
================================================================
目标影院 : MOViE MOViE 影城（前滩太古里店）   cinemaId=37534  poi=1153113439
目标影片 : 奥德赛
功能     : 每隔固定时间(默认60秒)抓取一次排片，提取「奥德赛」的观影日期与
           场次，实时打印 + 写入日志；检测到新增日期/场次时高亮提醒(可响铃)。
数据源   : 猫眼移动端接口 m.maoyan.com/ajax/cinemaDetail
           （PC 端 www.maoyan.com 有 403 反爬，移动端接口可用）
依赖     : requests   (pip install requests)

说明     : 价格字段 sellPr 为猫眼字体加密(stonefont)，难以稳定解密，故本工具
           聚焦「观影日期 + 场次时间/厅/制式/语言」，不显示价格。
用法     :
    python main.py                 # 默认每 60 秒抓取一次，循环监控
    python main.py --interval 30   # 改为每 30 秒
    python main.py --once          # 只抓一次（测试用）
    python main.py --movie 奥德赛 --cinema 37534 --poi 1153113439
"""

import argparse
import json
import os
import random
import sys
import time
from datetime import datetime

try:
    import requests
except ImportError:
    print("缺少依赖 requests，请先安装:  pip install requests")
    sys.exit(1)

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


# ============== 默认配置（可被命令行参数覆盖） ==============
CINEMA_ID  = "37534"
POI        = "1153113439"
MOVIE_NAME = "奥德赛"
INTERVAL   = 10        # 抓取间隔（秒）
JITTER     = 5         # 随机抖动 ±秒，避免固定节奏被风控
TIMEOUT    = 15        # 单次请求超时（秒）
RETRY      = 2         # 失败重试次数
API_URL    = "https://m.maoyan.com/ajax/cinemaDetail"
LOG_DIR    = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
BEEP_ON_NEW = True     # 发现新增场次时弹系统通知（--no-notify 可关闭）

# 飞书群聊提醒（自定义机器人 Webhook）。留空则不推送；也可用环境变量/命令行覆盖。
# 获取方式：飞书群 → 设置 → 群机器人 → 添加机器人 → 自定义机器人 → 复制 Webhook 地址
FEISHU_WEBHOOK = os.environ.get("FEISHU_WEBHOOK", "")
FEISHU_SECRET  = os.environ.get("FEISHU_SECRET", "")   # 启用签名校验时的密钥（可为空）
FEISHU_AT_ALL  = os.environ.get("FEISHU_AT_ALL", "").lower() in ("1", "true", "yes")

# 整点简报：每隔 BRIEF_INTERVAL 秒发一次当前排片快照（默认 3600s = 1 小时）。
# 可用环境变量 BRIEF_INTERVAL 覆盖，或 --brief-interval / --no-brief 调整。
BRIEF_INTERVAL = int(os.environ.get("BRIEF_INTERVAL", "3600"))

# 日志保留：启动时清理 logs/ 下超过 LOG_RETENTION_DAYS 天的 .jsonl 文件。
# risk.log 单文件超过 LOG_RISK_MAX_BYTES 字节则自动轮转（保留1个备份）。
LOG_RETENTION_DAYS = int(os.environ.get("LOG_RETENTION_DAYS", "30"))
LOG_RISK_MAX_BYTES  = int(os.environ.get("LOG_RISK_MAX_BYTES", str(5 * 1024 * 1024)))  # 5MB
# ==========================================================

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
      "Mobile/15E148 Safari/604.1")


def build_headers(cinema_id, poi):
    return {
        "User-Agent": UA,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": f"https://m.maoyan.com/cinema/{cinema_id}?poi={poi}",
        "X-Requested-With": "XMLHttpRequest",
    }


def fetch(session, cinema_id, poi):
    """抓取影院排片数据，返回解析后的 dict；失败重试 RETRY 次。

    风控检测：猫眼被风控时通常返回 HTTP 403、空 showData、或 HTML 验证页。
    命中时打印风控日志并抛出异常，由调用方决定是否进入退避等待。
    """
    params = {"cinemaId": cinema_id, "movieId": 0, "poi": poi}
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


def render(movie, cinema_name, dates, changes, is_initial, elapsed):
    """生成终端输出文本。"""
    L = ["=" * 66]
    L.append(f"[{datetime.now():%Y-%m-%d %H:%M:%S}]  影院: {cinema_name}")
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


def write_log(movie, cinema_name, dates, changes):
    """写入日志（jsonl，按天分文件），便于事后分析。"""
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, f"maoyan_{datetime.now():%Y%m%d}.jsonl")
    record = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "cinema": cinema_name,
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
    """启动时清理 logs/ 下超过 LOG_RETENTION_DAYS 天的 maoyan_*.jsonl 文件。

    risk.log 由 _log_risk 按大小轮转，此处不处理；仅清理按天分的排片快照。
    """
    if LOG_RETENTION_DAYS <= 0:
        return  # <=0 表示不清理
    import glob
    cutoff = time.time() - LOG_RETENTION_DAYS * 86400
    removed = 0
    for f in glob.glob(os.path.join(LOG_DIR, "maoyan_*.jsonl")):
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


def _feishu_post(payload):
    """发送飞书卡片，处理签名与响应校验。返回是否成功。"""
    if FEISHU_SECRET:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = _feishu_sign(ts, FEISHU_SECRET)
    try:
        resp = requests.post(FEISHU_WEBHOOK, json=payload, timeout=10,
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


def send_feishu(movie_name, cinema_name, changes, dates):
    """新增场次告警卡片。未配置 Webhook 则跳过；失败不中断监控。"""
    if not FEISHU_WEBHOOK:
        return False
    lines = [f"**影院**：{cinema_name}", f"**影片**：{movie_name}"]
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
    if FEISHU_AT_ALL:
        content = '<at user_id="all">所有人</at>\n' + content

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
                {"tag": "div", "text": {"tag": "lark_md", "content": content}},
            ],
        },
    }
    return _feishu_post(payload)


def send_brief(movie_name, cinema_name, dates):
    """整点简报卡片：发送当前完整排片快照。"""
    if not FEISHU_WEBHOOK:
        return False
    total = sum(len(d["sessions"]) for d in dates)
    lines = [f"**影院**：{cinema_name}", f"**影片**：{movie_name}",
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
            tp = d["sessions"][0]["tp"] if d["sessions"] else ""
            lines.append(f"▸ {label}（{len(d['sessions'])}场 {tp}）：{times}")
    content = "\n".join(lines)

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
    return _feishu_post(payload)


def monitor_once(session, cinema_id, poi, movie_name, prev_dates, prev_seq, is_initial):
    """执行一轮抓取。

    返回 (curr_dates, curr_seq, 是否成功, cinema_name)。
    cinema_name / dates 供主循环在整点发简报复用，避免重复抓取。
    """
    t0 = time.time()
    data = fetch(session, cinema_id, poi)
    elapsed = time.time() - t0
    movie, cinema_name = extract_movie(data, movie_name)
    if movie is None:
        print(f"[{datetime.now():%H:%M:%S}] 未找到影片「{movie_name}」"
              f"（可能尚未排片或已下映）  耗时 {elapsed:.2f}s")
        return prev_dates, prev_seq, False, cinema_name
    dates, seq_set = parse_shows(movie)
    changes = diff(prev_dates, prev_seq, dates, seq_set)
    print(render(movie, cinema_name, dates, changes, is_initial, elapsed))
    write_log(movie, cinema_name, dates, changes)
    if not is_initial and (changes["new_dates"] or changes["new_seq"]):
        # 构造通知正文：优先列新增日期，其次列新增场次的时间
        lines = []
        if changes["new_dates"]:
            lines.append("新增日期: " + "、".join(changes["new_dates"]))
        if changes["new_seq"]:
            new_times = []
            for d in dates:
                for s in d["sessions"]:
                    if s["seq"] in changes["new_seq"]:
                        new_times.append(f"{d['showDate'][5:]} {s['tm']}")
                        if len(new_times) >= 6:
                            break
                if len(new_times) >= 6:
                    break
            more = "" if len(changes["new_seq"]) <= len(new_times) else f" 等{len(changes['new_seq'])}场"
            lines.append("新增场次: " + "、".join(new_times) + more)
        title = f"🔔「{movie_name}」有新排片！"
        notify(title, "\n".join(lines))
        send_feishu(movie_name, cinema_name, changes, dates)
    return dates, seq_set, True, cinema_name


def main(args):
    os.makedirs(LOG_DIR, exist_ok=True)
    cleanup_old_logs()              # 启动时清理过期日志
    session = requests.Session()
    cinema_id, poi, movie_name = args.cinema, args.poi, args.movie
    interval = args.interval

    # 飞书配置：命令行 > 环境变量(已读入常量) > 默认空。--no-feishu 可临时关闭。
    global FEISHU_WEBHOOK, FEISHU_SECRET, FEISHU_AT_ALL, BRIEF_INTERVAL
    if args.feishu_webhook is not None:
        FEISHU_WEBHOOK = args.feishu_webhook
    if args.feishu_secret is not None:
        FEISHU_SECRET = args.feishu_secret
    if args.feishu_at_all:
        FEISHU_AT_ALL = True
    if args.no_feishu:
        FEISHU_WEBHOOK = ""
    if args.brief_interval != BRIEF_INTERVAL:
        BRIEF_INTERVAL = args.brief_interval

    feishu_status = "已启用" + ("（@所有人）" if FEISHU_AT_ALL else "") if FEISHU_WEBHOOK else "未配置（--feishu-webhook 设置）"
    brief_status = f"每 {BRIEF_INTERVAL}s" if (FEISHU_WEBHOOK and not args.no_brief and BRIEF_INTERVAL > 0) else "关"

    print(f"开始监控「{movie_name}」排片")
    print(f"  影院 ID : {cinema_id}   poi : {poi}")
    print(f"  抓取间隔: {interval}s（±{JITTER}s 抖动）  超时: {TIMEOUT}s  重试: {RETRY}")
    print(f"  日志目录: {LOG_DIR}")
    print(f"  数据源  : {API_URL}")
    print(f"  系统通知: {'开' if BEEP_ON_NEW else '关'}    飞书推送: {feishu_status}")
    print(f"  整点简报: {brief_status}")
    print("-" * 66 + "\n")

    prev_dates, prev_seq, is_initial = [], set(), True
    cinema_name = ""
    round_no = 0
    risk_streak = 0          # 连续风控失败计数，用于指数退避
    last_brief_ts = 0.0      # 上次发简报的时间戳；0 表示尚未发过
    while True:
        round_no += 1
        try:
            prev_dates, prev_seq, ok, cinema_name = monitor_once(
                session, cinema_id, poi, movie_name,
                prev_dates, prev_seq, is_initial)
            is_initial = False
            risk_streak = 0   # 成功一轮，重置计数
            # 整点简报：成功抓取且距上次简报超过 BRIEF_INTERVAL 秒则发送
            if ok and FEISHU_WEBHOOK and not args.no_brief and BRIEF_INTERVAL > 0:
                now_ts = time.time()
                if now_ts - last_brief_ts >= BRIEF_INTERVAL:
                    print(f"[{datetime.now():%H:%M:%S}] 📋 发送整点简报...")
                    send_brief(movie_name, cinema_name, prev_dates)
                    last_brief_ts = now_ts
        except Exception as e:
            msg = str(e)
            is_risk = msg.startswith("[风控]")
            if is_risk:
                risk_streak += 1
                # 连续风控时指数退避：1轮×60s, 2轮×120s... 最多 10 分钟
                backoff = min(600, risk_streak * 60)
                print(f"[第{round_no}轮 {datetime.now():%H:%M:%S}] {msg}")
                print(f"  ⚠️  连续第 {risk_streak} 次风控，"
                      f"退避 {backoff}s 后再试（详见 logs/risk.log）")
            else:
                risk_streak = 0
                print(f"[第{round_no}轮 {datetime.now():%H:%M:%S}] 抓取失败: {e}")

        if args.once:
            break
        # 风控退避优先；否则正常间隔 + 抖动
        if risk_streak > 0:
            time.sleep(min(600, risk_streak * 60))
        else:
            sleep_sec = max(10, interval + random.randint(-JITTER, JITTER))
            time.sleep(sleep_sec)

    print("\n完成。")


def parse_args():
    p = argparse.ArgumentParser(description="猫眼「奥德赛」排片监控爬虫")
    p.add_argument("--cinema", default=CINEMA_ID, help=f"影院 ID（默认 {CINEMA_ID}）")
    p.add_argument("--poi", default=POI, help=f"poi 参数（默认 {POI}）")
    p.add_argument("--movie", default=MOVIE_NAME, help=f"目标影片名（默认「{MOVIE_NAME}」）")
    p.add_argument("--interval", type=int, default=INTERVAL, help=f"抓取间隔秒数（默认 {INTERVAL}）")
    p.add_argument("--once", action="store_true", help="只抓取一次后退出（测试用）")
    p.add_argument("--no-notify", action="store_true", help="关闭新增场次的系统通知")
    p.add_argument("--feishu-webhook", default=None,
                   help="飞书自定义机器人 Webhook 地址（或用环境变量 FEISHU_WEBHOOK）")
    p.add_argument("--feishu-secret", default=None,
                   help="飞书签名校验密钥（开启签名时使用，或环境变量 FEISHU_SECRET）")
    p.add_argument("--feishu-at-all", action="store_true", help="飞书推送时 @所有人")
    p.add_argument("--no-feishu", action="store_true", help="临时关闭飞书推送")
    p.add_argument("--brief-interval", type=int, default=BRIEF_INTERVAL,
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
