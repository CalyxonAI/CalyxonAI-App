import requests
import datetime

def get_openai_remaining_balance(api_key):
    headers = {"Authorization": f"Bearer {api_key}"}
    
    # 1. Get the Hard Limit (Total Budget)
    # sub_req = requests.get("https://api.openai.com/v1/dashboard/billing/subscription", headers=headers)
    # print(sub_req)
    # if sub_req.status_code != 200:
    #     return "Error: Could not fetch subscription info."
    
    # hard_limit = sub_req.json().get("hard_limit_usd", 0)

    # 2. Get Total Usage for the current period
    # Billing cycles usually start on the 1st of the month
    start_date = datetime.date.today().replace(day=1).isoformat()
    end_date = datetime.date.today().isoformat()
    
    usage_url = f"https://api.openai.com/v1/dashboard/billing/usage?start_date={start_date}&end_date={end_date}"
    usage_req = requests.get(usage_url, headers=headers)
    
    if usage_req.status_code != 200:
        return "Error: Could not fetch usage info."
    
    # Usage is often returned in cents, so we divide by 100
    total_usage_cents = usage_req.json().get("total_usage", 0)
    total_usage_usd = total_usage_cents / 100

    remaining = hard_limit - total_usage_usd
    return round(remaining, 2)

# Usage
KEY = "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" 
print(f"Remaining USD: ${get_openai_remaining_balance(KEY)}")