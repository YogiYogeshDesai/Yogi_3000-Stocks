import os
import json
import gzip
import io
import requests
import pandas as pd
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import datetime as dt

# ================= CONFIG =================
TOKEN_SHEET_NAME = "Upstox_Option_Chain"
TOKEN_TAB_NAME = "CurrentExp.Dec15"
TOKEN_CELL = "B1"

NEW_SHEET_NAME = "Yogi_3000_Screener"
DASHBOARD_TAB = "Dashboard"
# ==========================================

def is_market_open():
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    mins = ist_now.hour * 60 + ist_now.minute
    # સોમ-શુક્ર, સવારે 9:15 (555) થી 3:35 (935) IST
    if ist_now.weekday() >= 5 or mins < 555 or mins > 935:
        print("⏸️ Market closed. Skipping update.")
        return False
    return True

def get_gspread_client():
    scope = ["https://google.com", "https://googleapis.com"]
    creds_json = os.environ.get("GCP_CREDENTIALS")
    creds_dict = json.loads(creds_json)
    creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
    return gspread.authorize(creds)

def get_nse_instruments():
    url = "https://upstox.com"
    res = requests.get(url)
    with gzip.GzipFile(fileobj=io.BytesIO(res.content)) as f:
        data = json.loads(f.read().decode("utf-8"))
    
    df = pd.DataFrame(data)
    eq_df = df[(df['segment'] == 'NSE_EQ') & (df['instrument_type'] == 'EQ')].copy()
    
    fno_symbols = set(df[df['segment'] == 'NSE_FO']['underlying_symbol'].dropna().unique())
    eq_df['FNO'] = eq_df['trading_symbol'].apply(lambda x: "YES" if x in fno_symbols else "NO")
    
    return eq_df[['instrument_key', 'trading_symbol', 'FNO']].head(3000)

def fetch_market_quotes(instrument_keys, access_token):
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}"
    }
    all_quotes = {}
    batch_size = 500
    for i in range(0, len(instrument_keys), batch_size):
        batch = instrument_keys[i:i + batch_size]
        keys_str = ",".join(batch)
        url = f"https://upstox.com{keys_str}"
        resp = requests.get(url, headers=headers).json()
        if resp.get("status") == "success":
            all_quotes.update(resp.get("data", {}))
    return all_quotes

def main():
    if not is_market_open():
        return

    client = get_gspread_client()
    
    # જૂની શીટમાંથી Access Token વાંચો
    token_sheet = client.open(TOKEN_SHEET_NAME).worksheet(TOKEN_TAB_NAME)
    access_token = token_sheet.acell(TOKEN_CELL).value.strip()

    stocks_df = get_nse_instruments()
    keys = stocks_df['instrument_key'].tolist()
    quotes = fetch_market_quotes(keys, access_token)

    rows = [[
        "Symbol", "Sector", "FNO", "Price", "Change %", 
        "Volume", "Volume X", "Recovery %", "OPEN=LOW/HIGH", "SUPER STRONG"
    ]]

    for _, row in stocks_df.iterrows():
        sym = row['trading_symbol']
        fno = row['FNO']
        q = quotes.get(f"NSE_EQ:{sym}")
        if not q:
            continue

        ohlc = q.get("ohlc", {})
        ltp = q.get("last_price", 0)
        prev_close = ohlc.get("close", 0)
        open_p = ohlc.get("open", 0)
        high_p = ohlc.get("high", 0)
        low_p = ohlc.get("low", 0)
        vol = q.get("volume", 0)

        if prev_close == 0 or high_p == low_p:
            continue

        chg_pct = round(((ltp - prev_close) / prev_close) * 100, 2)
        recovery_pct = round(((ltp - low_p) / (high_p - low_p)) * 100, 2)
        
        open_status = "-"
        if low_p > 0 and abs(open_p - low_p) / low_p <= 0.001:
            open_status = "OPEN = LOW"
        elif high_p > 0 and abs(open_p - high_p) / high_p <= 0.001:
            open_status = "OPEN = HIGH"

        super_strong = "🔥 STRONG" if (chg_pct >= 3.0 and recovery_pct >= 85) else "-"

        rows.append([
            sym, "NSE", fno, ltp, chg_pct, 
            vol, "-", recovery_pct, open_status, super_strong
        ])

    target_sheet = client.open(NEW_SHEET_NAME).worksheet(DASHBOARD_TAB)
    target_sheet.clear()
    target_sheet.update(range_name="A1", values=rows)
    print(f"✅ Updated {len(rows)-1} stocks successfully!")

if __name__ == "__main__":
    main()

