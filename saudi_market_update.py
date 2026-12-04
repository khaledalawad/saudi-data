#!/usr/bin/env python3
"""يجلب تلقائياً كل شركات السوق السعودي الرئيسية (عبر yfinance) ويولّد ملفات JSON:
  data/saudi_prices.json
  data/saudi_prices_all.json
  data/saudi_history.json
  data/saudi_history_4h.json
"""
import json
import os
import re
import sys
import time
import datetime as dt

import pandas as pd
import yfinance as yf

OUT_DIR = "data"
CACHE = os.path.join(OUT_DIR, "symbols_cache.json")
HIST_FEATURED = "1y"
HIST_OTHERS = "1y"
INTRADAY_PERIOD = "60d"
BATCH = 25  # تقليل حجم الدفعة لتجنب حظر Yahoo أو سقوط البيانات

# الأسهم المميزة لشريط الأسعار السريع
FEATURED = {
    "2222": "أرامكو", "1120": "الراجحي", "1180": "الأهلي", "1010": "بنك الرياض", "1050": "السعودي الفرنسي",
    "1060": "الأول", "1140": "البلاد", "1150": "الإنماء", "2010": "سابك", "2020": "سابك للمغذيات",
    "2082": "أكوا", "2280": "المراعي", "2290": "ينساب", "2310": "سبكيم", "2350": "كيان", "2380": "بترو رابغ",
    "2223": "لوبريف", "1211": "معادن", "7010": "stc", "7020": "موبايلي", "7030": "زين", "7202": "سلوشنز",
    "4001": "العثيم", "4002": "المواساة", "4003": "إكسترا", "4004": "دله الصحية", "4013": "د. سليمان الحبيب",
    "4030": "البحري", "4190": "جرير", "4240": "الحكير", "4261": "ذيب", "5110": "السعودية للكهرباء",
    "6002": "هرفي", "8010": "التعاونية", "8210": "بوبا", "4300": "دار الأركان", "4321": "سينومي سنترز",
    "4322": "رتال", "1303": "الصناعات الكهربائية", "4163": "الدواء", "3030": "أسمنت السعودية"
}
INDEX = ("TASI", "^TASI.SR", "تاسي")


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def download(tickers, period, interval="1d"):
    for attempt in range(3):
        try:
            data = yf.download(
                tickers,
                period=period,
                interval=interval,
                auto_adjust=False,
                threads=True,
                progress=False
            )
            if data is not None and not getattr(data, "empty", True):
                return data
        except Exception as e:
            print(f"إعادة محاولة للدفعة ({attempt + 1}):", e)
            time.sleep(3)
    return None


def to_riyadh_timestamp(value, reference):
    """Normalize Yahoo timestamps; infer the closest zone if Yahoo omits it."""
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is not None:
        return stamp.tz_convert("Asia/Riyadh")
    # Yahoo normally returns an exchange timezone. Some responses are naive;
    # compare both plausible interpretations to the known Riyadh clock.
    as_riyadh = stamp.tz_localize("Asia/Riyadh")
    as_utc = stamp.tz_localize("UTC").tz_convert("Asia/Riyadh")
    ref = pd.Timestamp(reference).tz_convert("Asia/Riyadh")
    return min((as_riyadh, as_utc), key=lambda candidate: abs((ref - candidate).total_seconds()))


def extract_ticker_df(data, ysym):
    """استخراج DataFrame لسهم معين بشكل متوافق تماماً مع جميع إصدارات yfinance"""
    if data is None or getattr(data, "empty", True):
        return None
    try:
        if isinstance(data.columns, pd.MultiIndex):
            # فحص إذا كان الرمز في المستوى الأول أو الثاني
            if ysym in data.columns.levels[0]:
                df = data[ysym].copy()
            elif len(data.columns.levels) > 1 and ysym in data.columns.levels[1]:
                df = data.xs(ysym, axis=1, level=1).copy()
            else:
                return None
        else:
            df = data.copy()

        if "Close" not in df.columns:
            return None

        df = df.dropna(subset=["Close"])
        return None if df.empty else df
    except Exception:
        return None


def load_names_file():
    """قراءة ملف names_ar.json"""
    try:
        with open("names_ar.json", encoding="utf-8") as f:
            raw = json.load(f)
        out = {str(k).replace(".SR", "").strip(): str(v).strip() for k, v in raw.items() if v}
        return {k: v for k, v in out.items() if re.fullmatch(r"\d{4}", k) or k == "TASI"}
    except Exception as e:
        print("خطأ قراءة names_ar.json:", e)
        return {}


def dump(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def build_market_data(codes, period, names, prices, history):
    for batch in chunks(codes, BATCH):
        ys = [("^TASI.SR" if c == "TASI" else c + ".SR") for c in batch]
        data = download(ys, period)
              # إعادة طلب آخر الشموع اليومية حتى لا تبقى الأسعار على يوم تداول أقدم
        recent_data = download(ys, "5d", interval="1d")
        # نطلب نافذة 5 أيام حتى نلتقط سعر اليوم بعد الإغلاق أيضًا، عندما يتأخر
        # تحديث شمعة اليوم من مصدر Yahoo اليومي.
        ksa_now = dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))
        is_trading_session = (
            ksa_now.isoweekday() in (7, 1, 2, 3, 4)
            and dt.time(10, 0) <= ksa_now.time().replace(tzinfo=None) <= dt.time(15, 0)
        )
        is_trading_day = ksa_now.isoweekday() in (7, 1, 2, 3, 4)
        live_data = download(ys, "5d", interval="5m") if is_trading_day else None

        for c, y in zip(batch, ys):
            df = extract_ticker_df(data, y)
                      # اعتمد أحدث يوم متاح من الطلب القصير إن كان أحدث من البيانات الأساسية
            recent_df = extract_ticker_df(recent_data, y)
            if recent_df is not None:
                recent_date = pd.Timestamp(recent_df.index[-1]).date()
                current_date = pd.Timestamp(df.index[-1]).date() if df is not None else None
                if current_date is None or recent_date > current_date:
                    df = recent_df
            
            # محاولة احتياطية فردية إذا سقط السهم في الدفعة
            if df is None:
                try:
                    single_data = yf.download(y, period=period, interval="1d", auto_adjust=False, progress=False)
                    df = extract_ticker_df(single_data, y)
                except Exception:
                    df = None

            if df is None:
                continue

            try:
                # آخر إغلاق يومي هو fallback، ولا نعرضه على أنه سعر لحظي.
                daily_last = float(df["Close"].iloc[-1])
                prev = float(df["Close"].iloc[-2]) if len(df) > 1 else daily_last
                price = daily_last
                as_of = str(df.index[-1].date())
                price_source = "yahoo_daily_fallback"
                live_age_minutes = None

                live_df = extract_ticker_df(live_data, y)
                if live_df is not None:
                    live_df = live_df.dropna(subset=["Close"])
                    if not live_df.empty:
                        live_ts = to_riyadh_timestamp(live_df.index[-1], ksa_now)
                        live_age_minutes = (pd.Timestamp(ksa_now) - live_ts).total_seconds() / 60
                        bar_time = live_ts.time().replace(tzinfo=None)
                        is_today_session_bar = live_ts.date() == ksa_now.date() and dt.time(10, 0) <= bar_time <= dt.time(15, 20)
                        fresh_during_session = is_trading_session and is_today_session_bar and -2 <= live_age_minutes <= 35
                        latest_today_after_close = is_trading_day and not is_trading_session and is_today_session_bar and -2 <= live_age_minutes <= 600
                        if fresh_during_session or latest_today_after_close:
                            price = float(live_df["Close"].iloc[-1])
                            as_of = live_ts.isoformat()
                            price_source = "yahoo_5m"
                        else:
                            print(f"تنبيه: بيانات 5 دقائق قديمة لـ {c} ({live_ts.isoformat()})؛ سيُستخدم آخر إغلاق يومي.")
                else:
                    print(f"تنبيه: لا توجد شموع 5 دقائق حديثة لـ {c}؛ سيُستخدم آخر إغلاق يومي.")

                chg = round((price - prev) / prev * 100, 2) if prev else 0.0
                name = names.get(c, c)

                prices[c] = {
                    "symbol": c,
                    "name": name,
                    "price": round(price, 2),
                    "change": chg,
                    "as_of": as_of,
                    "price_source": price_source,
                    "live_age_minutes": round(live_age_minutes, 1) if price_source == "yahoo_5m" else None
                }

                history[c] = {
                    "name": name,
                    "candles": [
                        [
                            i.strftime("%Y-%m-%d"),
                            round(float(r.Open), 2),
                            round(float(r.High), 2),
                            round(float(r.Low), 2),
                            round(float(r.Close), 2),
                            int(r.Volume) if pd.notna(r.Volume) else 0
                        ]
                        for i, r in df.iterrows()
                    ]
                }
            except Exception as e:
                print(f"تعذّر معالجة {c}:", e)

        time.sleep(0.5)


def build_4h_history(codes, names):
    """Download hourly bars and aggregate them into intraday four-hour candles."""
    result = {}
    for batch in chunks(codes, BATCH):
        ys = ["^TASI.SR" if c == "TASI" else c + ".SR" for c in batch]
        data = download(ys, INTRADAY_PERIOD, interval="60m")
        for c, y in zip(batch, ys):
            df = extract_ticker_df(data, y)
            if df is None:
                continue
            try:
                work = df[["Open", "High", "Low", "Close", "Volume"]].copy()
                idx = pd.DatetimeIndex(work.index)
                if idx.tz is None:
                    # Handle providers that strip timezone info from returned
                    # timestamps: local session hours imply Riyadh time.
                    tz = "Asia/Riyadh" if any(10 <= hour < 15 for hour in idx.hour) else "UTC"
                    idx = idx.tz_localize(tz)
                idx = idx.tz_convert("Asia/Riyadh")
                work.index = idx
                # Keep daily 4h blocks separate so bars never cross sessions.
                work = work[(work.index.hour >= 10) & (work.index.hour < 15)]
                if work.empty:
                    continue
                work["_day"] = work.index.strftime("%Y-%m-%d")
                work["_block"] = ((work.index.hour - 10) // 4).astype(int)
                candles = []
                for (day, block), group in work.groupby(["_day", "_block"], sort=True):
                    candles.append([
                        day + ("T10:00:00+03:00" if block == 0 else "T14:00:00+03:00"),
                        round(float(group["Open"].iloc[0]), 2),
                        round(float(group["High"].max()), 2),
                        round(float(group["Low"].min()), 2),
                        round(float(group["Close"].iloc[-1]), 2),
                        int(group["Volume"].fillna(0).sum())
                    ])
                if candles:
                    result[c] = {"name": names.get(c, c), "candles": candles}
            except Exception as e:
                print(f"تعذّر تجهيز بيانات الأربع ساعات لـ {c}:", e)
        time.sleep(0.5)
    return result


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    
    # 1. دمج الأسماء من ملف names_ar.json مع القائمة المميزة
    ar_names = load_names_file()
    names = dict(FEATURED)
    names.update(ar_names)
    names[INDEX[0]] = INDEX[2]

    # الاعتماد على الأسهم الموجودة في names_ar.json كمرجع أساسي لقائمة الشركات
    all_codes = sorted(list(set(c for c in names.keys() if c != INDEX[0])))
    
    feat = [INDEX[0]] + [c for c in FEATURED if c in names]
    others = [c for c in all_codes if c not in FEATURED]

    prices, history = {}, {}

    print(f"جاري سحب بيانات {len(feat)} سهم مميز...")
    build_market_data(feat, HIST_FEATURED, names, prices, history)

    print(f"جاري سحب بيانات بقية الشركات ({len(others)} سهم)...")
    build_market_data(others, HIST_OTHERS, names, prices, history)

    if len(prices) < 5:
        print("بيانات قليلة جداً؛ لن يتم استبدال الملفات لتفادي تلف البيانات.")
        sys.exit(1)

    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).isoformat(timespec="seconds")

    dump(os.path.join(OUT_DIR, "saudi_prices.json"),
         {"updated": now, "data": [prices[c] for c in feat if c in prices]})
         
    dump(os.path.join(OUT_DIR, "saudi_prices_all.json"),
         {"updated": now, "data": [prices[c] for c in sorted(prices)]})
         
    dump(os.path.join(OUT_DIR, "saudi_history.json"),
         {"updated": now, "symbols": history})

    print("جاري تجهيز بيانات الأربع ساعات...")
    history_4h = build_4h_history(feat + others, names)
    if history_4h:
        dump(os.path.join(OUT_DIR, "saudi_history_4h.json"),
             {"updated": now, "interval": "4h", "symbols": history_4h})
    else:
        print("لم تتوفر بيانات الأربع ساعات؛ لم يتم استبدال الملف السابق.")

    print(f"تم بنجاح تحديث {len(prices)} شركة — التوقيت: {now}")


if __name__ == "__main__":
    main()

