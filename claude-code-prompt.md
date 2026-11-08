# Build a private household finance backend (Plaid)

## Goal
Build a small, secure web service for two people (me and my husband) that links our real financial accounts through Plaid, stores the data, and serves it to an existing dashboard page. This is a private tool for two users only, not a product.

## Files I'm giving you
- `household-finances.html`: the finished dashboard front end. It loads `GET /api/finances` from the same origin on page load and falls back to sample data if that fails. Do not redesign it. Small edits are fine if you tell me why.
- `feed-spec.md`: the exact JSON format `/api/finances` must return. Treat it as the contract.

## Institutions to link
US Bank, Bank of America, Chase, Capital One, American Express, Bilt, Citi, E*TRADE, Fidelity, Rocket Mortgage, Vanguard. I've confirmed all are available in Plaid. Each of us will link our own logins.

## Before you write code, ask me
1. Preferred language and framework. If I have no preference, choose something simple and well supported (TypeScript with Express, or Python with FastAPI) and explain the choice in two sentences.
2. Where I want to host it (a managed host like Render or Fly.io, or a home server reached through Tailscale). Don't assume.
3. Which Plaid products my plan includes (Transactions, Investments, Liabilities). If Liabilities isn't included, add manual entry for mortgage balance, rate and payment.

## Requirements

**Plaid**
- Start in the **sandbox** environment. Use `PLAID_ENV` so production is a config change, not a code change.
- Use Plaid Link to connect accounts. Request Transactions, Investments and Liabilities only where I have the products; request others as optional so linking doesn't fail.
- Exchange public tokens on the server. Never send access tokens to the browser.
- Use `/transactions/sync` with a stored cursor per linked item, and handle added, modified and removed transactions.
- Pull investment holdings and compute an allocation per account (Stocks, Bonds, Cash, Other) for the feed's `allocation` field.
- Pull liabilities for the mortgage and credit cards (balance, rate, payment).
- Handle institutions that need re-authentication: show a "reconnect" link, don't fail silently.
- Sync on a schedule (daily) plus a manual "sync now" action. Respect rate limits and retry with backoff.
- Handle Plaid webhooks only if hosting allows it. Otherwise rely on the schedule.

**Data and security**
- Store data in SQLite (or Postgres if hosting needs it). Include migrations.
- Encrypt Plaid access tokens at rest. Keep all secrets in environment variables. Provide `.env.example` and add `.env` to `.gitignore`.
- Never log tokens, secrets or full account numbers. Redact them in error output.
- Require login on every route except the login page. Allow only two email addresses, configured by environment variable. Use a managed login option if hosting offers one, with two-factor authentication. Do not write password handling yourself.
- HTTPS only in production, secure cookies, CSRF protection and sensible security headers.
- Add a database backup approach and describe how to restore.

**Cleaning the data (important)**
- Exclude from spending: credit card payments, transfers between our own accounts, and investment contributions. Otherwise totals double count.
- Spending amounts are positive. Refunds and credits are negative. Payments are excluded.
- Map Plaid categories to our own category names through an editable `category_rules` table: merchant pattern, category, priority. Seed it with these categories: Housing, Groceries, Dining, Transport, Utilities, Insurance, Shopping, Travel, Health, Entertainment, Subscriptions, Household, Credits.
- Seed rules I've already decided: PayRange is Household (laundry), Costco is Groceries, Allstate payments are Insurance (these are real charges, not card payments), Tesla Supercharger and ChargePoint are Transport, Paze credits and annual fee refunds are Credits.
- Clean merchant names the way the dashboard does: remove processor prefixes such as `TST*`, `SQ *`, `DD *`, `PAYPAL *`, then trailing store numbers and codes.
- Anything unmatched is "Uncategorized". Add a simple page or CLI command to list unmatched merchants and assign a category, which creates a rule.

**Ownership**
- Each account's `owner` is `me`, `husband` or `joint`. Default to whoever linked it, with a way for me to mark an account joint.

**Manual settings**
- A small settings table and page for values Plaid can't provide: home value, monthly income for each of us, and the mortgage's original balance if Plaid doesn't return it. Include them in the feed.

**API**
- `GET /api/finances` returns exactly the format in `feed-spec.md`. Include at least the last 3 full months of transactions. Liabilities have negative balances.
- Also serve `household-finances.html` from the same site.

## How to work
1. Propose a short plan and the project structure, then wait for my OK.
2. Build in this order, stopping after each step for me to check: (a) skeleton, login and database; (b) Plaid Link in sandbox with fake accounts; (c) transaction sync and cleaning rules; (d) investments and liabilities; (e) `/api/finances` working with the dashboard; (f) settings page and category cleanup; (g) deployment instructions.
3. Write tests for the cleaning rules (payments excluded, transfers excluded, prefixes removed) and for the feed format.
4. Don't connect real accounts until I say so. Don't ask me to paste secrets into chat; tell me which environment variables to set.
5. At the end, give me a checklist for moving from sandbox to production, including how to apply for Plaid production access, and a README that covers setup, running locally, deploying and adding or removing a linked account.

## Out of scope
Multi-user signup, payments or transfers, trading, any write access to our accounts. This tool is read-only.
