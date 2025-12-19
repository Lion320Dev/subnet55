import time
import random
import os
import pickle
import json
from typing import Tuple, Dict

import bittensor as bt
import pandas as pd

from precog.protocol import Challenge
from precog.utils.cm_data import CMData
from precog.utils.timestamp import get_before, to_datetime, to_str


def load_max_price_ranges() -> Dict[str, float]:
    """
    Load maximum price ranges from configuration file.
    Returns a dictionary with asset names as keys and max ranges as values.
    """
    try:
        # Get the directory where this script is located
        script_dir = os.path.dirname(os.path.abspath(__file__))
        config_file = os.path.join(script_dir, "price_ranges.json")
        
        if os.path.exists(config_file):
            with open(config_file, 'r') as f:
                ranges = json.load(f)
            bt.logging.debug(f"Loaded max price ranges from {config_file}: {ranges}")
            return ranges
        else:
            bt.logging.warning(f"Price ranges config file not found at {config_file}, using defaults")
            # Fallback to default values if file doesn't exist
            return {
                "btc": 800.0,
                "eth": 60.0,
                "tao_bittensor": 10.0,
                "default": 50.0
            }
    except Exception as e:
        bt.logging.error(f"Failed to load max price ranges: {e}")
        # Fallback to default values on error
        return {
            "btc": 800.0,
            "eth": 60.0,
            "tao_bittensor": 10.0,
            "default": 50.0
        }


def get_cache_file_path(timestamp: str) -> str:
    """Generate cache file path based on timestamp"""
    cache_dir = "data_cache"
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.join(cache_dir, f"cm_data_{timestamp}.pkl")


def save_data_to_cache(timestamp: str, data: pd.DataFrame) -> None:
    """Save data to cache file"""
    try:
        cache_file = get_cache_file_path(timestamp)
        with open(cache_file, 'wb') as f:
            pickle.dump(data, f)
        bt.logging.debug(f"Data saved to cache: {cache_file}")
    except Exception as e:
        bt.logging.error(f"Failed to save data to cache: {e}")


def load_data_from_cache(timestamp: str) -> pd.DataFrame:
    """Load data from cache file"""
    try:
        cache_file = get_cache_file_path(timestamp)
        if os.path.exists(cache_file):
            with open(cache_file, 'rb') as f:
                data = pickle.load(f)
            bt.logging.debug(f"Data loaded from cache: {cache_file}")
            return data
        else:
            bt.logging.debug(f"Cache file not found: {cache_file}")
            return pd.DataFrame()
    except Exception as e:
        bt.logging.error(f"Failed to load data from cache: {e}")
        return pd.DataFrame()


def compute_predicted_from_range(
    current_price: float, historical_prices: pd.Series, asset: str = "btc"
) -> Tuple[float, Tuple[float, float]]:
    """
    Compute predicted price using last-hour range and return (predicted_price, (lower, upper)).
    The price range is capped by the maximum allowed range for the asset.

    predicted_price = current_price ± min(historical_range, max_allowed_range), randomly choosing direction.
    interval = sorted([current_price, predicted_price])
    """
    try:
        if historical_prices.empty:
            bt.logging.warning(f"No historical data for {asset}; cannot compute range. Using identity interval.")
            return current_price, (current_price, current_price)

        # Range over the provided (1s) history window
        max_p = float(historical_prices.max())
        min_p = float(historical_prices.min())
        historical_range = max_p - min_p

        # Get maximum allowed range for this asset (absolute dollar value)
        # Load ranges from file every time to ensure we have the latest values
        max_price_ranges = load_max_price_ranges()
        max_allowed_range = max_price_ranges.get(asset.lower(), max_price_ranges["default"])

        # Use the smaller of historical range and maximum allowed range
        price_range = min(historical_range, max_allowed_range)

        if price_range <= 0:
            predicted = current_price
            adjusted_price_range = price_range
        else:
            # Add a random value within ±5% of the price_range
            random_variation = random.uniform(-0.05, 0.05) * price_range
            adjusted_price_range = price_range + random_variation
            
            direction = random.choice(["add", "sub"])
            if direction == "add":
                predicted = current_price + adjusted_price_range
            else:
                predicted = current_price - adjusted_price_range

            bt.logging.debug(f"{asset}: Random direction chosen = {direction}")

        lower, upper = (predicted, current_price) if predicted < current_price else (current_price, predicted)

        bt.logging.debug(
            f"{asset}: current=${current_price:.2f}, max=${max_p:.2f}, min=${min_p:.2f}, "
            f"historical_range=${historical_range:.2f}, max_allowed=${max_allowed_range:.2f}, "
            f"base_range=${price_range:.2f}, adjusted_range=${adjusted_price_range:.2f}, predicted=${predicted:.2f}, interval=[${lower:.2f}, ${upper:.2f}]"
        )
        return predicted, (lower, upper)

    except Exception as e:
        bt.logging.error(f"Error computing predicted range for {asset}: {e}")
        return current_price, (current_price, current_price)


async def forward_async(synapse: Challenge, cm: CMData) -> Challenge:
    total_start_time = time.perf_counter()

    raw_assets = synapse.assets if hasattr(synapse, "assets") else ["btc"]
    assets = [asset.lower() for asset in raw_assets]

    bt.logging.info(
        f"👈 Received prediction request from: {synapse.dendrite.hotkey} for {assets} at timestamp: {synapse.timestamp}"
    )

    provided_timestamp = to_datetime(synapse.timestamp)
    start_timestamp = get_before(synapse.timestamp, hours=1, minutes=0, seconds=0)

    # Check if data exists in cache for this timestamp
    all_data = load_data_from_cache(synapse.timestamp)
    
    if all_data.empty:
        bt.logging.info(f"No cached data found for timestamp {synapse.timestamp}, fetching from API...")
        all_data = cm.get_CM_ReferenceRate(
            assets=assets,
            start=to_str(start_timestamp),
            end=to_str(provided_timestamp),
            frequency="1s",
        )
        # Save the fetched data to cache
        if not all_data.empty:
            save_data_to_cache(synapse.timestamp, all_data)
            bt.logging.info(f"Data cached for timestamp {synapse.timestamp}")
    else:
        bt.logging.info(f"Using cached data for timestamp {synapse.timestamp}")

    predictions = {}
    intervals = {}

    if not all_data.empty:
        for asset in assets:
            asset_data = all_data[all_data["asset"] == asset]

            if not asset_data.empty:
                current_price = float(asset_data["ReferenceRateUSD"].iloc[-1])
                hist = asset_data["ReferenceRateUSD"]

                predicted_price, (lower, upper) = compute_predicted_from_range(current_price, hist, asset)

                predictions[asset] = predicted_price
                intervals[asset] = [lower, upper]

                bt.logging.info(
                    f"{asset}: Current=${current_price:.2f} | Predicted=${predicted_price:.2f} | "
                    f"Interval=[${lower:.2f}, ${upper:.2f}]"
                )
            else:
                bt.logging.warning(f"No data for {asset} in response")

    synapse.predictions = predictions
    synapse.intervals = intervals

    total_time = time.perf_counter() - total_start_time
    bt.logging.debug(f"⏱️ Total forward call took: {total_time:.3f} seconds")

    if synapse.predictions:
        bt.logging.success(f"Predictions complete for {list(predictions.keys())}")
    else:
        bt.logging.info("No predictions for this request.")
    return synapse


async def forward(synapse: Challenge, cm: CMData) -> Challenge:
    """Async forward function for handling predictions"""
    return await forward_async(synapse, cm)
