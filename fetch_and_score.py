#!/usr/bin/env python3
"""
台股波段早報雷達 — 零 Token 自動化抓表、20 日歷史累積、雙軌評分與手機推播腳本
資料來源：
1. 臺灣證券交易所 OpenAPI (https://openapi.twse.com.tw/v1)
2. 證交所盤後三大法人買賣超 (T86)
3. 財經新聞 RSS (關鍵字比對，0 AI Token)
4. 選填：Telegram Bot / Email SMTP 每日 08:00 主動推播
"""

import json
import os
import smtplib
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from pathlib import Path
import requests

TW_TZ = timezone(timedelta(hours=8))
HEADERS = {"User-Agent": "Mozilla/5.0 (TWSE-Stock-Radar/2.0)"}
HISTORY_DIR = Path("history")

BULLISH_KEYWORDS = ["創高", "大增", "訂單", "出貨", "法說", "買超", "漲停", "上調", "擴產", "庫藏股", "AI", "成長"]
BEARISH_KEYWORDS = ["下修", "申報轉讓", "處置", "虧損", "警示", "衰退", "違約", "減資"]


def to_float(val, default=0.0):
    if val is None:
        return default
    s = str(val).replace(",", "").replace("%", "").strip()
    if s in ("", "-", "--", "N/A", "NaN"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def to_int(val, default=0):
    return int(round(to_float(val, default)))


def fetch_json(url, timeout=25):
    resp = requests.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def fetch_t86_recent(days_back=7):
    now = datetime.now(TW_TZ)
    for offset in range(days_back):
        dt = now - timedelta(days=offset)
        if dt.weekday() >= 5:
            continue
        date_str = dt.strftime("%Y%m%d")
        url = f"https://www.twse.com.tw/rwd/zh/fund/T86?response=json&date={date_str}&selectType=ALLBUT0999"
        try:
            payload = fetch_json(url)
            if payload.get("stat") == "OK" and payload.get("data"):
                result = {}
                for row in payload["data"]:
                    code = str(row[0]).strip()
                    foreign_net = to_int(row[4]) // 1000 if len(row) > 4 else 0
                    trust_net = to_int(row[10]) // 1000 if len(row) > 10 else 0
                    total_net = to_int(row[-1]) // 1000 if row else 0
                    result[code] = {
                        "date": date_str,
                        "foreignLots": foreign_net,
                        "trustLots": trust_net,
                        "totalLots": total_net,
                    }
                return result, date_str
        except Exception:
            continue
    return {}, ""


def load_recent_history(max_days=20):
    """讀取 history/ 目錄內最近 20 個交易日的快照，用於計算 MA20、5 日均量與連買天數"""
    if not HISTORY_DIR.exists():
        return []
    files = sorted(HISTORY_DIR.glob("*.json"))[-max_days:]
    snapshots = []
    for f in files:
        try:
            snapshots.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    return snapshots


def save_today_snapshot(date_key, market_map):
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    out = HISTORY_DIR / f"{date_key}.json"
    out.write_text(json.dumps(market_map, ensure_ascii=False), encoding="utf-8")
    # 僅保留最近 25 份快照避免倉庫膨脹
    old_files = sorted(HISTORY_DIR.glob("*.json"))[:-25]
    for f in old_files:
        f.unlink(missing_ok=True)


def fetch_rss_news(rss_urls):
    items = []
    for url in rss_urls:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                pub_date = (item.findtext("pubDate") or "").strip()
                if title:
                    items.append({"title": title, "time": pub_date[:16], "source": "財經新聞 RSS"})
        except Exception:
            continue
    return items


def match_news_for_stock(name, code, news_items):
    matched = []
    for item in news_items:
        title = item["title"]
        if name in title or code in title:
            sentiment = "中性"
            if any(k in title for k in BULLISH_KEYWORDS):
                sentiment = "利多"
            elif any(k in title for k in BEARISH_KEYWORDS):
                sentiment = "警示"
            matched.append({
                "title": title,
                "source": item["source"],
                "sentiment": sentiment,
                "time": item["time"] or "近期",
            })
        if len(matched) >= 3:
            break
    return matched


def send_notifications(report):
    """若 GitHub Secrets 有設定 Telegram 或 Email，早上 8 點自動推播前 3 名"""
    both_picks = [s for s in report["stocks"] if s["tag"] == "BOTH"][:3]
    top_picks = both_picks if both_picks else report["stocks"][:3]
    if not top_picks:
        return

    lines = [f"📊 台股波段早報雷達（{report['generatedAt']}）", ""]
    for s in top_picks:
        lines.append(
            f"• {s['code']} {s['name']}｜現價 {s['price']} ({s['changePct']:+.2f}%)\n"
            f"  短線 {s['shortScore']} / 長線 {s['longScore']}｜建議進場 {s['entryZone']}｜停損 {s['stopLoss']}｜目標 {s['takeProfit']}"
        )
    msg = "\n".join(lines)

    tg_token = os.getenv("TELEGRAM_BOT_TOKEN")
    tg_chat = os.getenv("TELEGRAM_CHAT_ID")
    if tg_token and tg_chat:
        try:
            requests.post(
                f"https://api.telegram.org/bot{tg_token}/sendMessage",
                json={"chat_id": tg_chat, "text": msg},
                timeout=15,
            )
            print("已發送 Telegram 早報通知")
        except Exception as e:
            print(f"Telegram 推播失敗: {e}")

    email_user = os.getenv("EMAIL_USER")
    email_pass = os.getenv("EMAIL_PASS")
    email_to = os.getenv("EMAIL_TO")
    if email_user and email_pass and email_to:
        try:
            mime = MIMEText(msg, "plain", "utf-8")
            mime["Subject"] = f"台股波段早報雷達 {datetime.now(TW_TZ).strftime('%Y-%m-%d')}"
            mime["From"] = email_user
            mime["To"] = email_to
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
                server.login(email_user, email_pass)
                server.send_message(mime)
            print("已發送 Email 早報通知")
        except Exception as e:
            print(f"Email 推播失敗: {e}")


def build_report():
    print("正在抓取 TWSE OpenAPI 資料...")
    day_all = fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")
    bwibbu_all = fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL")
    rev_all = fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap05_L")
    company_all = fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap03_L")
    margn_all = fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/MI_MARGN")
    t86_map, t86_date = fetch_t86_recent()

    history_snapshots = load_recent_history(20)

    pe_map = {str(r.get("Code", "")).strip(): r for r in bwibbu_all}
    rev_map = {str(r.get("公司代號", "")).strip(): r for r in rev_all}
    sector_map = {
        str(r.get("公司代號", "")).strip(): str(r.get("產業別", "其他")).strip()
        for r in company_all
    }
    margn_map = {str(r.get("股票代號", "")).strip(): r for r in margn_all}

    today_snapshot = {}
    candidates = []
    sector_strong_count = {}

    for row in day_all:
        code = str(row.get("Code", "")).strip()
        name = str(row.get("Name", "")).strip()
        if not (len(code) == 4 and code.isdigit()):
            continue

        close_p = to_float(row.get("ClosingPrice"))
        open_p = to_float(row.get("OpeningPrice"))
        change_val = to_float(row.get("Change"))
        vol_lots = to_int(row.get("TradeVolume")) // 1000
        if close_p <= 0 or vol_lots < 500:
            continue

        inst_info = t86_map.get(code, {})
        inst_lots = inst_info.get("totalLots", 0)
        trust_lots = inst_info.get("trustLots", 0)

        today_snapshot[code] = {
            "close": close_p,
            "vol": vol_lots,
            "inst": inst_lots,
        }

        # 結合歷史快照計算 20 日均線、5 日均量與連續買超天數
        past_closes = [snap[code]["close"] for snap in history_snapshots if code in snap] + [close_p]
        past_vols = [snap[code]["vol"] for snap in history_snapshots[-4:] if code in snap] + [vol_lots]
        ma5 = sum(past_closes[-5:]) / len(past_closes[-5:])
        ma10 = sum(past_closes[-10:]) / len(past_closes[-10:])
        ma20 = sum(past_closes[-20:]) / len(past_closes[-20:])
        avg_vol_5d = int(sum(past_vols) / len(past_vols))

        inst_days = 0
        if inst_lots > 0:
            inst_days = 1
            for snap in reversed(history_snapshots):
                if snap.get(code, {}).get("inst", 0) > 0:
                    inst_days += 1
                else:
                    break

        prev_close = close_p - change_val
        change_pct = (change_val / prev_close * 100.0) if prev_close > 0 else 0.0

        pe_info = pe_map.get(code, {})
        pe = to_float(pe_info.get("PEratio"))
        pb = to_float(pe_info.get("PBratio"))
        yield_pct = to_float(pe_info.get("DividendYield"))

        rev_info = rev_map.get(code, {})
        rev_yoy = to_float(rev_info.get("營業收入-去年同月增減(%)"))

        margn_info = margn_map.get(code, {})
        fin_bal = to_float(margn_info.get("融資今日餘額"))
        short_bal = to_float(margn_info.get("融券今日餘額"))
        short_ratio = (short_bal / fin_bal * 100.0) if fin_bal > 0 else 0.0

        sector = sector_map.get(code, "其他")
        if change_pct >= 1.5 and inst_lots > 0:
            sector_strong_count[sector] = sector_strong_count.get(sector, 0) + 1

        entry_low = round(ma20 * 1.005, 1)
        entry_high = round(max(entry_low, close_p * 0.995), 1)
        stop_loss = round(ma20 * 0.97, 1)
        take_profit = round(close_p * 1.12, 1)

        candidates.append({
            "code": code,
            "name": name,
            "sector": sector,
            "price": round(close_p, 2),
            "changePct": round(change_pct, 2),
            "avgVol5d": avg_vol_5d,
            "pe": round(pe, 2),
            "pb": round(pb, 2),
            "yieldPct": round(yield_pct, 2),
            "shortRatio": round(short_ratio, 2),
            "revYoY": round(rev_yoy, 2),
            "instDays": inst_days,
            "instNetLots": inst_lots,
            "trustLots": trust_lots,
            "ma5": round(ma5, 2),
            "ma10": round(ma10, 2),
            "ma20": round(ma20, 2),
            "entryZone": f"{entry_low} - {entry_high}",
            "stopLoss": stop_loss,
            "takeProfit": take_profit,
            "isRedCandle": close_p > open_p,
        })

    date_key = t86_date or datetime.now(TW_TZ).strftime("%Y%m%d")
    save_today_snapshot(date_key, today_snapshot)

    scored = []
    for c in candidates:
        breakdown = []

        chip_pts = 25 if (c["instDays"] >= 3 or c["trustLots"] >= 300) else (15 if c["instNetLots"] > 0 else 0)
        breakdown.append({
            "label": f"法人連買 {c['instDays']} 日（買賣超 {c['instNetLots']:+,} 張）",
            "pts": f"+{chip_pts}",
            "max": 25,
            "pct": int(chip_pts / 25 * 100),
        })

        tech_pts = 25 if (c["price"] >= c["ma20"] and c["changePct"] >= 2.0 and c["isRedCandle"]) else (15 if c["price"] >= c["ma20"] else 5)
        breakdown.append({
            "label": f"收盤 {c['price']} vs 月線 {c['ma20']}（漲跌 {c['changePct']:+.2f}%）",
            "pts": f"+{tech_pts}",
            "max": 25,
            "pct": int(tech_pts / 25 * 100),
        })

        rev_pts = 20 if c["revYoY"] >= 20 else (14 if c["revYoY"] >= 5 else (6 if c["revYoY"] > 0 else 0))
        breakdown.append({
            "label": f"最新月營收年增率 {c['revYoY']:+.1f}%",
            "pts": f"+{rev_pts}",
            "max": 20,
            "pct": int(rev_pts / 20 * 100),
        })

        sec_cnt = sector_strong_count.get(c["sector"], 0)
        sec_pts = 15 if sec_cnt >= 3 else (9 if sec_cnt >= 1 else 3)
        breakdown.append({
            "label": f"{c['sector']} 同族群轉強 {sec_cnt} 檔",
            "pts": f"+{sec_pts}",
            "max": 15,
            "pct": int(sec_pts / 15 * 100),
        })

        risk_pts = 10 if c["shortRatio"] >= 10 else 5
        breakdown.append({
            "label": f"券資比 {c['shortRatio']:.1f}%（籌碼安定度）",
            "pts": f"+{risk_pts}",
            "max": 15,
            "pct": int(risk_pts / 15 * 100),
        })

        short_score = chip_pts + tech_pts + rev_pts + sec_pts + risk_pts

        long_score = 30
        if 0 < c["pe"] <= 18:
            long_score += 25
        elif 18 < c["pe"] <= 28:
            long_score += 18
        if c["yieldPct"] >= 4.0:
            long_score += 25
        elif c["yieldPct"] >= 2.0:
            long_score += 15
        if c["revYoY"] >= 15:
            long_score += 20
        elif c["revYoY"] > 0:
            long_score += 10
        long_score = min(100, long_score)

        if short_score >= 70 and long_score >= 70:
            tag = "BOTH"
        elif short_score >= 65:
            tag = "SHORT"
        elif long_score >= 70:
            tag = "LONG"
        else:
            continue

        c["shortScore"] = short_score
        c["longScore"] = long_score
        c["tag"] = tag
        c["breakdown"] = breakdown
        scored.append(c)

    scored.sort(key=lambda x: x["shortScore"] + x["longScore"], reverse=True)
    top_picks = scored[:30]

    rss_urls = [
        "https://tw.stock.yahoo.com/rss?category=tw-market",
        "https://news.cnyes.com/rss/cat/tw_stock.xml",
    ]
    news_items = fetch_rss_news(rss_urls)
    for stock in top_picks:
        stock["news"] = match_news_for_stock(stock["name"], stock["code"], news_items)

    report = {
        "generatedAt": datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M") + f"（T86法人基準日: {t86_date or '最新'}）",
        "isSample": False,
        "stocks": top_picks,
    }

    out_path = Path("daily_report.json")
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成！已輸出 {len(top_picks)} 檔精選股至 {out_path}")
    send_notifications(report)


if __name__ == "__main__":
    build_report()
