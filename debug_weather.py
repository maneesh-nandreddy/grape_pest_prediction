import xarray as xr
import pandas as pd
import numpy as np
from datetime import datetime

dataset = xr.open_dataset(r'weather_cache/20260701.nc')
params = dataset.sel(Latitude=19.9975, Longitude=73.7898, method='nearest')
daily = params.to_dataframe()
daily.index = pd.to_datetime(daily.index)
daily = daily.sort_index()
# RH is already in the dataset, but let's also compute from min/max
daily['RH_computed'] = (daily['RH_min'] + daily['RH_max']) / 2

print("=== All columns in dataset ===")
print(list(daily.columns))
print()

print("=== Full daily data (relevant cols) ===")
subset_cols = [c for c in ['Rainfall','Tmin','Tmax','RH','RH_min','RH_max','RH_computed','Wind_max','Wind_Speed','SunSD'] if c in daily.columns]
print(daily[subset_cols].to_string())
print()

print("=== Last 7 days summary from current date NC file ===")
daily['RH'] = daily['RH_computed']  # override with computed
print(daily.tail(7)[['Rainfall','Tmin','Tmax','RH','Wind_max','SunSD']].to_string())
print()

print("=== Last 7 days aggregated ===")
print(f'Rainfall sum: {daily["Rainfall"].iloc[-7:].sum():.2f}')
print(f'Tmin mean: {daily["Tmin"].iloc[-7:].mean():.2f}')
print(f'Tmax mean: {daily["Tmax"].iloc[-7:].mean():.2f}')
print(f'RH mean: {daily["RH"].iloc[-7:].mean():.2f}')
print(f'Wind_max mean: {daily["Wind_max"].iloc[-7:].mean():.2f}')
print(f'SunSD mean: {daily["SunSD"].iloc[-7:].mean():.2f}')
dataset.close()

# Also check the past days cache files
print("\n\n=== Checking past cache files for 0th index data ===")
from pathlib import Path
cache_dir = Path('weather_cache')
for f in sorted(cache_dir.glob('202606*.nc')):
    try:
        ds = xr.open_dataset(f)
        p = ds.sel(Latitude=19.9975, Longitude=73.7898, method='nearest')
        df = p.to_dataframe()
        df.index = pd.to_datetime(df.index)
        df = df.sort_index()
        df['RH'] = (df['RH_min'] + df['RH_max']) / 2
        date_str = f.stem
        print(f"\n--- {date_str} ---")
        print(f"  Shape: {df.shape}")
        print(f"  First row (0th index):")
        sunsd_col = 'SunSD' if 'SunSD' in df.columns else 'SSH' if 'SSH' in df.columns else 'N/A'
        sunsd_val = df[sunsd_col].iloc[0] if sunsd_col != 'N/A' else 'N/A'
        print(f"    Rainfall={df['Rainfall'].iloc[0]:.2f}, Tmin={df['Tmin'].iloc[0]:.1f}, Tmax={df['Tmax'].iloc[0]:.1f}, RH={df['RH'].iloc[0]:.1f}, Wind_max={df['Wind_max'].iloc[0]:.1f}, SunSD={sunsd_val}")
        ds.close()
    except Exception as e:
        print(f"Error processing {f}: {e}")