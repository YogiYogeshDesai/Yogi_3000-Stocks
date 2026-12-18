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

# સવારે 9:15 પછી False કરી દેજો જેથી માત્ર માર્કેટ ટાઈમમાં જ અપડેટ થાય
TEST_MODE = True 

# NSE ના તમામ મુખ્ય Sector Indices (Row 1-2 માટે)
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
    # માત્ર FNO સ્ટોક્સમાં જ "FNO" લખાશે, બાકીના બધા Blank ("") રહેશે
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
        url = base_url + keys_str
        resp = requests.get(url, headers=headers).json()
        if resp.get("status") == "success":
            all_quotes.update(resp.get("data", {}))
    return all_quotes

def sync_master_tab(spreadsheet, symbols):
    try:
        master_ws = spreadsheet.worksheet(MASTER_TAB)
    except gspread.exceptions.WorksheetNotFound:
        master_ws = spreadsheet.add_worksheet(title=MASTER_TAB, rows="3100", cols="4")
    
    existing_data = master_ws.get_all_values()
    if len(existing_data) < len(symbols):
        master_rows = [["Symbol", "52W_Low", "Avg_Vol_20D"]]
        for idx, sym in enumerate(symbols, start=2):
            f_low = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "low52"), 0)'
            f_vol = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "volumeavg"), 0)'
            master_rows.append([sym, f_low, f_vol])
        master_ws.clear()
        master_ws.update(range_name="A1", values=master_rows, value_input_option="USER_ENTERED")
        return {}
    
    master_map = {}
    for row in existing_data[1:]:
        if len(row) >= 3:
            try:
                low52 = float(row[1]) if row[1] not in ("", "#N/A", "Loading...") else 0.0
                avg_vol = float(row[2]) if row[2] not in ("", "#N/A", "Loading...") else 0.0
                master_map[row[0]] = (low52, avg_vol)
            except ValueError:
                master_map[row[0]] = (0.0, 0.0)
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

    # 3. Row 1-2 (તમામ Sector Indices) તૈયાર કરો
    ist_time = (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).strftime("%I:%M:%S %p")
    row1_titles = ["Updated"]
    row2_values = [ist_time]

    for name, key in TOP_INDICES:
        q_idx = all_quotes.get(key.replace("|", ":")) or {}
        ohlc_i = q_idx.get("ohlc") or {}
        ltp_i = q_idx.get("last_price") or 0
        close_i = ohlc_i.get("close") or 0
        diff_i = round(ltp_i - close_i, 2) if close_i > 0 else 0
        chg_i = round((diff_i / close_i) * 100, 2) if close_i > 0 else 0
        
        row1_titles.append(name)
        row2_values.append(f"{ltp_i}\n{diff_i} ({chg_i}%)")

    # 4. Row 7 ના તમારા 15 હેડર્સ
    headers_row7 = [[
        "FNO", "Symbol", "Price", "Open", "High", "Low", 
        "Change in Rs", "Change %", "Volume", "Volume X", 
        "Day Recovery %", "52W Low", "52W Low Rec %", 
        "OPEN=LOW/HIGH", "SUPER STRONG"
    ]]

    # 5. Row 8 થી નીચેનો ડેટા (15 કોલમ - A થી O)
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

        chg_rs = round(ltp - prev_close, 2)
        chg_pct = round((chg_rs / prev_close) * 100, 2)
        day_rec_pct = round(((ltp - low_p) / (high_p - low_p)) * 100, 2) if high_p != low_p else 0

        low_52w, avg_vol_20d = master_map.get(sym, (0.0, 0.0))
        vol_x = round(vol / avg_vol_20d, 1) if avg_vol_20d > 0 else 0
        rec_52w_pct = round(((ltp - low_52w) / low_52w) * 100, 2) if low_52w > 0 else 0

        open_status = "-"
        if low_p > 0 and abs(open_p - low_p) / low_p <= 0.001:
            open_status = "OPEN = LOW"
        elif high_p > 0 and abs(open_p - high_p) / high_p <= 0.001:
            open_status = "OPEN = HIGH"

        is_strong = (chg_pct >= 3.0 and day_rec_pct >= 85 and (vol_x >= 1.5 or vol_x == 0))
        super_strong = "🔥 STRONG" if is_strong else "-"

        stock_rows.append([
            fno_type,               # A: FNO (અથવા ખાલી)
            sym,                    # B: Symbol
            ltp,                    # C: Price
            open_p,                 # D: Open
            high_p,                 # E: High
            low_p,                  # F: Low
            chg_rs,                 # G: Change in Rs
            chg_pct,                # H: Change %
            vol,                    # I: Volume
            vol_x,                  # J: Volume X
            day_rec_pct,            # K: Day Recovery %
            low_52w,                # L: 52W Low
            rec_52w_pct,            # M: 52W Low Rec %
            open_status,            # N: OPEN=LOW/HIGH
            super_strong            # O: SUPER STRONG
        ])

    # Change % મુજબ ઉતરતા ક્રમમાં સોર્ટ કરો
    stock_rows.sort(key=lambda x: x[7], reverse=True)

    target_ws = spreadsheet.worksheet(DASHBOARD_TAB)
    
    # Row 1-2 (15 કોલમ: A1 થી O2) અપડેટ કરો
    target_ws.update(range_name="A1:O2", values=[row1_titles, row2_values])

    # Row 7 માં હેડર લખો
    target_ws.update(range_name="A7:O7", values=headers_row7)

    # A8:O3050 ક્લિયર કરીને A8 થી નવો ડેટા અપડેટ કરો
    target_ws.batch_clear(["A8:O3050"])
    target_ws.update(range_name="A8", values=stock_rows)
    
    print(f"✅ Updated {len(stock_rows)} stocks & 14 Sector Indices!")

if __name__ == "__main__":
    main()
