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

# અત્યારે ટેસ્ટ કરવા માટે True રાખ્યું છે. ટેસ્ટ થઈ જાય એટલે False કરી દેજો જેથી માત્ર માર્કેટ ટાઈમમાં જ ચાલે.
TEST_MODE = True 

SECTOR_INDICES = {
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "NIFTY BANK": "NSE_INDEX|Nifty Bank",
    "NIFTY IT": "NSE_INDEX|Nifty IT",
    "NIFTY AUTO": "NSE_INDEX|Nifty Auto",
    "NIFTY PHARMA": "NSE_INDEX|Nifty Pharma",
    "NIFTY METAL": "NSE_INDEX|Nifty Metal",
    "NIFTY FMCG": "NSE_INDEX|Nifty FMCG",
    "NIFTY ENERGY": "NSE_INDEX|Nifty Energy"
}
# ==========================================

def is_market_open():
    if TEST_MODE:
        return True
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    mins = ist_now.hour * 60 + ist_now.minute
    # સોમ-શુક્ર (0-4), સવારે 9:15 (555) થી 3:35 (935) IST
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
    
    # ETF અને લિક્વિડ ફંડ્સ ફિલ્ટર કરીને દૂર કરવા
    exclude_keywords = ('ETF', 'BEES', 'LIQUID', 'GOLD', 'SILVER', 'NIFTY', 'SENSEX', 'GILT')
    eq_df = eq_df[~eq_df['trading_symbol'].str.endswith(exclude_keywords)]
    eq_df = eq_df[~eq_df['name'].str.contains('ETF|FUND|INDEX', case=False, na=False)]
    
    fno_symbols = set(df[df['segment'] == 'NSE_FO']['underlying_symbol'].dropna().unique())
    eq_df['FNO'] = eq_df['trading_symbol'].apply(lambda x: "YES" if x in fno_symbols else "NO")
    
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
    """GOOGLEFINANCE દ્વારા 52W Low અને 20-Day Avg Volume મેળવવા માટે Master_Data ટેબ મેનેજ કરે છે"""
    try:
        master_ws = spreadsheet.worksheet(MASTER_TAB)
    except gspread.exceptions.WorksheetNotFound:
        master_ws = spreadsheet.add_worksheet(title=MASTER_TAB, rows="3100", cols="4")
    
    existing_data = master_ws.get_all_values()
    # જો Master_Data ખાલી હોય અથવા સ્ટોક્સ ઓછા હોય તો ફોર્મ્યુલા સેટ કરો
    if len(existing_data) < len(symbols):
        master_rows = [["Symbol", "52W_Low", "Avg_Vol_20D"]]
        for idx, sym in enumerate(symbols, start=2):
            f_low = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "low52"), 0)'
            f_vol = f'=IFERROR(GOOGLEFINANCE("NSE:"&A{idx}, "volumeavg"), 0)'
            master_rows.append([sym, f_low, f_vol])
        master_ws.clear()
        master_ws.update(range_name="A1", values=master_rows, value_input_option="USER_ENTERED")
        return {}
    
    # Master_Data માંથી ગણતરી થયેલી વેલ્યુ વાંચો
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

    # 2. સ્ટોક્સ અને સેક્ટર ઈન્ડાઈસીસનું લિસ્ટ તૈયાર કરો
    stocks_df = get_nse_instruments()
    stock_keys = stocks_df['instrument_key'].tolist()
    index_keys = list(SECTOR_INDICES.values())
    
    all_quotes = fetch_market_quotes(index_keys + stock_keys, access_token)

    spreadsheet = client.open(NEW_SHEET_NAME)
    symbols_list = stocks_df['trading_symbol'].tolist()
    master_map = sync_master_tab(spreadsheet, symbols_list)

    # 3. ઉપરના ભાગમાં Sector Indices ટેબલ બનાવો (Rows 1-3)
    ist_time = (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).strftime("%d-%b %H:%M IST")
    idx_headers = ["📊 SECTOR INDICES", f"Updated: {ist_time}"]
    idx_prices = ["Live Price", "-"]
    idx_changes = ["Change %", "-"]

    for idx_name, idx_key in SECTOR_INDICES.items():
        # Upstox response key ફોર્મેટ: NSE_INDEX:Nifty 50
        resp_key = idx_key.replace("|", ":")
        q_idx = all_quotes.get(resp_key) or {}
        ohlc_idx = q_idx.get("ohlc") or {}
        ltp_i = q_idx.get("last_price") or 0
        close_i = ohlc_idx.get("close") or 0
        chg_i = round(((ltp_i - close_i) / close_i) * 100, 2) if close_i > 0 else 0
        
        idx_headers.append(idx_name)
        idx_prices.append(ltp_i)
        idx_changes.append(f"{chg_i}%")

    # 4. મુખ્ય સ્ટોક સ્ક્રીનર ટેબલ બનાવો (Row 5 થી શરૂ થશે)
    stock_headers = [
        "Symbol", "FNO", "Price", "Change %", "Volume", 
        "Volume X", "Day Recovery %", "52W Low", "52W Low Rec %", 
        "OPEN=LOW/HIGH", "SUPER STRONG"
    ]

    stock_rows = []
    for _, row in stocks_df.iterrows():
        sym = row['trading_symbol']
        fno = row['FNO']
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
        day_rec_pct = round(((ltp - low_p) / (high_p - low_p)) * 100, 2) if high_p != low_p else 0
        
        # Master Data માંથી 52W Low અને Volume X ની ગણતરી
        low_52w, avg_vol_20d = master_map.get(sym, (0.0, 0.0))
        vol_x = round(vol / avg_vol_20d, 2) if avg_vol_20d > 0 else 0
        rec_52w_pct = round(((ltp - low_52w) / low_52w) * 100, 2) if low_52w > 0 else 0

        # Open = Low / High ચેક
        open_status = "-"
        if low_p > 0 and abs(open_p - low_p) / low_p <= 0.001:
            open_status = "OPEN = LOW"
        elif high_p > 0 and abs(open_p - high_p) / high_p <= 0.001:
            open_status = "OPEN = HIGH"

        # Super Strong લોજિક (Change >= 3%, Day Recovery >= 85%, અને Volume X >= 1.5x)
        is_strong = (chg_pct >= 3.0 and day_rec_pct >= 85 and (vol_x >= 1.5 or vol_x == 0))
        super_strong = "🔥 STRONG" if is_strong else "-"

        stock_rows.append([
            sym, fno, ltp, chg_pct, vol, 
            f"{vol_x}x" if vol_x > 0 else "-", 
            day_rec_pct, low_52w, rec_52w_pct, 
            open_status, super_strong
        ])

    # Change % મુજબ ઉતરતા ક્રમમાં (Top Gainers સૌથી ઉપર) ગોઠવો
    stock_rows.sort(key=lambda x: x[3], reverse=True)

    # બધો ડેટા ભેગો કરીને શીટ અપડેટ કરો
    final_output = [
        idx_headers,
        idx_prices,
        idx_changes,
        [],  # ખાલી લાઈન
        stock_headers
    ] + stock_rows

    target_ws = spreadsheet.worksheet(DASHBOARD_TAB)
    target_ws.clear()
    target_ws.update(range_name="A1", values=final_output)
    print(f"✅ Updated {len(stock_rows)} stocks & Sector Indices successfully!")

if __name__ == "__main__":
    main()
