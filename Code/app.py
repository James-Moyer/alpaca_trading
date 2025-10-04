"""
Steps for running on server:
1. kill existing process (if running): 
    ps aux | grep python
    kill <PID>
2. set .env variables:
    vim .env
    dd to delete existing lines, then insert new lines with:
    i
    control shift v
3. start the virtual environment:
    source alpaca-env/bin/activate
4. run the script as a background process:
    nohup python -m Code.app &
"""

import os, shutil, time, requests
from datetime import datetime, timedelta, date
from math import ceil, floor
from dotenv import load_dotenv
from alpaca_trade_api.rest import TimeFrame, APIError, REST

from .common.project_constants import *
from .common.math_common import *
from .common.alpaca_common import initialize_api

from .stock_exceptions import StopForDay, StopEntirely

assert PERIOD_FOR_CROSSING in PERIODS, f"PERIOD_FOR_CROSSING must be one of {PERIODS}"

# Load environment variables
load_dotenv(dotenv_path=ENV_FILE, override=True)
ALPACA_API = initialize_api()


# Number of closing prices to store for calculating EMAs
NUM_CLOSING_PRICES = PERIOD_FOR_CROSSING - 1

LOG_FILE = "output.log"
PLOT_FILE = "plot.log"
TRADE_SUMMARY_FILE = "trade_summary.log"
TRADES_FILE = "trades.log"

LOG_PATH = os.path.join(PROJECT_ROOT, "Logs")

OUTPUT_FILES = [LOG_FILE, PLOT_FILE, TRADE_SUMMARY_FILE, TRADES_FILE]


def build_plot_header():
    """Build the header for the plot file."""
    header = "Time, Stock, Daily Change (%)"
    for period in PERIODS:
        header += f", {period} EMA"
    header += ", Shares Held"
    return header

def build_trade_summary_header():
    """Build the header for trade summary log."""
    return "submitted time, submitted price, filled time, filled price, action, symbol, shares requested, shares filled, type"

def build_trades_header():
    """Build the header for trades log."""
    return "Submitted Time, Enter Long Price, Exit Long Price, Enter Short Price, Exit Short Price, Stop Loss Price, Stop Gain Price"

def build_header(file) -> str:
    if file == PLOT_FILE:
        return build_plot_header()
    elif file == TRADE_SUMMARY_FILE:
        return build_trade_summary_header()
    elif file == TRADES_FILE:
        return build_trades_header()
    else:
        return None

def log_headers(files=OUTPUT_FILES):
    for file in files:
        header = build_header(file)
        if header and not os.path.exists(file):
            log_output(header, file=file, log_time=False)

def log_output(message, file=LOG_FILE, log_time=True):
    """Log output to a file."""
    with open(file, "a") as f:
        if log_time:
            now_cst = datetime.now(CENTRAL_TZ)
            f.write(f"{now_cst}, {message}\n")
        else:
            f.write(f"{message}\n")

def get_max_quantity_long(symbol, price=None) -> int:
    """Get the maximum quantity of shares that can be bought. If price is provided, use that price to calculate. Otherwise, use the current ask price."""
    account = ALPACA_API.get_account()
    if MARGIN_TRADE:
        money_available = float(account.buying_power)
    else:
        money_available = float(account.cash)
    current_price = price if price is not None else ALPACA_API.get_latest_quote(symbol).ask_price
    max_quantity = int(money_available / current_price)
    return max_quantity

def get_max_quantity_short(symbol, price=None) -> int:
    """Get the maximum quantity of shares that can be shorted."""
    account = ALPACA_API.get_account()
    cash = float(account.cash)
    current_price = price if price is not None else ALPACA_API.get_latest_quote(symbol).ask_price
    max_quantity = int(cash / current_price)
    return max_quantity

def get_shares_held(symbol) -> int:
    """Get the number of shares held for a symbol."""
    positions = ALPACA_API.list_positions()
    for position in positions:
        if position.symbol == symbol:
            return int(position.qty)
    return 0

def cancel_all_open_orders(symbol):
    """
    Cancel all open orders for a given symbol.
    
    :param symbol: Stock symbol (e.g., "QQQ")
    :return: None
    """
    outstanding_orders = ALPACA_API.list_orders(status='open', symbols=[symbol])
    for order in outstanding_orders:
        log_output(f"Cancelling outstanding {order.side} order found for {symbol}:")
        try:
            ALPACA_API.cancel_order(order.id)
        except APIError as e:
            if "order is already" in str(e):
                log_output(f"Order {order.id} is already filled.")
            else:
                raise APIError(e)
    wait_for_orders_to_close(symbol)

def wait_for_orders_to_close(symbol, timeout=None):
    """
    Wait until the most recent order is filled (or cancelled).

    :param timeout: Optional timeout in seconds, if None waits indefinitely. Will wait minimum 0.25 seconds.
    :return: True if no orders are open, False if timeout occurs.
    """
    start_time = time.time()
    while True:
        outstanding_orders = ALPACA_API.list_orders(status='open', symbols=[symbol])
        if not outstanding_orders:
            return True
        if timeout is not None and time.time() - start_time > timeout:
            log_output(f"Timeout waiting for order to close for {symbol}.")
            return False
        time.sleep(0.25)

def get_current_filled_price(symbol, order_fill_timeout=10) -> float:
    """
    Get the filled price for the current position of a symbol. If no position
    is held but there is an open order, wait up to order_fill_timeout seconds for the order to be filled
    and return the filled price.

    :param symbol: Stock symbol (e.g., "QQQ")
    :param order_fill_timeout: Timeout in seconds to wait for any open order to fill. None means wait indefinitely.
    :return: Filled price of the current position or open order. If no position, returns None.
    """
    all_orders_filled = wait_for_orders_to_close(symbol, timeout=order_fill_timeout)
    if not all_orders_filled:
        cancel_all_open_orders(symbol)

    positions = ALPACA_API.list_positions()
    for position in positions:
        if position.symbol == symbol:
            return float(position.avg_entry_price)

    return None

def get_latest_bars(symbol, minutes) -> list:
    """
    Get the latest bars for a symbol from the last minutes specified. It will not use after hours data.    
    """
    now = datetime.now(EASTERN_TZ)
    start = now - timedelta(minutes=minutes)
    end = now

    market_open_time = get_market_open_time()
    market_close_time = get_market_close_time()

    if market_open_time is None or market_close_time is None:
        return []

    # Ensure start/end is within market hours
    if start > market_close_time:
        log_output(f"Start time {start} is after market close time {market_close_time}. No bars fetched for {symbol}.")
        return []
    elif start < market_open_time:
        start = market_open_time

    if end > market_close_time:
        end = market_close_time

    if end >= start:
        bars = ALPACA_API.get_bars(symbol, TimeFrame.Minute, start=start.isoformat(), end=end.isoformat(), feed='iex')
        if bars:
            return bars  
    else:
        log_output(f"End time {end} is before start time {start}. No bars fetched for {symbol}.")  
    return []

def get_minutes_since(utc_datetime: datetime) -> int:
    """
    Get the number of minutes since a given UTC datetime.

    :param utc_datetime: A datetime object in UTC.
    :return: Number of minutes since the given datetime.
    """
    now = datetime.now(UTC_TZ)
    time_difference = now - utc_datetime
    return ceil(time_difference.total_seconds() / 60)

def get_seconds_since(utc_datetime: datetime) -> int:
    """
    Get the number of seconds since a given UTC datetime.

    :param utc_datetime: A datetime object in UTC.
    :return: Number of seconds since the given datetime.
    """
    now = datetime.now(UTC_TZ)
    time_difference = now - utc_datetime
    return time_difference.total_seconds()

def get_minutes_until_market_open(clock=None) -> int:
    """Get the minutes until the market opens."""
    if clock is None:
        clock = ALPACA_API.get_clock()
    next_opening_time = clock.next_open.astimezone(UTC_TZ)
    now = datetime.now(UTC_TZ)
    time_until_open = (next_opening_time - now).total_seconds() / 60
    return ceil(time_until_open)

def get_minutes_until_market_close(clock=None) -> int:
    """Get the minutes until the market closes."""
    if clock is None:
        clock = ALPACA_API.get_clock()
    next_closing_time = clock.next_close.astimezone(UTC_TZ)
    now = datetime.now(UTC_TZ)
    time_until_close = (next_closing_time - now).total_seconds() / 60
    return ceil(time_until_close)

def get_market_close_time(day_str=None) -> datetime:
    """
    Get the market close time in ET for a given day.

    :param day_str: YYYY-MM-DD format string or None for today.
    :return: Market close time as a datetime object in Eastern Time.
    """
    if day_str is None:
        day_str = datetime.now(UTC_TZ).astimezone(EASTERN_TZ).strftime('%Y-%m-%d')

    # Get today's calendar entry
    calendar = ALPACA_API.get_calendar(start=day_str, end=day_str)
    if not calendar:
        return None
    
    market_close = calendar[0].close  # e.g., '16:00'
    market_close_datetime = datetime.strptime(f"{day_str} {market_close}", '%Y-%m-%d %H:%M:%S')
    return market_close_datetime.replace(tzinfo=EASTERN_TZ)  # Make it timezone-aware

def get_market_open_time(day_str=None) -> datetime:
    """
    Get the market open time in ET for a given day.

    :param day_str: YYYY-MM-DD format string or None for today.
    :return: Market open time as a datetime object in Eastern Time.
    """
    if day_str is None:
        day_str = datetime.now(UTC_TZ).astimezone(EASTERN_TZ).strftime('%Y-%m-%d')

    # Get today's calendar entry
    calendar = ALPACA_API.get_calendar(start=day_str, end=day_str)
    if not calendar:
        return None
    
    market_open = calendar[0].open  # e.g., '09:30'
    market_open_datetime = datetime.strptime(f"{day_str} {market_open}", '%Y-%m-%d %H:%M:%S')
    return market_open_datetime.replace(tzinfo=EASTERN_TZ)  # Make it timezone-aware

def get_minutes_from_market_open(day_str=None):
    """
    Get the number of minutes since the market opened on a given day. If market has not opened yet,
    return value will be negative.

    :param day_str: YYYY-MM-DD format string or None for today.
    """
    market_open_datetime = get_market_open_time(day_str)

    now_et = datetime.now(EASTERN_TZ)
    minutes_since_open = (now_et - market_open_datetime).total_seconds() / 60

    return floor(minutes_since_open)

def wait_for_market_open():
    """Wait for the market to open."""
    clock = ALPACA_API.get_clock()
    if clock.is_open:
        return

    minutes_until_open = get_minutes_until_market_open()
    seconds_to_sleep = max(0, minutes_until_open * 60 - 120)  # Wake up 2 minutes before market opens
    log_output(f"Waiting for market to open in {minutes_until_open} minutes. Sleeping for {seconds_to_sleep} seconds.")
    time.sleep(seconds_to_sleep)

    log_output("Woke up, now waiting for market to open...")
    while True:
        clock = ALPACA_API.get_clock()
        if clock.is_open:
            log_output("Market is now open.")
            return
        time.sleep(1)

def wait_for_market_close():
    """Wait for the market to close."""
    clock = ALPACA_API.get_clock()
    if not clock.is_open:
        return

    minutes_until_close = get_minutes_until_market_close()
    seconds_to_sleep = max(0, minutes_until_close * 60 - 120)  # Wake up 2 minutes before market closes
    log_output(f"Waiting for market to close in {minutes_until_close} minutes. Sleeping for {seconds_to_sleep} seconds.")
    time.sleep(seconds_to_sleep)

    log_output("Woke up, now waiting for market to close...")
    while True:
        clock = ALPACA_API.get_clock()
        if not clock.is_open:
            log_output("Market is now closed.")
            return
        time.sleep(1)

def get_orders_for_day(api: REST, symbol, day=None):
    """
    Get all orders for a symbol on a given day.

    :param symbol: Stock symbol (e.g., "QQQ")
    :param day: datetime.date object (defaults to today) in ET
    :return: List of dicts with filled price (if applicable) and time
    """
    if day is None:
        day = datetime.now(EASTERN_TZ).date()

    start = datetime.combine(day, datetime.min.time(), tzinfo=EASTERN_TZ)
    end = start + timedelta(days=1)
    orders = api.list_orders(
        status='all',
        after=start.isoformat(),
        until=end.isoformat(),
        symbols=[symbol],
        limit=1000  # Adjust limit as needed
    )

    order_data = []
    for order in orders:
        filled_price = order.filled_avg_price if order.filled_avg_price else None
        submitted_time_cst = order.submitted_at.astimezone(CENTRAL_TZ) if order.submitted_at else None
        filled_time_cst = order.filled_at.astimezone(CENTRAL_TZ) if order.filled_at else None
        order_data.append({
            'side': order.side,
            'submitted_time': submitted_time_cst,
            'submitted_price': 0, # TODO
            'filled_time': filled_time_cst,
            'filled_price': filled_price,
            'symbol': order.symbol,
            'qty': order.qty,
            'filled_qty': order.filled_qty,
            'type': order.type
        })
    return list(reversed(order_data))

def get_account_daily_percent_gain_loss():
    """
    Get the daily percent gain/loss for the account.

    :return: Daily percent gain/loss as a float.
    """
    account = ALPACA_API.get_account()
    return percent_difference(float(account.equity), float(account.last_equity))

def buffer_limit_price(entry_price, is_buy):
    """
    Calculate a limit price slightly worse than the entry price to increase the chance of order being filled.

    :param entry_price: The entry price of the stock.
    :param is_buy: True if calculating for a buy order, False for a sell order.
    :return: Adjusted limit price.
    """
    if is_buy:
        return round(entry_price * (1 + (LIMIT_ORDER_BUFFER_PERCENTAGE / 100)), 2)
    else:
        return round(entry_price * (1 - (LIMIT_ORDER_BUFFER_PERCENTAGE / 100)), 2)


class StockBot:
    def __init__(self, symbol, log=False):
        self.symbol = symbol
        self.log = log

        self.last_minute_closed = None
        self.current_price = None
        self.daily_change = 0.0
        self.max_daily_change = 0.0  # Track the maximum daily change seen so far
        self.min_daily_change = 0.0

        self.stock_closing_minute_prices = []

        self.position_initialized = False
        self.holding_long = False
        self.holding_short = False
        self.five_minute_processed = False

        self.last_tick = None
        self.declare_ema_variables()


    def declare_ema_variables(self):
        for period in PERIODS:
            setattr(self, f'ema_{period}', None)


    def initialize_historical_minutes_closes(self):
        """
        Initialize the historical closing prices for the last 'period' minutes. If there are not enough historical prices,
        it will initialize as many as possible.
        :param symbol: The stock symbol to fetch data for.
        :param period: Number of minutes to look back for historical data.
        :param output_list: List to store the historical closing prices.
        :return: The timestamp of the last bar fetched.
        """
        time_to_go_back = NUM_CLOSING_PRICES * 2 + 1  # Go back twice the max period to ensure we have enough data
        bars = get_latest_bars(self.symbol, time_to_go_back)
        log_output(f"Initializing historical closing prices for {self.symbol} for the last {time_to_go_back} minutes.")

        for bar in bars:
            cur_price = bar.c
            cur_time = bar.t
            self.fill_in_missing_prices(cur_price, cur_time)
            self.add_historical_price(cur_price, cur_time)

        if len(self.stock_closing_minute_prices) < NUM_CLOSING_PRICES:
            log_output(f"Not enough data to initialize EMA. Expected at least {NUM_CLOSING_PRICES} prices, got {len(self.stock_closing_minute_prices)}.")
        
        log_output(f"Finished initializing historical closing prices for {self.symbol}.")


    def set_all_emas(self):
        """
        Set the EMA using the historical prices.
        """
        if len(self.stock_closing_minute_prices) == NUM_CLOSING_PRICES:
            # TODO - if its only storing the minimum number of prices, we can't calculate EMA for higher periods
            historical_prices_with_current = self.stock_closing_minute_prices + [self.current_price]
            for period in PERIODS:
                smoothing_factor = calculate_smoothing_factor(period)
                prices_for_period = historical_prices_with_current[-period:]
                sma = sum(prices_for_period) / period
                ema = sma
                for price in prices_for_period[period:]:
                    ema = calculate_ema(price, ema, smoothing_factor)
                setattr(self, f'ema_{period}', round(ema, 2))


    def buy(self, type='limit'):
        """
        Executes a buy order for as many shares as possible. If there is a short position, it will close it.
        
        :param type: 'limit' or 'market'
        """
        shares_held = get_shares_held(self.symbol)
        if type == 'limit':
            price_to_buy = buffer_limit_price(self.current_price, is_buy=True)

            if shares_held < 0:
                shares_to_buy = abs(shares_held)
            else:
                shares_to_buy = get_max_quantity_long(self.symbol, price=price_to_buy)

            if shares_to_buy > 0:
                log_output(f"Attempting to buy {shares_to_buy} of {self.symbol} at ${price_to_buy}")
                ALPACA_API.submit_order(
                    symbol=self.symbol,
                    qty=shares_to_buy,
                    side='buy',
                    type='limit',
                    limit_price=price_to_buy,
                    time_in_force=LIMIT_ORDER_FILL_TYPE
                )
            else:
                log_output(f"No shares to buy for {self.symbol} at limit price ${price_to_buy}.")

        elif type == 'market':
            if shares_held < 0:
                shares_to_buy = abs(shares_held)
            else:
                shares_to_buy = get_max_quantity_long(self.symbol)

            if shares_to_buy > 0:
                log_output(f"Attempting to buy {shares_to_buy} of {self.symbol} at market price")
                ALPACA_API.submit_order(
                    symbol=self.symbol,
                    qty=shares_to_buy,
                    side='buy',
                    type='market',
                    time_in_force='day'
                )
            else:
                log_output(f"No shares to buy for {self.symbol} at market price.")
        else:
            raise ValueError("Invalid order type. Use 'limit' or 'market'.")


    def sell(self, type='limit'):
        num_shares_held = get_shares_held(self.symbol)

        if num_shares_held < 0:
            log_output(f"Cannot sell {self.symbol} as it is currently shorted with {num_shares_held} shares held.")
            return
        
        if type == 'limit':
            price_to_sell = buffer_limit_price(self.current_price, is_buy=False)
            if num_shares_held > 0:
                num_shares_to_sell = num_shares_held
            elif num_shares_held == 0:
                num_shares_to_sell = get_max_quantity_short(self.symbol, price=price_to_sell)
            
            if num_shares_to_sell > 0:
                log_output(f"Attempting to sell {num_shares_to_sell} of {self.symbol} at ${price_to_sell}")
                ALPACA_API.submit_order(
                    symbol=self.symbol,
                    qty=num_shares_to_sell,
                    side='sell',
                    type='limit',
                    limit_price=price_to_sell,
                    time_in_force=LIMIT_ORDER_FILL_TYPE
                )
            else:
                log_output(f"No shares to sell for {self.symbol} at limit price ${price_to_sell}.")
        elif type == 'market':
            if num_shares_held > 0:
                num_shares_to_sell = num_shares_held
            elif num_shares_held == 0:
                num_shares_to_sell = get_max_quantity_short(self.symbol)

            if num_shares_to_sell > 0:
                log_output(f"Attempting to sell {num_shares_to_sell} of {self.symbol} at market price")
                ALPACA_API.submit_order(
                    symbol=self.symbol,
                    qty=num_shares_to_sell,
                    side='sell',
                    type='market',
                    time_in_force='gtc'
                )
            else:
                log_output(f"No shares to sell for {self.symbol} at market price.")
        else:
            raise ValueError("Invalid order type. Use 'limit' or 'market'.")


    def perform_trade(self, action, type='limit'):
        """
        Perform a trade action (buy/sell).
        :param action: 'buy' or 'sell'
        """
        if action == 'buy':
            self.buy(type=type)
        elif action == 'sell':
            self.sell(type=type)
        else:
            raise ValueError("Invalid action. Use 'buy' or 'sell'.")


    def log_plot_data(self):
        """
        Log the current price and EMA data.
        """
        if self.log:
            log_str = f"{self.current_price:.2f}, {self.daily_change:.2f}, "
            for period in PERIODS:
                ema_value = getattr(self, f'ema_{period}', None)
                if ema_value is None:
                    return
                log_str += f"{ema_value:.2f}, "
            
            shares_held = get_shares_held(self.symbol)
            log_str += f"{shares_held}, "

            log_str = log_str.rstrip(", ")
            log_output(log_str, file=PLOT_FILE)


    def buy_max_shares(self):
        cancel_all_open_orders(self.symbol)
        num_shares_held = get_shares_held(self.symbol)

        if num_shares_held < 0:
            self.log_trade(exit_short_price=1)
            self.perform_trade('buy', type='market')
            wait_for_orders_to_close(self.symbol)

        if STOP_LOSS_ENABLED:
            type = 'limit'
        else:
            type = 'limit'
        
        self.reset_stop_indicators()
        self.log_trade(enter_long_price=1)
        self.perform_trade('buy', type=type)
            
        self.holding_long = True
        self.holding_short = False

    
    def sell_max_shares(self):
        cancel_all_open_orders(self.symbol)
        num_shares_held = get_shares_held(self.symbol)

        if STOP_LOSS_ENABLED:
            type = 'limit'
        else:
            type = 'limit'

        if num_shares_held < 0:
            log_output(f"ERROR: Cannot enter short position for {self.symbol} as it is currently shorted with {num_shares_held} shares held.")
            return

        if num_shares_held > 0:
            self.log_trade(exit_long_price=1)
            self.perform_trade('sell', type='market')
            wait_for_orders_to_close(self.symbol)
            
        self.reset_stop_indicators()
        self.log_trade(enter_short_price=1)
        self.perform_trade('sell', type=type)

        self.holding_long = False
        self.holding_short = True


    def check_enter_short_condition(self):
        """
        Check if the conditions to enter a short position are met.
        """
        if self.position_initialized and not self.holding_short and getattr(self, f"ema_{PERIOD_FOR_CROSSING}") <= self.current_price:
            return True
        return False


    def check_enter_long_condition(self):
        """
        Check if the conditions to enter a long position are met.
        """
        if self.position_initialized and not self.holding_long and getattr(self, f"ema_{PERIOD_FOR_CROSSING}") >= self.current_price:
            return True
        return False


    def check_enter_short_condition_flipped(self):
        if self.position_initialized and not self.holding_short and getattr(self, f"ema_{PERIOD_FOR_CROSSING}") >= self.current_price:
            return True
        return False


    def check_enter_long_condition_flipped(self):
        if self.position_initialized and not self.holding_long and getattr(self, f"ema_{PERIOD_FOR_CROSSING}") <= self.current_price:
            return True
        return False


    def set_latest_minute_closed_price(self):
        """
        Sets the latest closed price (by minute) for a symbol.
        """
        minutes_back = 5
        bars = get_latest_bars(self.symbol, minutes_back)
        if bars:
            closing_price, closing_time = bars[-1].c, bars[-1].t
            # Don't fill in missing prices if it's a new day
            if self.last_minute_closed is None:
                self.fill_in_missing_prices(closing_price, closing_time)
                self.add_historical_price(closing_price, closing_time)
            elif closing_time.date() != self.last_minute_closed.date():
                self.add_historical_price(closing_price, closing_time)
            else:
                if closing_time != self.last_minute_closed:
                    self.fill_in_missing_prices(closing_price, closing_time)
                    self.add_historical_price(closing_price, closing_time)
        else:
            log_output(f"No bars found for {self.symbol} for last {minutes_back} minutes. Cannot set latest closed price.")


    def set_current_price(self):
        """
        Set the current price of the stock.
        """
        prev_price = self.current_price
        current_quote = ALPACA_API.get_latest_quote(self.symbol)
        self.current_price = current_quote.ask_price

        if prev_price is not None:
            if abs(percent_difference(self.current_price, prev_price)) >= OUTLIER_PERCENTAGE:
                log_output(f"Price change too high from {prev_price} to {self.current_price}: {percent_difference(self.current_price, prev_price):.2f}%, using {prev_price} instead.")
                self.current_price = prev_price  # Reset to previous price


    def add_historical_price(self, price, time):
        """
        Add a historical price to the list.
        """
        log_output(f"Adding new closing price: ${price:.2f} from {time}")
        if len(self.stock_closing_minute_prices) > NUM_CLOSING_PRICES:
            raise ValueError(f"Too many historical prices stored. Expected {NUM_CLOSING_PRICES} or less, got {len(self.stock_closing_minute_prices)}.")

        if len(self.stock_closing_minute_prices) == NUM_CLOSING_PRICES:
            self.stock_closing_minute_prices.pop(0)

        self.stock_closing_minute_prices.append(price)
        self.last_minute_closed = time


    def fill_in_missing_prices(self, closing_price, closing_time):
        """
        Fill in missing prices for historical closes between the provided data and most recent.
        """
        if len(self.stock_closing_minute_prices) == 0:
            # If it's the first price, nothing to fill in
            return
        
        latest_time = self.last_minute_closed
        time_difference = (closing_time - latest_time).total_seconds() / 60
        if time_difference > 1:
            average_change = (closing_price - self.stock_closing_minute_prices[-1]) / time_difference
            # If more than 1 minute has passed, fill in the missing prices
            for i in range(1, int(time_difference)):
                missing_time = latest_time + timedelta(minutes=i)
                estimated_price = self.stock_closing_minute_prices[-1] + (average_change * i)
                log_output(f"Filling in missing closing price: {missing_time} - ${estimated_price:.2f}")
                self.add_historical_price(estimated_price, missing_time)
        

    def reset_to_zero_shares(self, reset_holding_flags=True):
        cancel_all_open_orders(self.symbol)
        log_output(f"Resetting shares held for {self.symbol} to zero.")
        num_shares = get_shares_held(self.symbol)
        if num_shares > 0:
            log_output(f"Selling all shares of {self.symbol} at market price.")
            # ugly if statements because whenever it's false we handle the logging outside the call
            if reset_holding_flags:
                self.log_trade(exit_long_price=1)
            self.perform_trade('sell', type='market')
        elif num_shares < 0:
            log_output(f"Closing short position for {self.symbol} at market price.")
            if reset_holding_flags:
                self.log_trade(exit_short_price=1)
            self.perform_trade('buy', type='market')
        else:
            log_output(f"No shares held for {self.symbol}, nothing to reset.")

        if reset_holding_flags:
            self.holding_long = False
            self.holding_short = False


    def do_five_minute_from_close_processing(self):
        """
        Perform processing for the last 5 minutes before market close.
        """
        self.reset_to_zero_shares()


    def log_trade_summary(self):
        """
        Log the trades for the day.
        """
        orders = get_orders_for_day(ALPACA_API, self.symbol)
        for order in orders:
            log_output(f"{order['submitted_time']}, {order['submitted_price']}, {order['filled_time']}, {order['filled_price']}, {order['side']}, {order['symbol']}, {order['qty']}, {order['filled_qty']}, {order['type']}", file=TRADE_SUMMARY_FILE, log_time=False)


    def log_trade(self, enter_long_price=None, exit_long_price=None, enter_short_price=None, exit_short_price=None, stop_loss_price=None, stop_gain_price=None):
        """
        Expects 1 price to be non-None, useful for mapping a trade type to time
        """
        log_output(f"{enter_long_price}, {exit_long_price}, {enter_short_price}, {exit_short_price}, {stop_loss_price}, {stop_gain_price}", file=TRADES_FILE)


    def archive_logs(self):
        today = date.today()
        folder_name = today.strftime("%Y-%m-%d")
        month_folder = today.strftime("%Y-%m")

        month_folder = os.path.join(LOG_PATH, month_folder)

        if not os.path.exists(month_folder):
            os.makedirs(month_folder)

        output_folder_path = os.path.join(month_folder, folder_name)
        if not os.path.exists(output_folder_path):
            os.makedirs(output_folder_path)

        for file in OUTPUT_FILES:
            if os.path.exists(file):
                shutil.move(file, os.path.join(output_folder_path, file))

    
    def update_daily_change(self):
        self.daily_change = get_account_daily_percent_gain_loss()


    def update_stop_loss(self):
        if self.daily_change > self.max_daily_change:
            self.max_daily_change = self.daily_change


    def update_stop_gain(self):
        if self.daily_change < self.min_daily_change:
            self.min_daily_change = self.daily_change


    def wait_for_next_tick(self):
        """
        Wait until the next tick interval. Each second checks if a new closing price is available and if stop loss conditions are met.
        """
        next_tick_time = self.last_tick + timedelta(seconds=TICK_INTERVAL_SECONDS)
        while datetime.now(UTC_TZ) < next_tick_time:
            self.set_latest_minute_closed_price()
            self.update_daily_change()
            if STOP_GAIN_ENABLED:
                self.update_stop_gain()
                self.check_trade_stop_gain()

            if STOP_LOSS_ENABLED:
                # Update, but not trigger every second
                self.update_stop_loss()

            if DAY_STOP_LOSS_ENABLED:
                self.check_day_stop_loss()

            time.sleep(1)


    def enter_long_position(self):
        log_output(f"Entering long position for {self.symbol}. Ma Dev: {percent_difference(getattr(self, f'ema_{PERIOD_FOR_CROSSING}'), self.current_price):.3f}%")
        self.buy_max_shares()


    def enter_short_position(self):
        log_output(f"Entering short position for {self.symbol}. Ma Dev: {percent_difference(getattr(self, f'ema_{PERIOD_FOR_CROSSING}'), self.current_price):.3f}%")
        self.sell_max_shares()


    def allowed_to_enter_trade(self):
        if get_minutes_until_market_close() <= MINUTES_WITHIN_CLOSE_TO_NOT_ENTER_TRADES:
            return False
        return True


    def close_day(self):
        self.current_price = None
        self.position_initialized = False
        self.five_minute_processed = False
        self.max_daily_change = 0.0
        self.min_daily_change = 0.0
        self.log_trade_summary()
        self.archive_logs()
        log_headers()


    def reset_stop_indicators(self):
        self.update_daily_change()
        self.max_daily_change = self.daily_change
        self.min_daily_change = self.daily_change


    def check_trade_stop_gain(self):
        """
        Check if the trade stop gain condition is met.
        If so, reset shares to zero and log the stop gain.
        """
        stop_loss_threshold_flipped = self.min_daily_change + TRADE_STOP_GAIN_PERCENTAGE
        if self.daily_change > stop_loss_threshold_flipped:
            log_output(f"Trade stop gain triggered for {self.symbol}. Daily change: {self.daily_change:.2f}%, min daily change: {self.min_daily_change:.2f}%.")
            self.log_trade(stop_gain_price=1)
            self.reset_to_zero_shares(reset_holding_flags=False)
            wait_for_orders_to_close(self.symbol)
            self.reset_stop_indicators()


    def check_trade_stop_loss(self):
        """
        Check if the trade stop loss condition is met.
        If so, reset shares to zero and log the stop loss.
        """
        stop_loss_threshold = self.max_daily_change - TRADE_STOP_LOSS_PERCENTAGE
        if self.daily_change < stop_loss_threshold:
            log_output(f"Trade stop loss triggered for {self.symbol}. Daily change: {self.daily_change:.2f}%, max daily change: {self.max_daily_change:.2f}%.")
            self.log_trade(stop_loss_price=1)
            self.reset_to_zero_shares(reset_holding_flags=False)
            wait_for_orders_to_close(self.symbol)
            self.reset_stop_indicators()


    def check_day_stop_loss(self):
        """
        Check if the daily stop loss limit has been reached.
        If so, raise StopForDay exception to stop trading for the day.
        """
        if self.daily_change <= DAILY_STOP_LOSS_PERCENTAGE:
            log_output(f"Daily loss limit of {DAILY_STOP_LOSS_PERCENTAGE}% reached with a loss of {self.daily_change:.2f}%, stopping trading for the day.")
            self.reset_to_zero_shares()
            raise StopForDay("Daily stop loss limit reached.")


    def process_trades(self):
        if len(self.stock_closing_minute_prices) < NUM_CLOSING_PRICES:
            return

        if get_minutes_from_market_open() >= MINUTES_UNTIL_TRADING_BEGINS:
            # Initial condition so we don't trade on the first tick
            if not self.position_initialized:
                if LOGIC_FLIPPED:
                    if getattr(self, f"ema_{PERIOD_FOR_CROSSING}") < self.current_price:
                        log_output(f"Initial condition met for {self.symbol}, entering long position.")
                        self.holding_long = True
                        self.holding_short = False
                    elif getattr(self, f"ema_{PERIOD_FOR_CROSSING}") > self.current_price:
                        log_output(f"Initial condition met for {self.symbol}, entering short position.")
                        self.holding_short = True
                        self.holding_long = False
                else:
                    if getattr(self, f"ema_{PERIOD_FOR_CROSSING}") > self.current_price:
                        log_output(f"Initial condition met for {self.symbol}, entering long position.")
                        self.holding_long = True
                        self.holding_short = False
                    elif getattr(self, f"ema_{PERIOD_FOR_CROSSING}") < self.current_price:
                        log_output(f"Initial condition met for {self.symbol}, entering short position.")
                        self.holding_short = True
                        self.holding_long = False
                self.position_initialized = True

            if STOP_LOSS_ENABLED:
                self.check_trade_stop_loss()

            if LOGIC_FLIPPED:
                if self.check_enter_long_condition_flipped():
                    if self.allowed_to_enter_trade():
                        self.enter_long_position()
                    else:
                        self.reset_to_zero_shares()

                elif self.check_enter_short_condition_flipped():
                    if self.allowed_to_enter_trade():
                        self.enter_short_position()
                    else:
                        self.reset_to_zero_shares()
            else:
                if self.check_enter_long_condition():
                    if self.allowed_to_enter_trade():
                        self.enter_long_position()
                    else:
                        self.reset_to_zero_shares()

                elif self.check_enter_short_condition():
                    if self.allowed_to_enter_trade():
                        self.enter_short_position()
                    else:
                        self.reset_to_zero_shares()


    def set_tick_data(self):
        self.last_tick = datetime.now(UTC_TZ)

        self.set_latest_minute_closed_price()
        self.set_current_price()
        self.set_all_emas()
        self.log_plot_data()


    def run_bot(self):
        """
        Begin the trading bot.
        """
        while True:
            clock = ALPACA_API.get_clock()
            if clock.is_open:
                self.set_tick_data()
                minutes_until_close = get_minutes_until_market_close(clock=clock)

                if minutes_until_close <= 5:
                    if not self.five_minute_processed:
                        self.do_five_minute_from_close_processing()
                        self.five_minute_processed = True
                else:
                    self.process_trades()

                self.wait_for_next_tick()
            else:
                raise StopForDay("Market is closed, stopping for the day.")
            

class BotLauncher:
    def __init__(self, symbol):
        self.bot = StockBot(symbol, log=True)
        self.max_initialize_retries = 10


    def initialize_bot(self):
        """Performs whatever initialization is needed for the bot. If market is closed, waits for it to open."""
        log_headers()
        for attempt in range(self.max_initialize_retries):
            log_output(f"Initializing bot, attempt {attempt + 1} of {self.max_initialize_retries}.")
            try:
                clock = ALPACA_API.get_clock()
                if clock.is_open:
                        self.bot.initialize_historical_minutes_closes()
                        break
                else:
                    wait_for_market_open()
                    self.bot.initialize_historical_minutes_closes()
                    break
            except APIError as e:
                log_output(f"API error while starting bot: {e}, retrying in 1 second...")
                time.sleep(1)


    def end_bot_for_day(self):
        num_retries = 10
        for _ in range(num_retries):
            try:
                self.bot.close_day()
                wait_for_market_close()
                wait_for_market_open()
                # Only retry if we encounter an API error
                break
            except APIError as e:
                log_output(f"API error while ending bot for day: {e}")
                time.sleep(1)


    def launch(self):
        self.initialize_bot()
        while True:
            try:
                self.bot.run_bot()
            except APIError as e:
                if "Internal Server Error" in str(e):
                    # Seems to be a bug in Alpaca API
                    log_output("Alpaca API returned an internal server error. Retrying in 1 second...")
                    time.sleep(1)
                else:
                    log_output(f"API error: {e}")
                    break
            except requests.exceptions.ConnectionError as e:
                log_output(f"Connection error: {e}. Retrying in 1 second...")
                time.sleep(1)
            except requests.exceptions.HTTPError as e:
                log_output(f"HTTP error: {e}. Retrying in 1 second...")
                time.sleep(1)
            except StopForDay:
                self.end_bot_for_day()
            except StopEntirely:
                log_output("Bot stopped entirely.")
                self.bot.close_day()
                break


def main():
    launcher = BotLauncher(SYMBOL)
    launcher.launch()
    log_output("Program finished running.")


if __name__ == "__main__":
    main()
