import os
import json
import gzip
import io
import time
import requests
import pandas as pd
import gspread
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

TOKEN_SHEET_ID = "1kIKvEm7YGPdYwSH4aW6ozulQM0D1KwSjO9DNDz40jQY"
TOKEN_TAB_NAME = "Config"
TOKEN_CELL = "B1"

NEW_SHEET_NAME = "Yogi_3000_Screener"
DASHBOARD_TAB = "Dashboard"
MASTER_TAB = "Master_Data"
VCP_CACHE_TAB = "VCP_Cache"
RECOV_TAB = "Day_Low_Recov"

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

def fetch_single_vcp_history(args):
    sym, inst_key, access_token, from_str, to_str, cw_start_str, cm_start_str, today_str = args
    host = "api" + "." + "upstox" + "." + "com"
    url = f"https://{host}/v2/historical-candle/{inst_key}/day/{to_str}/{from_str}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}
    for attempt in range(3):
        try:
            time.sleep(0.12)
            resp = requests.get(url, headers=headers, timeout=10)
            if resp.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            if resp.status_code != 200:
                return [sym] + [0] * 17
            candles = resp.json().get("data", {}).get("candles", [])
            if not candles:
                return [sym] + [0] * 17
            past_candles = [c for c in candles if c[0][:10] < today_str]
            last_7 = past_candles[:7] if len(past_candles) >= 7 else candles[:7]
            avg_prc_7d = sum(float(c[4]) for c in last_7) / len(last_7) if last_7 else 0
            avg_vol_7d = sum(float(c[5]) for c in last_7) / len(last_7) if last_7 else 0
            w_lows = [float(c[3]) for c in candles if c[0][:10] >= cw_start_str and float(c[3]) > 0]
            m_lows = [float(c[3]) for c in candles if c[0][:10] >= cm_start_str and float(c[3]) > 0]
            week_low = min(w_lows) if w_lows else 0
            month_low = min(m_lows) if m_lows else 0
            pdh = float(past_candles[0][2]) if len(past_candles) >= 1 else 0
            p2dh = float(past_candles[1][2]) if len(past_candles) >= 2 else 0
            p3dh = float(past_candles[2][2]) if len(past_candles) >= 3 else 0
            pdl = float(past_candles[0][3]) if len(past_candles) >= 1 else 0
            p2dl = float(past_candles[1][3]) if len(past_candles) >= 2 else 0
            p3dl = float(past_candles[2][3]) if len(past_candles) >= 3 else 0
            pdv = float(past_candles[0][5]) if len(past_candles) >= 1 else 0

            # Past 3 Weeks Low (PWL, P2WL, P3WL)
            cw_dt = dt.date.fromisoformat(cw_start_str)
            pw_s = (cw_dt - dt.timedelta(days=7)).strftime("%Y-%m-%d")
            p2w_s = (cw_dt - dt.timedelta(days=14)).strftime("%Y-%m-%d")
            p3w_s = (cw_dt - dt.timedelta(days=21)).strftime("%Y-%m-%d")
            pw_l = [float(c[3]) for c in candles if pw_s <= c[0][:10] < cw_start_str and float(c[3]) > 0]
            p2w_l = [float(c[3]) for c in candles if p2w_s <= c[0][:10] < pw_s and float(c[3]) > 0]
            p3w_l = [float(c[3]) for c in candles if p3w_s <= c[0][:10] < p2w_s and float(c[3]) > 0]
            pwl = min(pw_l) if pw_l else 0
            p2wl = min(p2w_l) if p2w_l else 0
            p3wl = min(p3w_l) if p3w_l else 0

            # Past 3 Months Low (PML, P2ML, P3ML)
            cm_dt = dt.date.fromisoformat(cm_start_str)
            pm_dt = (cm_dt - dt.timedelta(days=1)).replace(day=1)
            p2m_dt = (pm_dt - dt.timedelta(days=1)).replace(day=1)
            p3m_dt = (p2m_dt - dt.timedelta(days=1)).replace(day=1)
            pm_s, p2m_s, p3m_s = pm_dt.strftime("%Y-%m-%d"), p2m_dt.strftime("%Y-%m-%d"), p3m_dt.strftime("%Y-%m-%d")
            pm_l = [float(c[3]) for c in candles if pm_s <= c[0][:10] < cm_start_str and float(c[3]) > 0]
            p2m_l = [float(c[3]) for c in candles if p2m_s <= c[0][:10] < pm_s and float(c[3]) > 0]
            p3m_l = [float(c[3]) for c in candles if p3m_s <= c[0][:10] < p2m_s and float(c[3]) > 0]
            pml = min(pm_l) if pm_l else 0
            p2ml = min(p2m_l) if p2m_l else 0
            p3ml = min(p3m_l) if p3m_l else 0

            return [
                sym, round(avg_vol_7d, 2), round(avg_prc_7d, 2),
                round(week_low, 2), round(month_low, 2),
                pdh, p2dh, p3dh, pdl, p2dl, p3dl,
                pdv, pwl, p2wl, p3wl, pml, p2ml, p3ml
            ]
        except Exception:
            time.sleep(0.5)
    return [sym] + [0] * 17

def get_vcp_history_map(spreadsheet, stocks_df, access_token):
    ist_today = (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).date()
    today_str = ist_today.strftime("%Y-%m-%d")
    try:
        cache_ws = spreadsheet.worksheet(VCP_CACHE_TAB)
    except gspread.exceptions.WorksheetNotFound:
        cache_ws = spreadsheet.add_worksheet(title=VCP_CACHE_TAB, rows="3100", cols="20")
    existing = cache_ws.get_all_values()
    if len(existing) > 100 and len(existing[0]) >= 18 and existing[0][0] == today_str:
        vcp_map = {}
        for r in existing[1:]:
            if len(r) >= 18:
                try:
                    if float(r[1]) > 0:
                        vcp_map[r[0]] = tuple(float(x) for x in r[1:18])
                except ValueError:
                    pass
        if len(vcp_map) > 500:
            return vcp_map

    print("Fetching 4-month Upstox historical candles for VCP, 3D, Weekly & Monthly...")
    from_date = (ist_today - dt.timedelta(days=130)).strftime("%Y-%m-%d")
    cw_start = (ist_today - dt.timedelta(days=ist_today.weekday())).strftime("%Y-%m-%d")
    cm_start = ist_today.replace(day=1).strftime("%Y-%m-%d")
    tasks = [
        (row['trading_symbol'], row['instrument_key'], access_token, from_date, today_str, cw_start, cm_start, today_str)
        for _, row in stocks_df.iterrows()
    ]
    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(fetch_single_vcp_history, tasks))

    valid_count = sum(1 for r in results if r[1] > 0)
    print(f"Upstox history loaded for {valid_count}/{len(results)} stocks.")
    cache_rows = [[
        today_str, "Avg_Vol_7D", "Avg_Prc_7D", "Week_Low", "Month_Low",
        "PDH", "P2DH", "P3DH", "PDL", "P2DL", "P3DL",
        "PDV", "PWL", "P2WL", "P3WL", "PML", "P2ML", "P3ML"
    ]] + results
    cache_ws.clear()
    cache_ws.update(range_name="A1", values=cache_rows)
    return {r[0]: tuple(r[1:18]) for r in results if r[1] > 0}

def fetch_sector_map():
    sector_map = {}
    host = "scanner" + "." + "tradingview" + "." + "com"
    url = f"https://{host}/india/scan"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Content-Type": "application/json"
    }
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

    # નજીકની એક્સપાયરી વાળો Nifty Future શોધવો
    nf_df = df[(df['segment'] == 'NSE_FO') & (df['underlying_symbol'] == 'NIFTY') & (df['instrument_type'].isin(['FUT', 'FUTIDX']))].sort_values('expiry')
    nifty_fut_key = nf_df.iloc[0]['instrument_key'] if not nf_df.empty else "NSE_INDEX|Nifty 50"

    return eq_df[['instrument_key', 'trading_symbol', 'FNO']].head(3000), nifty_fut_key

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
    token_sheet = client.open_by_key(TOKEN_SHEET_ID).worksheet(TOKEN_TAB_NAME)
    access_token = token_sheet.acell(TOKEN_CELL).value.strip()
    stocks_df, nifty_fut_key = get_nse_instruments()
    stock_keys = stocks_df['instrument_key'].tolist()
    index_keys = [k for _, k in TOP_INDICES] + [nifty_fut_key]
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
        "FNO", "Symbol", "Price", "Open", "High", "Low",
        "Change in Rs", "Change %", "Day Volume", "Volume Avg.",
        "Prev High", "Prev Low", "Prev Close",
        "Day Recovery %", "Day Low Rec / Low", "Day High Drop / High",
        "Volume X", "OPEN=LOW/HIGH", "SUPER STRONG",
        "Master VCP & Recovery Scanner", "Treaded Vol.(Crs)", "Sector",
        "Weekly Stock Data & Signal", "Monthly Stock Data",
        "LOW TO RECOVER", "52W LOW TO RECOVER"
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

        v_data = vcp_map.get(sym, tuple([0.0] * 17))
        (avg_vol_7d, avg_prc_7d, hist_w_low, hist_m_low,
         pdh, p2dh, p3dh, pdl, p2dl, p3dl,
         pdv, pwl, p2wl, p3wl, pml, p2ml, p3ml) = v_data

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

        # Daily High & Low Data (E & F)
        pdh_ind = "🟢" if pdh > p2dh else "🔴"
        p2dh_ind = "🟢" if p2dh > p3dh else "🔴"
        high_str = f"((CDH{high_p:.2f},PDH {pdh:.2f},{pdh_ind}{p2dh:.2f},{p2dh_ind}{p3dh:.2f}))"

        pdl_ind = "🟢" if pdl > p2dl else "🔴"
        p2dl_ind = "🟢" if p2dl > p3dl else "🔴"
        low_str = f"((CDL{low_p:.2f},PDL {pdl:.2f},{pdl_ind}{p2dl:.2f},{p2dl_ind}{p3dl:.2f}))"

        # Day Volume Comparison (Column I)
        vol_ind = "🟢 " if vol > pdv else "🔴 "
        day_vol_str = f"(CDV:{vol_ind}{int(vol):,} | PDV:{int(pdv):,})"

        # Day Low Rec / Low, Day High Drop / High & LOW TO RECOVER
        low_rec_pct = round(((ltp - low_p) / low_p) * 100, 2) if low_p > 0 else 0.0
        high_drop_pct = ((high_p - ltp) / high_p) * 100 if high_p > 0 else 0.0
        day_low_rec_str = f"{low_rec_pct:.2f}% /(L {low_p:.2f})"
        day_high_drop_str = f"{high_drop_pct:.2f}% /(H {high_p:.2f})"

        # Weekly Stock Data & Signal (Column W)
        pwl_ind = "🟢" if pwl > p2wl else "🔴"
        p2wl_ind = "🟢" if p2wl > p3wl else "🔴"
        w_alert = " 🚨 BREAKOUT-DOWN" if (pwl > 0 and ltp < pwl) else ""
        w_sig = " [BUY]" if (pwl > p2wl and p2wl > p3wl) else (" [HOLD]" if pwl > p2wl else " [SELL]")
        weekly_str = f"((CWL{cwl:.2f},PWL {pwl:.2f},{pwl_ind}{p2wl:.2f},{p2wl_ind}{p3wl:.2f})){w_alert}{w_sig}"

        # Monthly Stock Data (Column X)
        pml_ind = ("🟢" if pml > p2ml else "🔴") if (pml > 0 and p2ml > 0) else "⚠️"
        p2ml_ind = ("🟢" if p2ml > p3ml else "🔴") if (p2ml > 0 and p3ml > 0) else "⚠️"
        pml_txt = f"{pml:.2f}" if pml > 0 else "N/A"
        p2ml_txt = f"{p2ml:.2f}" if p2ml > 0 else "N/A"
        p3ml_txt = f"{p3ml:.2f}" if p3ml > 0 else "N/A"
        monthly_str = f"((CML{cml:.2f},PML {pml_txt},{pml_ind}{p2ml_txt},{p2ml_ind}{p3ml_txt}))"

        stock_rows.append([
            fno_type, sym, ltp, open_p, high_str, low_str,
            chg_rs, chg_pct, day_vol_str, vol_avg,
            prev_high, prev_low, prev_close,
            day_rec_pct, day_low_rec_str, day_high_drop_str,
            vol_x, open_status, super_strong,
            vcp_text, traded_vol_crs, sector,
            weekly_str, monthly_str, low_rec_pct, rec_52w_pct
        ])

    if not stock_rows:
        print("No live data received (Token expired or Market closed). Keeping old sheet data intact.")
        return

    stock_rows.sort(key=lambda x: x[7], reverse=True)

    target_ws = spreadsheet.worksheet(DASHBOARD_TAB)
    target_ws.update(range_name="A1:O2", values=[row1_titles, row2_values])
    target_ws.update(range_name="A7:Z7", values=headers_row7)
    target_ws.batch_clear(["A8:AA3050"])
    target_ws.update(range_name="A8", values=stock_rows)

    # નવી ટેબ: Day_Low_Recov (Day Low Rec Rs મુજબ Descending સોર્ટ)
    try:
        recov_ws = spreadsheet.worksheet(RECOV_TAB)
    except gspread.exceptions.WorksheetNotFound:
        recov_ws = spreadsheet.add_worksheet(title=RECOV_TAB, rows="3100", cols="18")

    recov_headers = [[
        "FNO", "Symbol", "LTP", "Vol", "% Change", "Change (Rs)",
        "LTP Match Status", "5 Week High/Low/LTP Match",
        "Day Low Rec Rs", "Day Volume (X)", "Day Low Rec / Low",
        "Tra Value (Cr)", "Sector", "52W Low",
        "Recovery % (Amount) [Low Price]", "5D High / Low Detail"
    ]]

    recov_rows = []
    for r in stock_rows:
        fno_t, sym_t, ltp_t, open_t, high_s, low_s = r[0], r[1], r[2], r[3], r[4], r[5]
        chg_rs_t, chg_pct_t, day_vol_s, vol_avg_t = r[6], r[7], r[8], r[9]
        day_low_rec_s, vol_x_t, vcp_txt, tr_val_cr, sec_t, low_rec_p, rec_52w_p = (
            r[14], r[16], r[19], r[20], r[21], r[24], r[25]
        )

        # Low Price અને Day Low Rec Rs કાઢવા
        low_val = float(day_low_rec_s.split("(L ")[1].replace(")", "")) if "(L " in day_low_rec_s else ltp_t
        low_rec_rs = round(ltp_t - low_val, 2)

        # 52W Low અને Recovery % (Amount) [Low Price]
        low_52w_val, _, _, _, _ = master_map.get(sym_t, (0.0, 0.0, 0.0, 0.0, "OTHER"))
        rec_52w_amt = round(ltp_t - low_52w_val, 2) if low_52w_val > 0 else 0.0
        rec_52w_str = f"{rec_52w_p:.2f}% ({rec_52w_amt:.2f}) [{low_52w_val:.2f}]"

        # Match Status અને Signal
        is_watch = ("🚀 BUY" in vcp_txt or "🟢 STRONG ACCU" in vcp_txt)
        match_status = "WATCH / NEAR" if is_watch else "CONS"
        match_detail = "((BEST APPOC BUY))" if is_watch else "-"

        # 5D High / Low Detail
        detail_5d = f"{high_s} | {low_s}"

        recov_rows.append([
            fno_t, sym_t, ltp_t, day_vol_s, chg_pct_t, chg_rs_t,
            match_status, match_detail, low_rec_rs, vol_x_t, day_low_rec_s,
            tr_val_cr, sec_t, low_52w_val, rec_52w_str, detail_5d
        ])

    # નવી ટેબ: Day_Low_Recov (Row 2 માં ભાવ+ફેરફાર, B5/B6 કંટ્રોલ, B7 હેડર, B8 થી ડેટા)
    try:
        recov_ws = spreadsheet.worksheet(RECOV_TAB)
    except gspread.exceptions.WorksheetNotFound:
        recov_ws = spreadsheet.add_worksheet(title=RECOV_TAB, rows="3100", cols="45")

    if recov_ws.col_count < 45:
        recov_ws.resize(rows=3100, cols=45)

    try:
        b6_val = recov_ws.acell("B6").value
        sort_col_num = int(b6_val) if b6_val and str(b6_val).strip().isdigit() else 10
    except Exception:
        sort_col_num = 10

    if sort_col_num < 1 or sort_col_num > 13:
        sort_col_num = 10

    # ઇન્ડેક્સ માટે Row 2 માં ફક્ત ભાવ અને રૂપિયાનો ફેરફાર (ટકા વગર)
    recov_idx_vals = [ist_time]
    for name, key in TOP_INDICES:
        q_idx = all_quotes.get(key.replace("|", ":")) or {}
        ltp_i = q_idx.get("last_price") or 0
        diff_i = round(q_idx.get("net_change") or 0, 2)
        recov_idx_vals.append(f"{ltp_i}\n{diff_i}")

    recov_headers = [[
        "FNO", "Symbol", "LTP", "Change (Rs)", "% Change",
        "Vol", "Day Volume (X)", "LTP Match Status",
        "5 Week High/Low/LTP Match", "Day Low Rec Rs",
        "Day Low Rec / Low", "Recovery % (Amount) [Low Price]",
        "5D High / Low Detail"
    ]]

    recov_rows = []
    for r in stock_rows:
        fno_t, sym_t, ltp_t, open_t, high_s, low_s = r[0], r[1], r[2], r[3], r[4], r[5]
        if ltp_t <= 500:
            continue

        chg_rs_t, chg_pct_t, day_vol_s = r[6], r[7], r[8]
        day_low_rec_s, vol_x_t, vcp_txt, rec_52w_p = r[14], r[16], r[19], r[25]

        low_val = float(day_low_rec_s.split("(L ")[1].replace(")", "")) if "(L " in day_low_rec_s else ltp_t
        low_rec_rs = round(ltp_t - low_val, 2)

        low_52w_val, _, _, _, _ = master_map.get(sym_t, (0.0, 0.0, 0.0, 0.0, "OTHER"))
        rec_52w_amt = round(ltp_t - low_52w_val, 2) if low_52w_val > 0 else 0.0
        rec_52w_str = f"{rec_52w_p:.2f}% ({rec_52w_amt:.2f}) [{low_52w_val:.2f}]"

        is_watch = ("🚀 BUY" in vcp_txt or "🟢 STRONG ACCU" in vcp_txt)
        match_status = "WATCH / NEAR" if is_watch else "CONS"
        match_detail = "((BEST APPOC BUY))" if is_watch else "-"
        detail_5d = f"{high_s} | {low_s}"

        recov_rows.append([
            fno_t, sym_t, ltp_t, chg_rs_t, chg_pct_t,
            day_vol_s, vol_x_t, match_status,
            match_detail, low_rec_rs,
            day_low_rec_s, rec_52w_str, detail_5d
        ])

    # Row 1 (નામ), Row 2 (ભાવ+ફેરફાર) અને Row 3 (ટકાવારી) અપડેટ કરવી
    recov_idx_vals = [ist_time]
    recov_idx_pcts = [""]
    # ઇન્ડેક્સ સોર્ટિંગ: પહેલા પ્લસ (વધેલા), પછી માઇનસ (વધુ ઘટેલા પહેલા)
    idx_list = []
    for name, key in TOP_INDICES:
        q_idx = all_quotes.get(key.replace("|", ":")) or {}
        ltp_i = q_idx.get("last_price") or 0
        diff_i = round(q_idx.get("net_change") or 0, 2)
        prev_close_i = ltp_i - diff_i
        chg_i = round((diff_i / prev_close_i) * 100, 2) if prev_close_i > 0 else 0
        idx_list.append((name, ltp_i, diff_i, chg_i))

    pos_idx = sorted([x for x in idx_list if x[3] >= 0], key=lambda x: x[3], reverse=True)
    neg_idx = sorted([x for x in idx_list if x[3] < 0], key=lambda x: x[3])
    sorted_idx = pos_idx + neg_idx

    recov_idx_names = ["Updated"] + [x[0] for x in sorted_idx]
    recov_idx_vals = [ist_time] + [f"{x[1]}\n{x[2]}" for x in sorted_idx]
    recov_idx_pcts = [""] + [f"({x[3]}%)" for x in sorted_idx]

    recov_ws.batch_clear(["B4:Q3050", "Z8:AQ3050"])
    # Helper function to get index quote
    def get_idx_tuple(label, ikey):
        q_i = all_quotes.get(ikey.replace("|", ":")) or {}
        if not q_i:
            for k_resp, v_resp in all_quotes.items():
                if ikey.split("|")[-1] in k_resp:
                    q_i = v_resp
                    break
        ltp_i = q_i.get("last_price") or 0
        diff_i = round(q_i.get("net_change") or 0, 2)
        prev_c_i = ltp_i - diff_i
        chg_i = round((diff_i / prev_c_i) * 100, 2) if prev_c_i > 0 else 0
        return (label, ltp_i, diff_i, chg_i)

    # C = NIFTY, D = Nifty Future ફિક્સ
    nifty_spot = get_idx_tuple("NIFTY", "NSE_INDEX|Nifty 50")
    nifty_fut = get_idx_tuple("Nifty Future", nifty_fut_key)

    # બાકીના 13 ઇન્ડેક્સ Up/Down મુજબ સોર્ટ કરવા
    other_idx = [get_idx_tuple(name, key) for name, key in TOP_INDICES if name != "NIFTY"]
    pos_idx = sorted([x for x in other_idx if x[3] >= 0], key=lambda x: x[3], reverse=True)
    neg_idx = sorted([x for x in other_idx if x[3] < 0], key=lambda x: x[3])
    final_idx = [nifty_spot, nifty_fut] + pos_idx + neg_idx

    recov_idx_names = ["Updated"] + [x[0] for x in final_idx]
    recov_idx_vals = [ist_time] + [f"{x[1]}\n{x[2]}" for x in final_idx]
    recov_idx_pcts = [""] + [f"({x[3]}%)" for x in final_idx]

    recov_ws.batch_clear(["B4:Q3050", "Z8:AQ3050"])
    recov_ws.update(range_name="B1:Q3", values=[recov_idx_names, recov_idx_vals, recov_idx_pcts])


    recov_ws.update(range_name="Z8", values=recov_rows)

    smart_sort_formula = (
        '=LET(b6_val, IFERROR(VALUE(TRIM(B6)), 10), '
        'raw, FILTER(Z8:AL3050, AA8:AA3050<>""), '
        'd, IF(b6_val=1, FILTER(raw, CHOOSECOLS(raw, 1)="FNO"), raw), '
        's_d, IF(b6_val=1, SORT(d, 5, FALSE), '
        'IF(b6_val=6, SORT(d, MAP(CHOOSECOLS(d,6), LAMBDA(c, IFERROR(VALUE(REGEXEXTRACT(TO_TEXT(c), "[0-9,]+")), 0))), FALSE), '
        'IF(b6_val=7, LET(vc, CHOOSECOLS(d,7), sc, MAP(CHOOSECOLS(d,6), LAMBDA(t, IF(REGEXMATCH(TO_TEXT(t),"🟢"),1,2))), SORT(d, sc, TRUE, vc, TRUE)), '
        'IF(b6_val=11, SORT(d, MAP(CHOOSECOLS(d,11), LAMBDA(c, IFERROR(VALUE(REGEXEXTRACT(TO_TEXT(c), "^[0-9.-]+")), 0))), FALSE), '
        'IF(b6_val=12, SORT(d, MAP(CHOOSECOLS(d,12), LAMBDA(c, IFERROR(VALUE(REGEXEXTRACT(TO_TEXT(c), "^[0-9.-]+")), 0))), FALSE), '
        'SORT(d, b6_val, FALSE)))))), '
        'CHOOSEROWS(s_d, SEQUENCE(MIN(125, ROWS(s_d)))))'
    )
    recov_ws.update(range_name="B8", values=[[smart_sort_formula]], value_input_option="USER_ENTERED")

    # ફોન્ટ સાઇઝ 8 અને હેડર/કોલમ કલર ફોર્મેટિંગ
    recov_ws.format("B1:P140", {"textFormat": {"fontSize": 8}})
    recov_ws.format("B7:N7", {
        "backgroundColor": {"red": 0.85, "green": 0.92, "blue": 0.98},
        "textFormat": {"fontSize": 8, "bold": True}
    })
    recov_ws.format("K8:K132", {
        "backgroundColor": {"red": 1.0, "green": 0.96, "blue": 0.80},
        "textFormat": {"fontSize": 8, "bold": True}
    })
    print(f"Updated Day_Low_Recov with Sorted Indices & Formatting!")

if __name__ == "__main__":
    main()

