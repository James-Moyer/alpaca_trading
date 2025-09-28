import os
from zoneinfo import ZoneInfo

# Paths
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_DIR = os.path.join(PROJECT_ROOT, "Config")
ENV_FILE = os.path.join(CONFIG_DIR, ".env")

# Alpaca accounts
ACCOUNT_1 = {
    "API_KEY": "APCA_API_KEY_ID",
    "SECRET_KEY": "APCA_API_SECRET_KEY",
    "BASE_URL": "APCA_API_BASE_URL"
}
ACCOUNT_2 = {
    "API_KEY": "JOSH_APCA_API_KEY_ID",
    "SECRET_KEY": "JOSH_APCA_API_SECRET_KEY",
    "BASE_URL": "APCA_API_BASE_URL"
}

# Timezones
EASTERN_TZ = ZoneInfo("America/New_York")
CENTRAL_TZ = ZoneInfo("America/Chicago")
UTC_TZ = ZoneInfo("UTC")


# --------------------------------------------------------------------------------------------------
# Configurations for strategy
ACCOUNT_TO_USE = ACCOUNT_1
SYMBOL = "QQQ"

# EMA constants
PERIODS = [50, 20]  # EMA periods to calculate and log
PERIOD_FOR_CROSSING = 50 # EMA used to track crossings with stock price

TICK_INTERVAL_SECONDS = 60 # Interval in seconds to process trades

MINUTES_UNTIL_TRADING_BEGINS = 5
MINUTES_WITHIN_CLOSE_TO_NOT_ENTER_TRADES = 30 # 30 = spam, 5 = long
OUTLIER_PERCENTAGE = 0.5  # Percentage change to consider a price outlier

DAY_STOP_LOSS_ENABLED = True  # Enable daily stop loss functionality
STOP_LOSS_ENABLED = True  # Enable stop loss functionality
STOP_GAIN_ENABLED = True  # Enable stop gain functionality

LOGIC_FLIPPED = False # Flip the buy/sell logic - False = Spam logic, True = Long logic
MARGIN_TRADE = False 
DAILY_STOP_LOSS_PERCENTAGE = -2.0  # Stop trading for the day if this percent loss is reached
TRADE_STOP_LOSS_PERCENTAGE = 0.05 # Stop loss percentage for trades
TRADE_STOP_GAIN_PERCENTAGE = 0.05 # Take profit percentage for trades

LIMIT_ORDER_BUFFER_PERCENTAGE = 0.01  # Gives leeway for limit orders to be filled
LIMIT_ORDER_FILL_TYPE = "gtc"  # Options: 'gtc', 'ioc', 'fok'
