import os
import json
import gzip
import io
import requests
import pandas as pd
import gspread
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

VCP_CACHE_TAB = "VCP_Cache"

def fetch_single_vcp_history(args):
    sym, inst_key, access_token, from_str, to_str, cw_start_str, cm_start_str = args
    host = "api" + "." + "upstox" + "." + "com"
    encoded_key = inst_key.replace("|", "%7C")
    url = f"https://{host}/v2/historical-candle/{encoded_key}/day/{to_str}/{from_str}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}
    try:
        resp = requests.get(url, headers=headers, timeout=10)
        if resp.status_code != 200:
            return [sym, 0, 0, 0, 0]
        candles = resp.json().get("data", {}).get("candles", [])
        if not candles:
            return [sym, 0, 0, 0, 0]
        # Upstox candles are sorted newest first: [timestamp, open, high, low, close, volume, oi]
        last_7 = candles[:7]
        avg_prc_7d = sum(float(c[4]) for c in last_7) / len(last_7) if last_7 else 0
        avg_vol_7d = sum(float(c[5]) for c in last_7) / len(last_7) if last_7 else 0
        w_lows = [float(c[3]) for c in candles if c[0][:10] >= cw_start_str and float(c[3]) > 0]
        m_lows = [float(c[3]) for c in candles if c[0][:10] >= cm_start_str and float(c[3]) > 0]
        week_low = min(w_lows) if w_lows else 0
        month_low = min(m_lows) if m_lows else 0
        return [sym, round(avg_vol_7d, 2), round(avg_prc_7d, 2), round(week_low, 2), round(month_low, 2)]
    except Exception:
        return [sym, 0, 0, 0, 0]

def fetch_single_vcp_history(args):
    sym, inst_key, access_token, from_str, to_str, cw_start_str, cm_start_str, today_str = args
    host = "api" + "." + "upstox" + "." + "com"
    encoded_key = inst_key.replace("|", "%7C")
    url = f"https://{host}/v2/historical-candle/{encoded_key}/day/{to_str}/{from_str}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}
    for _ in range(2):
        try:
            resp = requests.get(url, headers=headers, timeout=12)
            if resp.status_code == 429:
                import time
                time.sleep(1.5)
                continue
            if resp.status_code != 200:
                return [sym, 0, 0, 0, 0]
            candles = resp.json().get("data", {}).get("candles", [])
            if not candles:
                return [sym, 0, 0, 0, 0]
            # આજની કેન્ડલ છોડીને પાછલા 7 ટ્રેડિંગ દિવસ ગણવા (Google Sheet SEQUENCE(7,1,nv-7) મુજબ)
            past_candles = [c for c in candles if c[0][:10] < today_str]
            last_7 = past_candles[:7] if len(past_candles) >= 7 else candles[:7]
            avg_prc_7d = sum(float(c[4]) for c in last_7) / len(last_7) if last_7 else 0
            avg_vol_7d = sum(float(c[5]) for c in last_7) / len(last_7) if last_7 else 0
            w_lows = [float(c[3]) for c in candles if c[0][:10] >= cw_start_str and float(c[3]) > 0]
            m_lows = [float(c[3]) for c in candles if c[0][:10] >= cm_start_str and float(c[3]) > 0]
            week_low = min(w_lows) if w_lows else 0
            month_low = min(m_lows) if m_lows else 0
            return [sym, round(avg_vol_7d, 2), round(avg_prc_7d, 2), round(week_low, 2), round(month_low, 2)]
        except Exception:
            pass
    return [sym, 0, 0, 0, 0]

def get_vcp_history_map(spreadsheet, stocks_df, access_token):
    ist_today = (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).date()
    today_str = ist_today.strftime("%Y-%m-%d")
    try:
        cache_ws = spreadsheet.worksheet(VCP_CACHE_TAB)
    except gspread.exceptions.WorksheetNotFound:
        cache_ws = spreadsheet.add_worksheet(title=VCP_CACHE_TAB, rows="3100", cols="6")
    existing = cache_ws.get_all_values()
    if len(existing) > 100 and existing[0][0] == today_str:
        vcp_map = {}
        for r in existing[1:]:
            if len(r) >= 5:
                try:
                    vcp_map[r[0]] = (float(r[1]), float(r[2]), float(r[3]), float(r[4]))
                except ValueError:
                    pass
        return vcp_map

    print("Fetching Upstox historical candles for VCP (safe rate limit)...")
    from_date = (ist_today - dt.timedelta(days=40)).strftime("%Y-%m-%d")
    cw_start = (ist_today - dt.timedelta(days=ist_today.weekday())).strftime("%Y-%m-%d")
    cm_start = ist_today.replace(day=1).strftime("%Y-%m-%d")
    tasks = [
        (row['trading_symbol'], row['instrument_key'], access_token, from_date, today_str, cw_start, cm_start, today_str)
        for _, row in stocks_df.iterrows()
    ]
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(fetch_single_vcp_history, tasks))

    cache_rows = [[today_str, "Avg_Vol_7D", "Avg_Prc_7D", "Week_Low", "Month_Low"]] + results
    cache_ws.clear()
    cache_ws.update(range_name="A1", values=cache_rows)
    return {r[0]: (r[1], r[2], r[3], r[4]) for r in results}

TOKEN_SHEET_NAME = "Upstox_Option_Chain"
TOKEN_TAB_NAME = "CurrentExp.Dec15"
TOKEN_CELL = "B1"

NEW_SHEET_NAME = "Yogi_3000_Screener"
DASHBOARD_TAB = "Dashboard"
MASTER_TAB = "Master_Data"

TEST_MODE = True
TOP_INDICES = [
    ("NIFTY", "NSE_INDEX|Nifty 50"),
    ("Nifty Bank", "NSE_INDEX|Nifty Bank"),
    ("Nifty IT", "NSE_INDEX|Nifty IT"),
    ("Nifty Auto", "NSE_INDEX|Nifty Auto"),
    ("Nifty Metal", "NSE_INDEX|Nifty Metal"),
    ("Nifty PSE", "NSE_INDEX|Nifty PSE"),
    ("Nifty FMCG", "NSE_INDEX|Nifty FMCG"),
    ("Nifty Pharma", "NSE_INDEX|Nifty Pharma"),
    ("Nifty Energy", "NSE_INDEX|Nifty Energy"),
    ("Nifty Media", "NSE_INDEX|Nifty Media"),
    ("Nifty Realty", "NSE_INDEX|Nifty Realty"),
    ("Nifty Infra", "NSE_INDEX|Nifty Infra"),
    ("Nifty PSU Bank", "NSE_INDEX|Nifty PSU Bank"),
    ("Nifty Fin Service", "NSE_INDEX|Nifty Fin Service")
]

SECTOR_FILES = {
    "BANK": "ind_niftybanklist.csv",
    "IT": "ind_niftyitlist.csv",
    "AUTO": "ind_niftyautolist.csv",
    "METAL": "ind_niftymetallist.csv",
    "PHARMA": "ind_niftypharmalist.csv",
    "FMCG": "ind_niftyfmcglist.csv",
    "ENERGY": "ind_niftyenergylist.csv",
    "REALTY": "ind_niftyrealtylist.csv",
    "MEDIA": "ind_niftymedialist.csv",
    "PSU BANK": "ind_niftypsubanklist.csv",
    "FIN SERVICE": "ind_niftyfinancelist.csv",
    "INFRA": "ind_niftyinfralist.csv",
    "PSE": "ind_niftypselist.csv",
    "CHEMICALS": "ind_niftychemicalslist.csv",
    "DEFENCE": "ind_niftyindiadefencelist.csv"
}

def is_market_open():
    if TEST_MODE:
        return True
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    mins = ist_now.hour * 60 + ist_now.minute
    if ist_now.weekday() >= 5 or mins < 540 or mins > 950:
        print("Market closed. Skipping update.")
        return False
    return True

def get_gspread_client():
    creds_json = os.environ.get("GCP_CREDENTIALS")
    creds_dict = json.loads(creds_json, strict=False)
    return gspread.service_account_from_dict(creds_dict)

def fetch_sector_map():
    sector_map = {}
    host = "scanner" + "." + "tradingview" + "." + "com"
    url = f"https://{host}/india/scan"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Content-Type": "application/json"
    }
    
    # TradingView એકવારમાં 1000 સ્ટોક્સ આપે છે, એટલે 3 બેચ (0 થી 3000) ચલાવીશું
    for start in range(0, 3500, 1000):
        payload = {
            "filter": [{"left": "exchange", "operation": "equal", "right": "NSE"}],
            "options": {"lang": "en"},
            "symbols": {"query": {"types": ["stock"]}, "tickers": []},
            "columns": ["name", "sector"],
            "sort": {"sortBy": "name", "sortOrder": "asc"},
            "range": [start, start + 1000]
        }
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=15)
            if resp.status_code == 200:
                items = resp.json().get("data", [])
                if not items:
                    break
                for item in items:
                    d = item.get("d", [])
                    if len(d) >= 2 and d[0] and d[1]:
                        sym = str(d[0]).strip().upper()
                        sec = str(d[1]).strip().upper()
                        sector_map[sym] = sec
        except Exception as e:
            print(f"Sector batch {start} error: {e}")

    print(f"Loaded sectors for {len(sector_map)} NSE stocks.")
    return sector_map


def get_nse_instruments():
    host = "assets" + "." + "upstox" + "." + "com"
    url = f"https://{host}/market-quote/instruments/exchange/NSE.json.gz"
    res = requests.get(url)
    with gzip.GzipFile(fileobj=io.BytesIO(res.content)) as f:
        data = json.loads(f.read().decode("utf-8"))
    df = pd.DataFrame(data)
    eq_df = df[(df['segment'] == 'NSE_EQ') & (df['instrument_type'] == 'EQ')].copy()
    exclude_keywords = ('ETF', 'BEES', 'LIQUID', 'GOLD', 'SILVER', 'NIFTY', 'SENSEX', 'GILT')
    eq_df = eq_df[~eq_df['trading_symbol'].str.endswith(exclude_keywords)]
    eq_df = eq_df[~eq_df['name'].str.contains('ETF|FUND|INDEX', case=False, na=False)]
    fno_symbols = set(df[df['segment'] == 'NSE_FO']['underlying_symbol'].dropna().unique())
    eq_df['FNO'] = eq_df['trading_symbol'].apply(lambda x: "FNO" if x in fno_symbols else "")
    return eq_df[['instrument_key', 'trading_symbol', 'FNO']].head(3000)

def fetch_market_quotes(instrument_keys, access_token):
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}"
    }
    host = "api" + "." + "upstox" + "." + "com"
    base_url = f"https://{host}/v2/market-quote/quotes?instrument_key="
    all_quotes = {}
    batch_size = 500
    for i in range(0, len(instrument_keys), batch_size):
        batch = instrument_keys[i:i + batch_size]
        keys_str = ",".join(batch)
        resp = requests.get(base_url + keys_str, headers=headers).json()
        if resp.get("status") == "success":
            all_quotes.update(resp.get("data", {}))
    return all_quotes

def sync_master_tab(spreadsheet, symbols):
    try:
        master_ws = spreadsheet.worksheet(MASTER_TAB)
    except gspread.exceptions.WorksheetNotFound:
        master_ws = spreadsheet.add_worksheet(title=MASTER_TAB, rows="3100", cols="7")
    existing_data = master_ws.get_all_values()
    has_all_cols = (len(existing_data) > 0 and len(existing_data[0]) >= 6 and existing_data[0][5] == "Sector")
    if len(existing_data) < len(symbols) or not has_all_cols:
        print("Syncing Master_Data with Sector and Prev High/Low...")
        sector_dict = fetch_sector_map()
        master_rows = [["Symbol", "52W_Low", "Avg_Vol_20D", "Prev_High", "Prev_Low", "Sector"]]
        for idx, sym in enumerate(symbols, start=2):
            f_low = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "low52"), 0)'
            f_vol = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "volumeavg"), 0)'
            f_prev_high = f'=IFERROR(INDEX(GOOGLEFINANCE("NSE:"&A{idx}, "high", WORKDAY(TODAY(), -5), WORKDAY(TODAY(), -1)), ROWS(GOOGLEFINANCE("NSE:"&A{idx}, "high", WORKDAY(TODAY(), -5), WORKDAY(TODAY(), -1))), 2), 0)'
            f_prev_low = f'=IFERROR(INDEX(GOOGLEFINANCE("NSE:"&A{idx}, "low", WORKDAY(TODAY(), -5), WORKDAY(TODAY(), -1)), ROWS(GOOGLEFINANCE("NSE:"&A{idx}, "low", WORKDAY(TODAY(), -5), WORKDAY(TODAY(), -1))), 2), 0)'
            sec = sector_dict.get(sym, "OTHER")
            master_rows.append([sym, f_low, f_vol, f_prev_high, f_prev_low, sec])
        master_ws.clear()
        master_ws.update(range_name="A1", values=master_rows, value_input_option="USER_ENTERED")
        return {sym: (0.0, 0.0, 0.0, 0.0, sector_dict.get(sym, "OTHER")) for sym in symbols}
    master_map = {}
    for row in existing_data[1:]:
        if len(row) >= 6:
            try:
                low52 = float(row[1]) if row[1] not in ("", "#N/A", "Loading...") else 0.0
                avg_vol = float(row[2]) if row[2] not in ("", "#N/A", "Loading...") else 0.0
                prev_h = float(row[3]) if row[3] not in ("", "#N/A", "Loading...") else 0.0
                prev_l = float(row[4]) if row[4] not in ("", "#N/A", "Loading...") else 0.0
                sec = row[5] if row[5] else "OTHER"
                master_map[row[0]] = (low52, avg_vol, prev_h, prev_l, sec)
            except ValueError:
                master_map[row[0]] = (0.0, 0.0, 0.0, 0.0, row[5] if len(row) >= 6 else "OTHER")
    return master_map
def main():
    if not is_market_open():
        return
    client = get_gspread_client()
    token_sheet = client.open(TOKEN_SHEET_NAME).worksheet(TOKEN_TAB_NAME)
    access_token = token_sheet.acell(TOKEN_CELL).value.strip()
    stocks_df = get_nse_instruments()
    stock_keys = stocks_df['instrument_key'].tolist()
    index_keys = [k for _, k in TOP_INDICES]
    all_quotes = fetch_market_quotes(index_keys + stock_keys, access_token)
    spreadsheet = client.open(NEW_SHEET_NAME)
    symbols_list = stocks_df['trading_symbol'].tolist()
    master_map = sync_master_tab(spreadsheet, symbols_list)
    vcp_map = get_vcp_history_map(spreadsheet, stocks_df, access_token)

    ist_time = (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).strftime("%I:%M:%S %p")
    row1_titles = ["Updated"]
    row2_values = [ist_time]
    for name, key in TOP_INDICES:
        q_idx = all_quotes.get(key.replace("|", ":")) or {}
        ltp_i = q_idx.get("last_price") or 0
        diff_i = round(q_idx.get("net_change") or 0, 2)
        prev_close_i = ltp_i - diff_i
        chg_i = round((diff_i / prev_close_i) * 100, 2) if prev_close_i > 0 else 0
        row1_titles.append(name)
        row2_values.append(f"{ltp_i}\n{diff_i} ({chg_i}%)")

    headers_row7 = [[
        "FNO", "Symbol", "Sector", "Price", "Open", "High", "Low",
        "Change in Rs", "Change %", "Volume", "Volume Avg.",
        "Treaded Vol.(Crs)", "Volume X",
        "Day Recovery %", "52W Low", "52W Low Rec %",
        "OPEN=LOW/HIGH", "SUPER STRONG",
        "Prev High", "Prev Low", "Prev Close",
        "Master VCP & Recovery Scanner"
    ]]

    stock_rows = []
    for _, row in stocks_df.iterrows():
        sym = row['trading_symbol']
        fno_type = row['FNO']
        q = all_quotes.get(f"NSE_EQ:{sym}")
        if not q:
            continue
        ohlc = q.get("ohlc") or {}
        ltp = q.get("last_price") or 0
        open_p = ohlc.get("open") or 0
        high_p = ohlc.get("high") or 0
        low_p = ohlc.get("low") or 0
        vol = q.get("volume") or 0
        if ltp == 0:
            continue
        chg_rs = round(q.get("net_change") or 0, 2)
        prev_close = round(ltp - chg_rs, 2)
        chg_pct = round((chg_rs / prev_close) * 100, 2) if prev_close > 0 else 0
        day_rec_pct = round(((ltp - low_p) / (high_p - low_p)) * 100, 2) if high_p != low_p else 0
        low_52w, avg_vol_20d, prev_high, prev_low, sector = master_map.get(sym, (0.0, 0.0, 0.0, 0.0, "OTHER"))
        vol_avg = round(avg_vol_20d)
        traded_vol_crs = round((vol_avg * ltp) / 10000000, 2)
        vol_x = round(vol_avg / vol, 2) if vol > 0 else 0
        rec_52w_pct = round(((ltp - low_52w) / low_52w) * 100, 2) if low_52w > 0 else 0
        open_status = "-"
        if low_p > 0 and abs(open_p - low_p) / low_p <= 0.001:
            open_status = "OPEN = LOW"
        elif high_p > 0 and abs(open_p - high_p) / high_p <= 0.001:
            open_status = "OPEN = HIGH"
        is_strong = (chg_pct >= 3.0 and day_rec_pct >= 85 and (vol_x >= 1.5 or vol_x == 0))
        super_strong = "STRONG" if is_strong else "-"

        # Master VCP & Recovery Scanner calculation (0 Formula)
        avg_vol_7d, avg_prc_7d, hist_w_low, hist_m_low = vcp_map.get(sym, (0.0, 0.0, 0.0, 0.0))
        cwl = min([x for x in (hist_w_low, low_p) if x > 0], default=ltp)
        cml = min([x for x in (hist_m_low, low_p) if x > 0], default=ltp)
        cw_rec = ((ltp - cwl) / cwl) * 100 if cwl > 0 else 0.0
        cm_rec = ((ltp - cml) / cml) * 100 if cml > 0 else 0.0

        if ltp <= 200 or chg_pct < 0 or avg_vol_7d <= 0 or avg_prc_7d <= 0:
            vcp_sig = "⚪ CONS"
        else:
            vcp_vol_x = vol / avg_vol_7d
            vcp_prc_x = ltp / avg_prc_7d
            if vcp_vol_x >= 2.0 and vcp_prc_x >= 1.01:
                vcp_sig = "🚀 BUY"
            elif vcp_vol_x >= 1.5 and vcp_prc_x >= 1.005:
                vcp_sig = "🟢 STRONG ACCU"
            else:
                vcp_sig = "⚪ CONS"

        vcp_text = f"{vcp_sig} | W:{cw_rec:.1f}% M:{cm_rec:.1f}%"

        stock_rows.append([
            fno_type, sym, sector, ltp, open_p, high_p, low_p,
            chg_rs, chg_pct, vol, vol_avg, traded_vol_crs, vol_x, day_rec_pct,
            low_52w, rec_52w_pct, open_status, super_strong,
            prev_high, prev_low, prev_close, vcp_text
        ])

    stock_rows.sort(key=lambda x: x[8], reverse=True)

    target_ws = spreadsheet.worksheet(DASHBOARD_TAB)
    target_ws.update(range_name="A1:O2", values=[row1_titles, row2_values])
    target_ws.update(range_name="A7:V7", values=headers_row7)
    target_ws.batch_clear(["A8:V3050"])
    target_ws.update(range_name="A8", values=stock_rows)
    print(f"Updated {len(stock_rows)} stocks with pure Python VCP Scanner!")

if __name__ == "__main__":
    main()
