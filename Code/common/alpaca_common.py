import os
from .project_constants import ACCOUNT_TO_USE
from alpaca_trade_api.rest import REST




def initialize_api(account=ACCOUNT_TO_USE):
    """
    Initializes and returns the Alpaca REST API client using the provided account credentials.
    
    :param account: A dictionary containing environment variables names for the API_KEY, SECRET_KEY, and BASE_URL.
    :return: An instance of the Alpaca REST API client.
    """

    api_key = os.getenv(account["API_KEY"])
    secret_key = os.getenv(account["SECRET_KEY"])
    base_url = os.getenv(account["BASE_URL"])

    if not all([api_key, secret_key, base_url]):
        raise ValueError("API credentials are not fully set in environment variables.")

    return REST(api_key, secret_key, base_url, api_version='v2')