# Household finances: data feed spec

`household-finances.html` loads data from `GET /api/finances` on the same site it is hosted on (or from a JSON file chosen with "Import CSV or JSON"). If the request fails, it keeps showing sample data.

## JSON format

```json
{
  "monthlyIncome": { "me": 7600, "husband": 6600 },
  "accounts": [
    { "name": "Joint checking", "type": "cash", "owner": "joint", "balance": 8420 },
    { "name": "Her 401(k)", "type": "investment", "owner": "me", "balance": 148200,
      "allocation": { "Stocks": 0.8, "Bonds": 0.17, "Cash": 0.03 } },
    { "name": "Home (estimated value)", "type": "property", "owner": "joint", "balance": 640000 },
    { "name": "Rewards Visa", "type": "credit", "owner": "me", "balance": -2140 },
    { "name": "Mortgage", "type": "loan", "owner": "joint", "balance": -412000,
      "originalBalance": 480000, "rate": 6.1, "payment": 2910 }
  ],
  "transactions": [
    { "date": "2026-10-14", "description": "Trader Joe’s", "amount": 84.12,
      "category": "Groceries", "account": "Rewards Visa", "person": "me" }
  ]
}
```

- `type`: cash, investment, property, credit, loan
- `owner` / `person`: me, husband, joint
- Liabilities (credit, loan) have **negative** balances. Spending is a **positive** amount; send only purchases, not payments or transfers.
- Include at least the last two full months of transactions so the month-over-month and recurring-bill views work.

## What the backend must do

1. Link accounts through an aggregator (Plaid, or SimpleFIN or Teller) for both people.
2. Sync accounts and transactions on a schedule and store them in a database.
3. Map the aggregator’s categories to your own category names.
4. Serve the JSON above at `/api/finances`, behind a login, over HTTPS.
5. Host `household-finances.html` on that same site so the request is same-origin.
6. Keep API keys and access tokens on the server only.

Home value and monthly income are not provided by aggregators, so keep them as manual settings.
