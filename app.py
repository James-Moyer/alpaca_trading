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
    nohup python app.py &
"""

import os, shutil, time, pytz
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from math import ceil, floor
from dotenv import load_dotenv
from alpaca_trade_api.rest import REST, TimeFrame, APIError

# Load environment variables
load_dotenv(override=True)
API_KEY = os.getenv("APCA_API_KEY_ID")
SECRET_KEY = os.getenv("APCA_API_SECRET_KEY")
BASE_URL = os.getenv("APCA_API_BASE_URL")

# Initialize API
ALPACA_API = REST(API_KEY, SECRET_KEY, BASE_URL, api_version='v2')

# EMA constants
PERIODS = [13, 20, 30, 50]  # EMA periods to calculate
TRADE_INTERVAL_SECONDS = 30 # Interval in seconds to process trades
SLOPE_MINUTES = [5]
NUM_CLOSING_PRICES = max(PERIODS) - 1
NUM_SECONDS_FOR_EXIT_CONDITION = 10  # Number of seconds to check for exit conditions
CONSECUTIVE_TICKS_FOR_EXIT = 2  # Number of consecutive ticks to check for exit conditions

MINUTES_UNTIL_TRADING_BEGINS = 10
OUTLIER_PERCENTAGE = 0.2  # Percentage change to consider a price outlier

SLOPE_LOWER_BOUND = -0.0015
SLOPE_UPPER_BOUND = 0.0015

SYMBOL = "QQQ"

LOG_FILE = "output.log"
PLOT_FILE = "plot.log"
TRADES_FILE = "trades.log"
SLOPES_FILE = "slopes_minute.log"

OUTPUT_FILES = [LOG_FILE, PLOT_FILE]

def calculate_smoothing_factor(period):
    """Calculate the smoothing factor for EMA."""
    return 2 / (period + 1)

def calculate_ema(current_price, prev_ema, smoothing_factor):
    """Calculate EMA given current price and previous EMA."""
    return (smoothing_factor * current_price) + ((1 - smoothing_factor) * prev_ema)

def build_slopes_header():
    """Build the header for the slopes file."""
    header = "Time"
    for period in SLOPE_MINUTES:
        header += f", {period} minute slope"
    return header

def build_plot_header():
    """Build the header for the plot file."""
    header = "Time, Stock"
    for period in PERIODS:
        header += f", {period} EMA"
    return header

def build_trades_header():
    """Build the header for trades log."""
    return "submitted time, submitted price, filled time, filled price, action, symbol, shares"

def build_header(file):
    if file == SLOPES_FILE:
        return build_slopes_header()
    elif file == PLOT_FILE:
        return build_plot_header()
    elif file == TRADES_FILE:
        return build_trades_header()

def log_headers():
    for file in OUTPUT_FILES:
        log_output(build_header(file), file=file, log_time=False)

def log_output(message, file=LOG_FILE, log_time=True):
    """Log output to a file."""
    cst = pytz.timezone('US/Central')
    with open(file, "a") as f:
        if log_time:
            now_cst = datetime.now(cst)
            f.write(f"{now_cst}, {message}\n")
        else:
            f.write(f"{message}\n")

def get_max_quantity_long(symbol):
    """Get the maximum quantity of shares that can be bought."""
    account = ALPACA_API.get_account()
    buying_power = float(account.buying_power)
    current_price = ALPACA_API.get_latest_quote(symbol).ask_price
    max_quantity = int(buying_power / current_price)
    return max_quantity

def get_max_quantity_short(symbol):
    """Get the maximum quantity of shares that can be shorted."""
    account = ALPACA_API.get_account()
    cash = float(account.cash)
    current_price = ALPACA_API.get_latest_quote(symbol).ask_price
    max_quantity = int(cash / current_price)
    return max_quantity

def get_shares_held(symbol):
    """Get the number of shares held for a symbol."""
    positions = ALPACA_API.list_positions()
    for position in positions:
        if position.symbol == symbol:
            return int(position.qty)
    return 0

def get_latest_bars(symbol, minutes):
    """Get the latest bars for a symbol from the last minutes specified."""
    now = datetime.now(pytz.UTC)
    start = now - timedelta(minutes=minutes)
    end = now

    bars = ALPACA_API.get_bars(symbol, TimeFrame.Minute, start=start.isoformat(), end=end.isoformat(), feed='iex')
    if not bars:
        return []
    return bars

def get_minutes_since(utc_datetime: datetime):
    """
    Get the number of minutes since a given UTC datetime.
    :param utc_datetime: A datetime object in UTC.
    :return: Number of minutes since the given datetime.
    """
    now = datetime.now(ZoneInfo("UTC"))
    time_difference = now - utc_datetime
    return ceil(time_difference.total_seconds() / 60)

def get_seconds_since(utc_datetime: datetime):
    """
    Get the number of seconds since a given UTC datetime.
    :param utc_datetime: A datetime object in UTC.
    :return: Number of seconds since the given datetime.
    """
    now = datetime.now(ZoneInfo("UTC"))
    time_difference = now - utc_datetime
    return time_difference.total_seconds()

def get_minutes_until_market_open():
    """Get the time until the market opens."""
    clock = ALPACA_API.get_clock()
    next_opening_time = clock.next_open.astimezone(pytz.UTC)
    now = datetime.now(pytz.UTC)
    time_until_open = (next_opening_time - now).total_seconds() / 60
    return ceil(time_until_open)

def get_minutes_until_market_close(clock=None):
    """Get the time until the market closes."""
    if clock is None:
        clock = ALPACA_API.get_clock()
    next_closing_time = clock.next_close.astimezone(pytz.UTC)
    now = datetime.now(pytz.UTC)
    time_until_close = (next_closing_time - now).total_seconds() / 60
    return ceil(time_until_close)

def get_minutes_from_market_open(day_str=None):
    """
    day_str: YYYY-MM-DD format string or None for today.
    """
    eastern_tz = ZoneInfo("America/New_York")

    if day_str is None:
        day_str = datetime.now(pytz.UTC).astimezone(eastern_tz).strftime('%Y-%m-%d')

    # Get today's calendar entry
    calendar = ALPACA_API.get_calendar(start=day_str, end=day_str)
    if not calendar:
        raise RuntimeError("No market calendar data for today.")
    
    market_open = calendar[0].open  # e.g., '09:30'
    market_open_datetime = datetime.strptime(f"{day_str} {market_open}", '%Y-%m-%d %H:%M:%S')
    market_open_datetime = market_open_datetime.replace(tzinfo=eastern_tz) # Make it timezone-aware

    now_et = datetime.now(eastern_tz)
    minutes_since_open = (now_et - market_open_datetime).total_seconds() / 60

    return floor(minutes_since_open)

def wait_for_market_open():
    """Wait for the market to open."""
    time_until_open = get_minutes_until_market_open()
    log_output(f"Market is closed. Waiting for market to open in {time_until_open} minutes.")
    while not ALPACA_API.get_clock().is_open:
        time.sleep(1)

def get_orders_for_day(symbol, day=None):
    """
    Get all orders for a symbol on a given day.
    :param symbol: Stock symbol (e.g., "QQQ")
    :param day: datetime.date object (defaults to today) in ET
    :return: List of dicts with filled price (if applicable) and time
    """
    eastern_tz = ZoneInfo("America/New_York")

    if day is None:
        # use eastern timezone
        day = datetime.now(eastern_tz).date()

    start = datetime.combine(day, datetime.min.time(), tzinfo=eastern_tz)
    end = start + timedelta(days=1)
    orders = ALPACA_API.list_orders(
        status='all',
        after=start.isoformat(),
        until=end.isoformat(),
        symbols=[symbol],
        limit=1000  # Adjust limit as needed
    )

    order_data = []
    for order in orders:
        filled_price = order.filled_avg_price if order.filled_avg_price else None
        cst = pytz.timezone('US/Central')
        submitted_time_cst = order.submitted_at.astimezone(cst) if order.submitted_at else None
        filled_time_cst = order.filled_at.astimezone(cst) if order.filled_at else None
        order_data.append({
            'side': order.side,
            'submitted_time': submitted_time_cst,
            'filled_time': filled_time_cst,
            'filled_price': filled_price,
            'symbol': order.symbol,
            'qty': order.qty,
        })
    return reversed(order_data)

def best_fit_slope(y_values):
    n = len(y_values)
    x_values = list(range(n))  # assume x = 0, 1, 2, ..., n-1

    x_mean = sum(x_values) / n
    y_mean = sum(y_values) / n

    numerator = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_values, y_values))
    denominator = sum((x - x_mean) ** 2 for x in x_values)

    if denominator == 0:
        return 0  # avoid division by zero for constant or single-point input

    slope = numerator / denominator
    return slope

def percent_difference(value1, value2):
    """
    Calculate the percentage difference between two values.
    :param value1: First value
    :param value2: Second value
    :return: Percentage difference
    """
    if value2 == 0:
        raise ValueError("Cannot calculate percentage difference with a denominator of zero.")
    return ((value1 - value2) / value2) * 100

class StockBot:
    def __init__(self, symbol, log=False):
        self.symbol = symbol
        self.log = log
        self.start_time = None

        self.last_minute_closed = None
        self.current_price = None
        self.stock_closing_minute_prices = []

        self.holding_long = False
        self.holding_short = False

        # TODO remove these ----------------------------------------
        self.ema_5 = None
        self.ema_5_values_by_minute = []
        self.ema_5_5_slope_values_by_second = []
        self.ema_5_5_minute_slope_values_by_second = []
        self.ema_5_5_minute_slope = None
        self.slope_within_bounds = False
        self.slope_above_bounds = False
        self.slope_below_bounds = False
        # END TODO remove these ------------------------------------

        self.initialize_ema_variables()
        self.last_ema_minute = None # a datetime when the last EMA was calculated
        self.initialize_historical_minutes_closes()
    
    def initialize_ema_variables(self):
        for period in PERIODS:
            setattr(self, f'ema_{period}', None)

    def initialize_historical_minutes_closes(self):
        """
        Initialize the historical closing prices for the last 'period' minutes.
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
        if shares_held >= 0:
            num_shares = get_max_quantity_long(self.symbol)
            if num_shares > 0:
                if type == 'limit':
                    price_to_buy = round(self.ema_13, 2)
                    log_output(f"Attempting to buy {num_shares} of {self.symbol} at ${price_to_buy}")
                    ALPACA_API.submit_order(
                        symbol=self.symbol,
                        qty=num_shares,
                        side='buy',
                        type='limit',
                        limit_price=price_to_buy,
                        time_in_force='day'
                    )
                elif type == 'market':
                    log_output(f"Attempting to buy {num_shares} of {self.symbol} at market price")
                    ALPACA_API.submit_order(
                        symbol=self.symbol,
                        qty=num_shares,
                        side='buy',
                        type='market',
                        time_in_force='day'
                    )
            else:
                log_output(f"Ignoring buy request for {self.symbol} as no shares can be bought.")
        else:
            # close the short position
            num_shares_to_close = abs(shares_held)
            log_output(f"Attempting to close short position of {num_shares_to_close} of {self.symbol} at market price")
            ALPACA_API.submit_order(
                symbol=self.symbol,
                qty=num_shares_to_close,
                side='buy',
                type='market',
                time_in_force='day'
            )


    def sell(self, type='limit'):
        num_shares_to_sell = get_shares_held(self.symbol)
        if num_shares_to_sell > 0:
            if type == 'limit':
                price_to_sell = round(self.current_price, 2)
                log_output(f"Attempting to sell {num_shares_to_sell} of {self.symbol} at ${price_to_sell}")
                ALPACA_API.submit_order(
                    symbol=self.symbol,
                    qty=num_shares_to_sell,
                    side='sell',
                    type='limit',
                    limit_price=price_to_sell,
                    time_in_force='gtc'
                )
            elif type == 'market':
                log_output(f"Attempting to sell {num_shares_to_sell} of {self.symbol} at market price")
                ALPACA_API.submit_order(
                    symbol=self.symbol,
                    qty=num_shares_to_sell,
                    side='sell',
                    type='market',
                    time_in_force='gtc'
                )
        elif num_shares_to_sell == 0:
            num_shares_to_short = get_max_quantity_short(self.symbol)
            if num_shares_to_short > 0:
                log_output(f"Attempting to short sell {num_shares_to_short} of {self.symbol} at market price")
                ALPACA_API.submit_order(
                    symbol=self.symbol,
                    qty=num_shares_to_short,
                    side='sell',
                    type='market',
                    time_in_force='gtc'
                )
        else:
            log_output(f"Ignoring duplicate short request for {self.symbol} as {num_shares_to_sell} are held.")


    def perform_trade(self, action, type='limit'):
        """
        Perform a trade action (buy/sell).
        :param action: 'buy' or 'sell'
        """
        # Check if there is a current outstanding order
        outstanding_orders = ALPACA_API.list_orders(status='open', symbols=[self.symbol])
        for order in outstanding_orders:
            log_output(f"Requested to perform a {action}, cancelling outstanding {order.side} order found for {self.symbol}:")
            try:
                ALPACA_API.cancel_order(order.id)
            except Exception as e:
                log_output(f"Error cancelling order: {e}")

        if action == 'buy':
            self.buy(type=type)
        elif action == 'sell':
            self.sell(type=type)
        else:
            raise ValueError("Invalid action. Use 'buy' or 'sell'.")


    def log_price_data(self):
        """
        Log the current price and EMA data.
        """
        if self.log:
            log_str = f"{self.current_price:.2f}, "
            for period in PERIODS:
                ema_value = getattr(self, f'ema_{period}', None)
                if ema_value is None:
                    return
                log_str += f"{ema_value:.2f}, "
            log_str = log_str.rstrip(", ")
            log_output(log_str, file=PLOT_FILE)

            # log_str = ""
            # for period in SLOPE_MINUTES:
            #     slope_value = getattr(self, f'ema_5_{period}_minute_slope', None)
            #     if slope_value is None:
            #         return
            #     log_str += f"{slope_value:.4f}, "
            # log_str = log_str.rstrip(", ")
            # log_output(log_str, file=SLOPES_FILE)


    def update_slope_data(self):
        """
        Update the slope data based on the current EMA values.
        """
        ema_5_values = self.ema_5_values_by_minute + [self.ema_5]

        for period in SLOPE_MINUTES:
            num_data_points = period + 1
            if len(ema_5_values) >= num_data_points:
                data_points = ema_5_values[-num_data_points:]
                slope = best_fit_slope(data_points)
                setattr(self, f'ema_5_{period}_minute_slope', slope)

                # this is for maintaining slopes for the last 12 seconds
                slope_list = getattr(self, f'ema_5_{period}_minute_slope_values_by_second', [])
                slope_list.append(slope)
                if len(slope_list) > NUM_SECONDS_FOR_EXIT_CONDITION + CONSECUTIVE_TICKS_FOR_EXIT:
                    slope_list.pop(0)
                setattr(self, f'ema_5_{period}_minute_slope_values_by_second', slope_list)
            else:
                log_output(f"WARNING: Not enough data to calculate {period}-minute slope for {self.symbol}. Expected at least {num_data_points} data points, got {len(ema_5_values)}.")


    def wait_for_order_fill(self, order_side):
        """
        Wait until the order is filled.
        :param order_side: 'buy' or 'sell'
        """
        while True:
            outstanding_orders = ALPACA_API.list_orders(status='open', symbols=[self.symbol])
            if not any(order.side == order_side for order in outstanding_orders):
                break
            time.sleep(0.25)
        log_output(f"{order_side.capitalize()} order filled for {self.symbol}.")


    def buy_max_shares(self):
        num_shares_held = get_shares_held(self.symbol)

        if num_shares_held < 0:
            self.perform_trade('buy', type='market')
            self.wait_for_order_fill('buy')

        self.perform_trade('buy', type='market')
            
        self.holding_long = True
        self.holding_short = False

    
    def sell_max_shares(self):
        num_shares_held = get_shares_held(self.symbol)

        if num_shares_held > 0:
            self.perform_trade('sell', type='market')
            self.wait_for_order_fill('sell')
            self.perform_trade('sell', type='market')
        elif num_shares_held == 0:
            self.perform_trade('sell', type='market')
        else:
            log_output(f"Already in a shorted position ({num_shares_held}) for {self.symbol}.")

        self.holding_long = False
        self.holding_short = True


    def set_latest_minute_ema(self):
        if self.ema_5 is not None:
            now = datetime.now(pytz.UTC)
            if self.last_ema_minute is None:
                self.last_ema_minute = now

                self.ema_5_values_by_minute.append(self.ema_5)
            else:
                if get_seconds_since(self.last_ema_minute) >= 60:
                    self.last_ema_minute = now
                    self.ema_5_values_by_minute.append(self.ema_5)
                    if len(self.ema_5_values_by_minute) > max(SLOPE_MINUTES):
                        self.ema_5_values_by_minute.pop(0)


    def check_exit_conditions(self):
        """
        Check if the exit conditions are met for the current position.
        """
        if not self.ema_5_5_minute_slope_values_by_second:
            log_output(f"WARNING: No slope data available for {self.symbol}. Cannot check exit conditions.")
            return False

        if not len(self.ema_5_5_minute_slope_values_by_second) == NUM_SECONDS_FOR_EXIT_CONDITION + CONSECUTIVE_TICKS_FOR_EXIT:
            log_output(f"WARNING: Not enough slope data to check exit conditions for {self.symbol}. Expected {NUM_SECONDS_FOR_EXIT_CONDITION + CONSECUTIVE_TICKS_FOR_EXIT} seconds, got {len(self.ema_5_5_minute_slope_values_by_second)}.")
            return False
        
        previous_slopes = self.ema_5_5_minute_slope_values_by_second[:NUM_SECONDS_FOR_EXIT_CONDITION]
        consecutive_slopes = self.ema_5_5_minute_slope_values_by_second[-CONSECUTIVE_TICKS_FOR_EXIT:]
        if self.holding_long:
            min_of_previous_slopes = min(previous_slopes)
            if all(slope < min_of_previous_slopes for slope in consecutive_slopes):
                log_output(f"Exit condition met for long position in {self.symbol}.")
                return True

        elif self.holding_short:
            max_of_previous_slopes = max(previous_slopes)
            if all(slope > max_of_previous_slopes for slope in consecutive_slopes):
                log_output(f"Exit condition met for short position in {self.symbol}.")
                return True

        return False


    def check_enter_short_condition(self):
        """
        Check if the conditions to enter a short position are met.
        """
        if self.slope_within_bounds or self.slope_above_bounds:
            if self.ema_5_5_minute_slope is not None and self.ema_5_5_minute_slope < SLOPE_LOWER_BOUND:
                return True
        return False


    def check_enter_long_condition(self):
        """
        Check if the conditions to enter a long position are met.
        """
        if self.slope_within_bounds or self.slope_below_bounds:
            if self.ema_5_5_minute_slope is not None and self.ema_5_5_minute_slope > SLOPE_UPPER_BOUND:
                return True
        return False


    def update(self):
        if len(self.stock_closing_minute_prices) < NUM_CLOSING_PRICES:
            return

        # self.update_slope_data()
        self.log_price_data()

        # if get_minutes_from_market_open() >= MINUTES_UNTIL_TRADING_BEGINS:
        #     if self.check_exit_conditions():
        #         self.reset_to_zero_shares()
        #     else:
        #         if self.check_enter_long_condition():
        #             log_output(f"Conditions met to enter long position for {self.symbol}.")
        #             self.buy_max_shares()
        #         elif self.check_enter_short_condition():
        #             log_output(f"Conditions met to enter short position for {self.symbol}.")
        #             self.sell_max_shares()

        #         if self.ema_5_5_minute_slope is not None:
        #             if self.ema_5_5_minute_slope >= SLOPE_LOWER_BOUND and self.ema_5_5_minute_slope <= SLOPE_UPPER_BOUND:
        #                 self.slope_within_bounds = True
        #                 self.slope_above_bounds = False
        #                 self.slope_below_bounds = False
        #             elif self.ema_5_5_minute_slope < SLOPE_LOWER_BOUND:
        #                 self.slope_within_bounds = False
        #                 self.slope_above_bounds = False
        #                 self.slope_below_bounds = True
        #             elif self.ema_5_5_minute_slope > SLOPE_UPPER_BOUND:
        #                 self.slope_within_bounds = False
        #                 self.slope_above_bounds = True
        #                 self.slope_below_bounds = False


    def set_latest_minute_closed_price(self):
        """
        Sets the latest closed price (by minute) for a symbol.
        """        
        now = datetime.now(pytz.UTC)
        five_minutes_ago = now - timedelta(minutes=5)
        bars = ALPACA_API.get_bars(self.symbol, TimeFrame.Minute, start=five_minutes_ago.isoformat(), end=now.isoformat(), feed='iex')
        if bars:
            closing_price, closing_time = bars[-1].c, bars[-1].t
            if closing_time != self.last_minute_closed:
                self.fill_in_missing_prices(closing_price, closing_time)
                self.add_historical_price(closing_price, closing_time)
        else:
            log_output(f"No bars found for {self.symbol} between {five_minutes_ago} and {now}.")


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
        

    def reset_to_zero_shares(self):
        log_output(f"Resetting shares held for {self.symbol} to zero.")
        num_shares = get_shares_held(self.symbol)
        if num_shares > 0:
            log_output(f"Selling all shares of {self.symbol} at market price.")
            self.perform_trade('sell', type='market')
        elif num_shares < 0:
            log_output(f"Closing short position for {self.symbol} at market price.")
            self.perform_trade('buy', type='market')
        else:
            log_output(f"No shares held for {self.symbol}, nothing to reset.")

        self.holding_long = False
        self.holding_short = False


    def do_five_minute_from_close_processing(self):
        """
        Perform processing for the last 5 minutes before market close.
        """
        self.reset_to_zero_shares()


    def archive_logs(self):
        today = date.today()
        folder_name = today.strftime("%Y-%m-%d")
        month_folder = today.strftime("%Y-%m")

        if not os.path.exists(month_folder):
            os.makedirs(month_folder)

        output_folder_path = os.path.join(month_folder, folder_name)
        if not os.path.exists(output_folder_path):
            os.makedirs(output_folder_path)

        for file in OUTPUT_FILES:
            if os.path.exists(file):
                shutil.move(file, os.path.join(output_folder_path, file))

    def wait_for_next_trade_interval(self):
        """
        Wait until the next trade interval. Each second checks if a new closing price is available.
        """
        next_trade_time = datetime.now(pytz.UTC) + timedelta(seconds=TRADE_INTERVAL_SECONDS)
        while datetime.now(pytz.UTC) < next_trade_time:
            self.set_latest_minute_closed_price()
            time.sleep(1)

    def begin(self):
        """
        Begin the trading bot.
        """
        five_minute_processed = False
        minutes_until_close = get_minutes_until_market_close()
        log_output(f"Beginning bot, minutes until market close: {minutes_until_close}")
        while True:
            clock = ALPACA_API.get_clock()
            if clock.is_open:
                if self.start_time is None:
                    self.start_time = datetime.now(pytz.UTC)
                minutes_until_close = get_minutes_until_market_close(clock=clock)
                try:
                    self.set_latest_minute_closed_price()
                    self.set_current_price()
                    self.set_all_emas()
                    # self.set_latest_minute_ema()

                    if minutes_until_close <= 5:
                        if not five_minute_processed:
                            # self.do_five_minute_from_close_processing()
                            five_minute_processed = True
                    else:
                        self.update()

                except APIError as e:
                    log_output(f"Cancelling all orders due to API Error: {e}")
                    outstanding_orders = ALPACA_API.list_orders(status='open', symbols=[self.symbol])
                    for order in outstanding_orders:
                        log_output(f"Cancelling outstanding {order.side} order found for {self.symbol}:")
                        try:
                            ALPACA_API.cancel_order(order.id)
                        except Exception as e:
                            log_output(f"Error cancelling order: {e}")

                except RuntimeError as e:
                    log_output(f"Runtime error: {e}")

                except Exception as e:
                    log_output(f"An unexpected error occurred: {e}")

                self.wait_for_next_trade_interval()
            else:
                five_minute_processed = False
                self.current_price = None
                self.start_time = None
                # Log the trades
                # orders = get_orders_for_day(self.symbol)
                # for order in orders:
                #     log_output(f"{order['submitted_time']}, \"\", {order['filled_time']}, {order['filled_price']}, {order['side']}, {order['symbol']}, {order['qty']}", file=TRADES_FILE, log_time=False)
                self.archive_logs()

                log_headers()
                wait_for_market_open()


def main():
    while True:
        if ALPACA_API.get_clock().is_open:
            bot = StockBot(SYMBOL, log=True) 
            bot.begin()
            break
        else:
            wait_for_market_open()
            log_headers()


if __name__ == "__main__":
    main()