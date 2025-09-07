
def calculate_smoothing_factor(period):
    """Calculate the smoothing factor for EMA."""
    return 2 / (period + 1)


def calculate_ema(current_price, prev_ema, smoothing_factor):
    """Calculate EMA given current price and previous EMA."""
    return (smoothing_factor * current_price) + ((1 - smoothing_factor) * prev_ema)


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