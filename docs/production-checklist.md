# From sandbox to your real accounts

Do this when everything works in sandbox. It takes about an hour, plus any
wait for Plaid. `F` below means
`sudo -u finances /volume1/finances/app/deploy/synology/finances.sh`.

## 1. Plaid: plan, products, keys

In the Plaid dashboard (dashboard.plaid.com):

- [ ] **Plan.** Check which free plan your dashboard shows:
  - **Trial plan** (teams created from April 15, 2026): free real (Production)
    access for **up to 10 linked logins** ("Items"). **Removing a login
    doesn't free its slot.** No expiry is stated.
  - **Limited Production** (older teams): reportedly capped at about 200 API
    calls per product, and **no Chase, Bank of America or Wells Fargo**
    without full Production. Daily syncing would outgrow it, so you'd need a
    paid Production plan.
- [ ] **Don't submit a Production application** if you want to stay on the
      Trial plan. Once you submit one you can't go back to Trial. Upgrading
      starts billing for Investments and Liabilities, and keeps only the
      products you request in that form. Only do it if you decide on a paid
      plan (for example, for more than 10 logins). Read the cost per login per
      month on Plaid's pricing page first.
- [ ] **Products.** Confirm your plan includes **Transactions**,
      **Investments** and **Liabilities**. The Trial bundle includes all three
      (plus Balance, Auth, Identity, Assets and Statements), but trust what
      your dashboard shows.
  - Without **Liabilities**: enter the mortgage's balance, rate, payment and
    original balance in **Settings**. The dashboard uses those instead.
  - Without **Investments**: investment balances still show, but every
    account's mix shows as "Other".
- [ ] **App name.** If the dashboard asks for an app or company profile to use
      real data on your plan, fill it in. Describe the app as a private,
      read-only household finance tool for two people, self-hosted, no data
      shared with anyone. The app name you enter is what Plaid's window and
      your banks show. (This is not the same as a Production application;
      see above.)
- [ ] **OAuth banks.** Chase, Bank of America, Capital One, US Bank, Citi, Amex,
      Fidelity and others log you in on their own site. In the dashboard's
      OAuth institutions page, check that each of your banks is enabled. Some
      may need a registration step or approval first.
- [ ] **Redirect address.** Under **Developers → API → Allowed redirect URIs**,
      check that `https://<your-nas>.<tailnet>.ts.net/link/oauth` is there for
      Production.
- [ ] **Production secret.** Find it under **Developers → Keys**. The client_id
      stays the same. Don't paste the secret anywhere but `.env`.

## 2. Plan your logins (Trial plan: 10)

One Item = one person's login at one institution. A login that sees several
accounts (checking + savings + card at the same bank) is still one Item.
Write the list before linking:

| Institution | Who links it | Accounts it covers | Item # |
|---|---|---|---|
| e.g. Chase | You | joint checking, your Sapphire | 1 |
| e.g. Chase | Husband | his Freedom card (joint checking hidden as a duplicate) | 2 |
| ... | | | |

Ways to stay within 10:

- **Joint accounts:** link them once, from whichever login sees them. The
  other person's login may not be needed at all if all their accounts there
  are joint.
- **Skip what you don't need:** an institution with nothing you want on the
  dashboard can be left out.
- **Rocket Mortgage:** if Liabilities comes through another login, or you
  enter the mortgage in **Settings**, it can be left out.

## 3. On the NAS: switch to Production

Back up first:

```bash
sudo -u finances /volume1/finances/app/deploy/synology/finances.sh backup
```

Remove the sandbox logins. Do this while the sandbox keys are still in place,
so they're also removed at Plaid. Your category rules and settings are kept.

```bash
sudo -u finances /volume1/finances/app/deploy/synology/finances.sh reset-plaid-data --yes
```

Edit `.env`:

```bash
sudo -u finances vi /volume1/finances/.env
```

Change these two lines:

```
PLAID_ENV=production
PLAID_SECRET=<your Production secret>
```

Restart and check the keys:

```bash
sudo -u finances /volume1/finances/app/deploy/synology/update.sh
```

```bash
sudo -u finances /volume1/finances/app/deploy/synology/finances.sh plaid-check
```

You want `OK: Plaid accepted the keys for production` and
`OK: Plaid accepted the redirect address`. The Accounts page no longer shows
the sandbox banner.

## 4. Link your real accounts

- [ ] **Link one at a time, following your plan.** Each of you links your own
      logins while signed in to Tailscale as yourself. Use **Investment or
      retirement** for Fidelity, Vanguard and E*TRADE, and **Mortgage or loan**
      for Rocket Mortgage.
- [ ] **Check each login after linking.** On **Accounts**:
  - Are the right accounts there?
  - Set **Joint** where it applies.
  - Accounts linked twice are hidden automatically. Check that the visible
    copy is the one you want.
- [ ] **Don't use Remove to "try again".** On the Trial plan it spends a slot.
      If a bank asks you to log in again later, use **Reconnect**, which keeps
      the same slot.

## 5. Check the numbers

- [ ] **Sync and summarize.** Click **Sync now** (the first full sync can take
      a few minutes), then:

  ```bash
  sudo -u finances /volume1/finances/app/deploy/synology/finances.sh summary
  ```

- [ ] **Card payments and transfers left out.** "card payment", "transfer" and
      "investment contribution" should appear under "Left out of spending".
      Nothing like "AUTOPAY", "PAYMENT THANK YOU" or "TRANSFER" should show
      up as spending on the dashboard.
- [ ] **Compare one month against a credit card statement.** The card's
      purchases minus refunds for that month should match the dashboard's
      total for that card.
- [ ] **Categories.** Assign the merchants listed under "Needs a category".
      Check the seeded rules: PayRange → Household, Costco → Groceries,
      Allstate → Insurance (not a payment), Tesla Supercharger/ChargePoint →
      Transport, Paze credits and annual fee refunds → Credits (negative).
- [ ] **Investments.** Run `F holdings` and check each fund's
      Stocks/Bonds/Cash/Other split is sensible. Target-date funds are
      estimated.
- [ ] **Mortgage.** On the dashboard, check the rate, payment and "paid off"
      percentage. If the original balance is missing, add it in **Settings**.
- [ ] **Settings.** Enter both monthly incomes and the home value.

## 6. Your husband

- [ ] **Join Tailscale.** Invite him to the tailnet. He turns on two-factor in
      the account he signs in with.
- [ ] **Allow his email.** Add it to `group:household` in the Tailscale access
      policy and to `HUSBAND_EMAIL` in `.env`, then restart (NAS guide,
      "Adding your husband later").
- [ ] **He links his own logins** from the plan.

## 7. Tidy up and harden

- [ ] **Secrets.** `TOKEN_ENCRYPTION_KEY` is in your password manager. The
      Plaid Production secret is in `.env` only.
- [ ] **Backups.** The nightly backup and Hyper Backup tasks show recent
      successes.
- [ ] **DSM.** Two-factor sign-in is on for your admin account (Personal →
      Security), and DSM security updates are installed automatically
      (Control Panel → Update & Restore).
- [ ] **SSH.** Turn it off when you aren't using it (Control Panel → Terminal &
      SNMP).
- [ ] **Tailscale access.** Rules allow only your two accounts to reach the
      app (port 443 on `tag:finances`).
- [ ] **Sandbox secret.** Optionally rotate it in the Plaid dashboard, since it
      is no longer used.

## Ongoing

- **Reconnect:** some banks ask you to log in again from time to time (OAuth
  consent often lasts about a year). The dashboard shows a warning with a
  link to **Reconnect**.
- **Updates:** after code changes, run `update.sh` on the NAS.
- **New merchants:** check **Categories** now and then for anything that
  needs a category.
