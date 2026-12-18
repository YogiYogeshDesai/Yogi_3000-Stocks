import os
import json
import gzip
import io
import requests
import pandas as pd
import gspread
import datetime as dt

# ================= CONFIG =================
TOKEN_SHEET_NAME = "Upstox_Option_Chain"
TOKEN_TAB_NAME = "CurrentExp.Dec15"
TOKEN_CELL = "B1"

NEW_SHEET_NAME = "Yogi_3000_Screener"
DASHBOARD_TAB = "Dashboard"
MASTER_TAB = "Master_Data"

# ટેસ્ટ થઈ જાય એટલે False કરી દેજો જેથી માત્ર 9:15 થી 3:35 IST વચ્ચે જ અપડેટ થાય
TEST_MODE = True 

# Row 1-2 માટેના Sector Indices (ઈમેજ મુજબ B1 થી H1)
TOP_INDICES = [
    ("NIFTY", "NSE_INDEX|Nifty 50"),
    ("Nifty Bank", "NSE_INDEX|Nifty Bank"),
    ("Nifty PSE", "NSE_INDEX|Nifty PSE"),
    ("Nifty FMCG", "NSE_INDEX|Nifty FMCG"),
    ("Nifty Pharma", "NSE_INDEX|Nifty Pharma"),
    ("Nifty Energy", "NSE_INDEX|Nifty Energy"),
    ("Nifty Media", "NSE_INDEX|Nifty Media")
]
# ==========================================

def is_market_open():
    if TEST_MODE:
        return True
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    mins = ist_now.hour * 60 + ist_now.minute
    if ist_now.weekday() >= 5 or mins < 555 or mins > 935:
        print("⏸️ Market closed. Skipping update.")
        return False
    return True

def get_gspread_client():
    creds_json = os.environ.get("GCP_CREDENTIALS")
    creds_dict = json.loads(creds_json, strict=False)
    return gspread.service_account_from_dict(creds_dict)

def get_nse_instruments():
    host = "assets" + "." + "upstox" + "." + "com"
    url = f"https://{host}/market-quote/instruments/exchange/NSE.json.gz"
    res = requests.get(url)
    with gzip.GzipFile(fileobj=io.BytesIO(res.content)) as f:
        data = json.loads(f.read().decode("utf-8"))
    
    df = pd.DataFrame(data)
    eq_df = df[(df['segment'] == 'NSE_EQ') & (df['instrument_type'] == 'EQ')].copy()
    
    # ETF અને લિક્વિડ ફંડ્સ દૂર કરવા
    exclude_keywords = ('ETF', 'BEES', 'LIQUID', 'GOLD', 'SILVER', 'NIFTY', 'SENSEX', 'GILT')
    eq_df = eq_df[~eq_df['trading_symbol'].str.endswith(exclude_keywords)]
    eq_df = eq_df[~eq_df['name'].str.contains('ETF|FUND|INDEX', case=False, na=False)]
    
    fno_symbols = set(df[df['segment'] == 'NSE_FO']['underlying_symbol'].dropna().unique())
    eq_df['FNO'] = eq_df['trading_symbol'].apply(lambda x: "FNO" if x in fno_symbols else "CASH")
    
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
        url = base_url + keys_str
        resp = requests.get(url, headers=headers).json()
        if resp.get("status") == "success":
            all_quotes.update(resp.get("data", {}))
    return all_quotes

def sync_master_tab(spreadsheet, symbols):
    """Master_Data ટેબમાં GOOGLEFINANCE દ્વારા 52W Low, Avg Vol, Market Cap અને 52W High મેળવે છે"""
    try:
        master_ws = spreadsheet.worksheet(MASTER_TAB)
    except gspread.exceptions.WorksheetNotFound:
        master_ws = spreadsheet.add_worksheet(title=MASTER_TAB, rows="3100", cols="6")
    
    existing_data = master_ws.get_all_values()
    if len(existing_data) < len(symbols):
        master_rows = [["Symbol", "52W_Low", "Avg_Vol_20D", "Market_Cap_Cr", "52W_High", "Sector"]]
        for idx, sym in enumerate(symbols, start=2):
            f_low = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "low52"), 0)'
            f_vol = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "volumeavg"), 0)'
            f_mcap = f'=IFERROR(ROUND(GOOGLEFINANCE("NSE:"&A{idx}, "marketcap")/10000000, 0), 0)'
            f_high = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "high52"), 0)'
            master_rows.append([sym, f_low, f_vol, f_mcap, f_high, "NSE"])
        master_ws.clear()
        master_ws.update(range_name="A1", values=master_rows, value_input_option="USER_ENTERED")
        return {}
    
    master_map = {}
    for row in existing_data[1:]:
        if len(row) >= 6:
            try:
                low52 = float(row[1]) if row[1] not in ("", "#N/A", "Loading...") else 0.0
                avg_vol = float(row[2]) if row[2] not in ("", "#N/A", "Loading...") else 0.0
                mcap = float(row[3]) if row[3] not in ("", "#N/A", "Loading...") else 0.0
                high52 = float(row[4]) if row[4] not in ("", "#N/A", "Loading...") else 0.0
                sec = row[5] if row[5] else "NSE"
                master_map[row[0]] = (low52, avg_vol, mcap, high52, sec)
            except ValueError:
                master_map[row[0]] = (0.0, 0.0, 0.0, 0.0, "NSE")
    return master_map

def main():
    if not is_market_open():
        return

    client = get_gspread_client()
    
    # 1. જૂની શીટમાંથી Access Token વાંચો
    token_sheet = client.open(TOKEN_SHEET_NAME).worksheet(TOKEN_TAB_NAME)
    access_token = token_sheet.acell(TOKEN_CELL).value.strip()

    # 2. સ્ટોક્સ અને ઈન્ડાઈસીસનો ડેટા લાવો
    stocks_df = get_nse_instruments()
    stock_keys = stocks_df['instrument_key'].tolist()
    index_keys = [k for _, k in TOP_INDICES]
    
    all_quotes = fetch_market_quotes(index_keys + stock_keys, access_token)

    spreadsheet = client.open(NEW_SHEET_NAME)
    symbols_list = stocks_df['trading_symbol'].tolist()
    master_map = sync_master_tab(spreadsheet, symbols_list)

    # 3. Row 1-2 (Sector Indices) અને Row 6 (NIFTY_50 લાઈવ) અપડેટ કરો
    ist_time = (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).strftime("%I:%M:%S %p")
    row1_titles = ["Updated"]
    row2_values = [ist_time]
    nifty_live_text = ""
    nifty_chg_text = ""

    for name, key in TOP_INDICES:
        q_idx = all_quotes.get(key.replace("|", ":")) or {}
        ohlc_i = q_idx.get("ohlc") or {}
        ltp_i = q_idx.get("last_price") or 0
        close_i = ohlc_i.get("close") or 0
        diff_i = round(ltp_i - close_i, 2) if close_i > 0 else 0
        chg_i = round((diff_i / close_i) * 100, 2) if close_i > 0 else 0
        
        row1_titles.append(name)
        row2_values.append(f"{ltp_i}\n{diff_i} ({chg_i}%)")
        if name == "NIFTY":
            nifty_live_text = ltp_i
            nifty_chg_text = f"{diff_i} ({chg_i}%)"

    # 4. Row 8 થી નીચેનો મુખ્ય સ્ટોક ડેટા (A થી P કોલમ - 16 કોલમ)
    stock_rows = []
    for _, row in stocks_df.iterrows():
        sym = row['trading_symbol']
        fno_type = row['FNO']
        q = all_quotes.get(f"NSE_EQ:{sym}")
        if not q:
            continue

        ohlc = q.get("ohlc") or {}
        ltp = q.get("last_price") or 0
        prev_close = ohlc.get("close") or 0
        open_p = ohlc.get("open") or 0
        high_p = ohlc.get("high") or 0
        low_p = ohlc.get("low") or 0
        vol = q.get("volume") or 0

        if prev_close == 0:
            continue

        chg_pct = round(((ltp - prev_close) / prev_close) * 100, 2)
        recovery_pct = round(((ltp - low_p) / (high_p - low_p)) * 100, 2) if high_p != low_p else 0
        traded_val_cr = round((ltp * vol) / 10000000, 0)  # કરોડમાં ટ્રેડેડ વેલ્યુ

        low_52w, avg_vol_20d, mcap_cr, high_52w, sector_name = master_map.get(sym, (0.0, 0.0, 0.0, 0.0, "NSE"))
        rec_52w_pct = round(((ltp - low_52w) / low_52w) * 100, 2) if low_52w > 0 else 0
        vol_x = round(vol / avg_vol_20d, 1) if avg_vol_20d > 0 else 0

        # OPEN=HIGH/LOW લોજિક
        open_status = "-"
        if low_p > 0 and abs(open_p - low_p) / low_p <= 0.001:
            open_status = "OPEN = LOW"
        elif high_p > 0 and abs(open_p - high_p) / high_p <= 0.001:
            open_status = "OPEN = HIGH"

        # SUPER STRONG લોજિક
        is_strong = (chg_pct >= 3.0 and recovery_pct >= 85 and (vol_x >= 1.5 or vol_x == 0))
        super_strong = "SUPER STRONG" if is_strong else "Watch"

        # WEEKLY BREAKOUT (52W High બ્રેકઆઉટ નજીક અથવા પાર)
        wk_breakout = "🚀 52W BREAKOUT" if (high_52w > 0 and ltp >= high_52w * 0.99) else "-"

        stock_rows.append([
            fno_type,               # A: FNO / CASH
            f"{rec_52w_pct}%",      # B: 52WLOW TO RECOVER
            sector_name,            # C: Sector
            sym,                    # D: Stock
            ltp,                    # E: Price
            open_p,                 # F: Open
            high_p,                 # G: High
            low_p,                  # H: Low
            f"{chg_pct}%",          # I: Change %
            recovery_pct,           # J: Recovery %
            vol_x,                  # K: Volume (X)
            traded_val_cr,          # L: Treaded Value(CR.)
            open_status,            # M: OPEN=HIGH/LOW
            mcap_cr,                # N: Market Cap
            super_strong,           # O: SUPER STRONG
            wk_breakout,            # P: WEEKLY BREAKOUT
            chg_pct                 # Sorting માટે (શીટમાં નહીં લખાય)
        ])

    # Change % મુજબ ઉતરતા ક્રમમાં સોર્ટ કરો અને છેલ્લો હેલ્પર કોલમ કાઢી નાખો
    stock_rows.sort(key=lambda x: x[16], reverse=True)
    clean_stock_rows = [r[:16] for r in stock_rows]

    target_ws = spreadsheet.worksheet(DASHBOARD_TAB)
    
    # 1. Row 1-2 (Sector Indices) અપડેટ કરો
    target_ws.update(range_name="A1:H2", values=[row1_titles, row2_values])
    
    # 2. Row 6 માં NIFTY_50 લાઈવ ભાવ અને સમય અપડેટ કરો
    target_ws.update(range_name="C6:F6", values=[["NIFTY_50", nifty_live_text, nifty_chg_text, ist_time]])

    # 3. માત્ર A8:P3050 રેન્જ ક્લિયર કરીને અપડેટ કરો (જેથી Row 7 ના હેડર અને કલર સુરક્ષિત રહે!)
    target_ws.batch_clear(["A8:P3050"])
    target_ws.update(range_name="A8", values=clean_stock_rows)
    
    print(f"✅ Updated {len(clean_stock_rows)} stocks in custom dashboard layout!")

if __name__ == "__main__":
    main()
