import streamlit as st
import pandas as pd
import time
from datetime import datetime, timedelta
from dhanhq import dhanhq

# --- UI Configuration ---
st.set_page_config(page_title="Indian Stock Screener", layout="wide")
st.title("📈 Advanced NSE Stock Screener")
st.markdown("Filter all NSE stocks by Market Cap, EMAs, Reversals, and Volume Turnover using DhanHQ.")

# --- Sidebar Controls ---
st.sidebar.header("1. API Credentials")
client_id = st.sidebar.text_input("Dhan Client ID", type="password")
access_token = st.sidebar.text_input("Dhan Access Token", type="password")

st.sidebar.header("2. Fundamental Filters")
st.sidebar.info("Upload a CSV with 'Symbol' and 'MarketCap' columns.")
uploaded_file = st.sidebar.file_uploader("Upload Market Cap CSV", type=['csv'])
min_mcap = st.sidebar.number_input("Minimum Market Cap (Cr)", value=1000)

st.sidebar.header("3. Liquidity Filters (14-Day)")
min_avg_vol = st.sidebar.number_input("Min 14-Day Avg Volume", value=500000, step=100000)
min_turnover = st.sidebar.number_input("Min 14-Day Turnover (₹)", value=10000000, step=1000000, help="14-Day Avg Volume * Current Price")

st.sidebar.header("4. EMA Filters")
ema_lengths = st.sidebar.multiselect("Select EMA Lengths (Price must be > EMA)", [9, 21, 50, 200], default=[9, 21, 50, 200])
ema_source = st.sidebar.selectbox("EMA Source Price", ["Close", "Open", "Low"])

st.sidebar.header("5. Reversal Settings")
reversal_pct = st.sidebar.slider("Reversal Range %", min_value=10, max_value=50, value=40, step=5)
check_daily_reversal = st.sidebar.checkbox("Check Daily Reversal", value=True)
check_hourly_reversal = st.sidebar.checkbox("Check Hourly Reversal", value=False)

st.sidebar.header("6. Run")
run_button = st.sidebar.button("Run Full Scan", type="primary")

# --- Helper Functions ---
@st.cache_data(ttl=86400)
def get_dhan_master_list():
    """Fetch all NSE Equity instruments from Dhan."""
    dhan_csv_url = "https://images.dhan.co/api-data/api-scrip-master.csv"
    try:
        dhan_df = pd.read_csv(dhan_csv_url, low_memory=False)
        nse_eq = dhan_df[(dhan_df['SEM_EXM_EXCH_ID'] == 'NSE') & (dhan_df['SEM_INSTRUMENT_NAME'] == 'EQUITY')]
        return nse_eq[['SEM_TRADING_SYMBOL', 'SEM_SMST_SECURITY_ID']]
    except Exception:
        st.error("Failed to load Dhan Master List.")
        return pd.DataFrame()

def calculate_ema(df, lengths, source):
    col = source.lower()
    for length in lengths:
        df[f'EMA_{length}'] = df[col].ewm(span=length, adjust=False).mean()
    return df

def check_reversal(df, pct):
    if len(df) < 2: return False
    prev_candle, curr_candle = df.iloc[-2], df.iloc[-1]
    threshold = pct / 100.0
    
    prev_range = prev_candle['high'] - prev_candle['low']
    if prev_range == 0: return False
    prev_condition = prev_candle['close'] <= (prev_candle['low'] + (prev_range * threshold))
    
    curr_range = curr_candle['high'] - curr_candle['low']
    if curr_range == 0: return False
    curr_condition = curr_candle['close'] >= (curr_candle['high'] - (curr_range * threshold))
    
    return prev_condition and curr_condition

# --- Main App Logic ---
if run_button:
    if not client_id or not access_token:
        st.error("Please enter your Dhan API credentials.")
        st.stop()
        
    if uploaded_file is None:
        st.error("Please upload a CSV containing Market Cap data to proceed.")
        st.stop()

    # Process fundamental CSV
    mcap_df = pd.read_csv(uploaded_file)
    if 'Symbol' not in mcap_df.columns or 'MarketCap' not in mcap_df.columns:
        st.error("CSV must contain exactly 'Symbol' and 'MarketCap' columns.")
        st.stop()
        
    filtered_mcap = mcap_df[mcap_df['MarketCap'] >= min_mcap]
    target_symbols = filtered_mcap['Symbol'].str.upper().tolist()
    
    dhan_master = get_dhan_master_list()
    matched_stocks = dhan_master[dhan_master['SEM_TRADING_SYMBOL'].isin(target_symbols)]
    mapping = dict(zip(matched_stocks['SEM_SMST_SECURITY_ID'].astype(str), matched_stocks['SEM_TRADING_SYMBOL']))
    
    st.info(f"Market Cap filter applied. Fetching data for {len(mapping)} stocks. This may take a few minutes due to API limits...")
    
    dhan = dhanhq(client_id, access_token)
    
    to_date = datetime.today().strftime('%Y-%m-%d')
    from_date_daily = (datetime.today() - timedelta(days=300)).strftime('%Y-%m-%d') 
    from_date_hourly = (datetime.today() - timedelta(days=10)).strftime('%Y-%m-%d')
    
    results = []
    progress_bar = st.progress(0)
    status_text = st.empty()
    total_stocks = len(mapping)
    
    for i, (sec_id, symbol) in enumerate(mapping.items()):
        status_text.text(f"Scanning {symbol} ({i+1}/{total_stocks})...")
        progress_bar.progress((i + 1) / total_stocks)
        
        try:
            # 1. Fetch Daily Historical Data
            daily_req = dhan.historical_daily_data(
                security_id=sec_id, exchange_segment='NSE_EQ', instrument_type='EQUITY',
                from_date=from_date_daily, to_date=to_date
            )
            time.sleep(0.12) # Rate limit protection
            
            if daily_req['status'] != 'success' or not daily_req.get('data', {}).get('close'):
                continue
                
            daily_df = pd.DataFrame(daily_req['data'])
            
            # 2. Volume & Turnover Logic
            daily_df['Avg_Vol_14'] = daily_df['volume'].rolling(window=14).mean()
            latest_daily = daily_df.iloc[-1]
            
            avg_vol_14 = latest_daily['Avg_Vol_14']
            turnover_14 = avg_vol_14 * latest_daily['close']
            
            # Filter by Liquidity
            if pd.isna(avg_vol_14) or avg_vol_14 < min_avg_vol or turnover_14 < min_turnover:
                continue

            # 3. EMA Logic
            if ema_lengths:
                daily_df = calculate_ema(daily_df, ema_lengths, ema_source)
                latest_daily = daily_df.iloc[-1] # Refresh after adding columns
                
            ema_passed = all(latest_daily['close'] >= latest_daily[f'EMA_{length}'] for length in ema_lengths)
            if not ema_passed: continue
                
            # 4. Daily Reversal Logic
            daily_reversal_passed = check_reversal(daily_df, reversal_pct) if check_daily_reversal else True
            if check_daily_reversal and not daily_reversal_passed: continue

            # 5. Hourly Reversal Logic
            hourly_reversal_passed = True
            if check_hourly_reversal:
                hourly_req = dhan.intraday_minute_data(
                    security_id=sec_id, exchange_segment='NSE_EQ', instrument_type='EQUITY',
                    interval="60", from_date=from_date_hourly, to_date=to_date
                )
                time.sleep(0.12)
                
                if hourly_req['status'] == 'success' and hourly_req.get('data', {}).get('close'):
                    hourly_df = pd.DataFrame(hourly_req['data'])
                    hourly_reversal_passed = check_reversal(hourly_df, reversal_pct)
                else:
                    hourly_reversal_passed = False

            if check_hourly_reversal and not hourly_reversal_passed: continue
                
            # Record Passing Result
            mcap_value = filtered_mcap[filtered_mcap['Symbol'] == symbol]['MarketCap'].values[0]
            result_data = {
                "Symbol": symbol,
                "LTP": round(latest_daily['close'], 2),
                "Turnover 14D (₹ Cr)": round(turnover_14 / 10000000, 2), # Convert to Crores
                "Avg Vol 14D": int(avg_vol_14),
                "Market Cap (Cr)": mcap_value,
                "Daily Rev": "Yes" if daily_reversal_passed else "N/A",
                "Hourly Rev": "Yes" if hourly_reversal_passed else "N/A"
            }
            results.append(result_data)

        except Exception as e:
            pass 
            
    status_text.text("Scan Complete!")
    
    # --- Output ---
    if results:
        st.success(f"Found {len(results)} stocks matching all criteria.")
        st.dataframe(pd.DataFrame(results), use_container_width=True)
    else:
        st.warning("No stocks matched your strict liquidity, EMA, and reversal criteria.")
