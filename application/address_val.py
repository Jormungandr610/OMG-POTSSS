import requests
from urllib.parse import quote
from django.conf import settings

def verify_address(address):

    encoded_address = quote(address.strip(), safe="")

    url = (
        f"https://api.sthan.io/v2/address-verification/"
        f"usa/balanced/{encoded_address}"
    )

    headers = {
        "Authorization": f"Bearer {settings.STHAN_API_KEY}"
    }

    response = requests.get(
        url,
        headers=headers,
        timeout=10
    )

    response.raise_for_status()

    data = response.json()

    return data["Result"]