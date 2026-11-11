# Running on a Synology NAS (DS218, DSM 7.2)

The app runs directly on DSM, without Docker. It runs as its own DSM user
(`finances`) and listens only on the NAS itself (127.0.0.1). The Tailscale
package gives it an HTTPS address that only you two can open.

It takes about 30–45 minutes. Commands go in an SSH session to the NAS (see
"Connecting over SSH" at the end). `sudo` asks for your DSM admin password.

## 1. Packages (Package Center)

- **Tailscale**: install it, open it and sign in to your tailnet.
- **Git Server**: installs the `git` command. You don't need to set anything
  up in it.

## 2. A user for the app (Control Panel → User & Group → Create)

- Name: `finances`. Give it a long random password and save it in your
  password manager. Nobody signs in with it.
- Don't add it to the `administrators` group.
- On the **Applications** step, deny everything (DSM, File Station, SMB, ...).

## 3. A shared folder (Control Panel → Shared Folder → Create)

- Name: `finances`, on Volume 1. Tick **Hide this shared folder in "My Network
  Places"**. Don't encrypt it: an encrypted folder has to be unlocked by hand
  after every restart, so the app couldn't start on its own.
- Permissions: `finances` → **Read/Write**. Every other user, including
  `guest`, → **No access**.

The app's database and settings (`.env`) live here.

## 4. Get the code onto the NAS

Make a read-only "deploy key" so the NAS can download this private repository.
It's a key that only allows downloading this one repository, nothing else in
your GitHub account.

```bash
sudo -u finances mkdir -p /volume1/finances/.ssh
```

```bash
sudo -u finances ssh-keygen -t ed25519 -N "" -C "ds218-finances" -f /volume1/finances/.ssh/deploy_key
```

Synology shared folders use their own permission system (ACLs), which makes
every file look open to everyone (`0777`). The folder's sharing settings still
keep other users out, but SSH refuses a key that looks open. Take the key file
out of the ACL system and make it private to `finances`:

```bash
sudo /usr/syno/bin/synoacltool -del /volume1/finances/.ssh/deploy_key
```

```bash
sudo chmod 600 /volume1/finances/.ssh/deploy_key
```

```bash
sudo ls -l /volume1/finances/.ssh/deploy_key
```

The last command should start with `-rw-------` and show `finances`.

```bash
sudo -u finances cat /volume1/finances/.ssh/deploy_key.pub
```

Copy the line that starts with `ssh-ed25519`. On GitHub open the repository →
**Settings → Deploy keys → Add deploy key**. Title it `DS218`, paste the line,
and leave **Allow write access** unticked. (That line is the public half. It's
safe to paste. The private half never leaves the NAS.)

Then download the code:

```bash
sudo -u finances env GIT_SSH_COMMAND="ssh -i /volume1/finances/.ssh/deploy_key -o IdentitiesOnly=yes -o UserKnownHostsFile=/volume1/finances/.ssh/known_hosts -o StrictHostKeyChecking=accept-new" git clone -b backend git@github.com:jssccao/personal-financies.git /volume1/finances/app
```

## 5. Install

```bash
cd /volume1/finances && sudo -u finances /volume1/finances/app/deploy/synology/install.sh
```

The first run takes a few minutes. It:

- installs `uv` (checksum-verified)
- installs Python 3.12 inside the folder (DSM's own Python 3.8 isn't touched)
- installs the app
- asks for your two Tailscale sign-in emails
- creates `.env` with new secret keys
- creates the database

When it finishes, **save the `TOKEN_ENCRYPTION_KEY` in your password manager**.
Without it, a restored backup can't use the saved bank links and every account
would have to be linked again. To see the key:

```bash
sudo -u finances grep TOKEN_ENCRYPTION_KEY /volume1/finances/.env
```

## 6. Start the app at boot (Control Panel → Task Scheduler)

**Create → Triggered Task → User-defined script**

- General: Task `Finances app`, User `finances`, Event **Boot-up**
- Task Settings → Run command:
  `bash /volume1/finances/app/deploy/synology/run.sh`

**Create → Scheduled Task → User-defined script**

- General: Task `Finances backup`, User `finances`
- Schedule: Daily, 3:10 AM
- Task Settings → Run command:
  `bash /volume1/finances/app/deploy/synology/backup.sh`

If `finances` isn't offered as the user, choose `root` and use
`sudo -u finances bash /volume1/finances/app/deploy/synology/run.sh` (and the
same for backup.sh) as the command instead.

Select **Finances app** and click **Run** to start it now. Check it:

```bash
sudo -u finances /volume1/finances/app/deploy/synology/status.sh
```

You should see `Health check: OK`.

## 7. Tailscale: HTTPS address and access rules

In the Tailscale admin console (login.tailscale.com):

1. **DNS**: MagicDNS and HTTPS Certificates on (if not already).
2. **Access controls**: switch to the **JSON editor**. A new tailnet has one
   "allow all" rule (`"src": ["*"], "dst": ["*"], "ip": ["*"]`). Replace that
   whole `"grants": [ ... ],` block with the one below, using your two
   Tailscale sign-in emails. If the file already has a `tagOwners` section,
   add the `tag:finances` line to it instead of adding a second one (same for
   `groups`). Leave the
   other sections (such as `"ssh"`) as they are. The second grant keeps your
   own access to DSM and SSH over Tailscale. Drop it if you only manage the
   NAS from home.

   ```json
   "groups": {
     // Add your husband's email here when he joins the tailnet.
     "group:household": ["you@example.com", "him@example.com"],
   },

   "tagOwners": {
     "tag:finances": ["autogroup:admin"],
   },

   "grants": [
     // You two can open the finances app (HTTPS) on the NAS.
     { "src": ["group:household"], "dst": ["tag:finances"], "ip": ["tcp:443"] },
     // You can manage the NAS (DSM and SSH) over Tailscale.
     { "src": ["you@example.com"], "dst": ["tag:finances"], "ip": ["tcp:5000", "tcp:5001", "tcp:22"] },
     // Everyone can reach their own devices.
     { "src": ["autogroup:member"], "dst": ["autogroup:self"], "ip": ["*"] },
   ],
   ```

   If your husband hasn't joined Tailscale yet, list only your email in
   `group:household` for now (see "Adding your husband later" below).

   After this, your devices and your husband's can't reach each other over
   Tailscale, only the NAS app and each person's own devices. Your home
   network isn't affected.
3. **Machines** → the NAS → ⋯ → **Edit ACL tags** → add `tag:finances`. (This
   only works after step 2, which defines the tag. Tagged devices don't hit
   the 180-day key expiry.)

Then on the NAS, check the Tailscale version. It needs 1.52 or newer. If it's
older, update it in Package Center.

```bash
/var/packages/Tailscale/target/bin/tailscale version
```

Turn on Tailscale Serve (HTTPS on the tailnet → the app):

```bash
sudo /var/packages/Tailscale/target/bin/tailscale serve --bg 8471
```

```bash
/var/packages/Tailscale/target/bin/tailscale serve status
```

The status shows the address, like `https://ds218.tail1234.ts.net`. Open it on
a phone or laptop signed in to Tailscale and you'll see the dashboard (still
sample data until Plaid is connected). The setting survives restarts.

If that address shows a DSM page or an error instead, port 443 is taken on the
NAS. Use another port:

```bash
sudo /var/packages/Tailscale/target/bin/tailscale serve --bg --https=8443 8471
```

Then also change `tcp:443` to `tcp:8443` in the access rules.

## 8. Off-NAS backups (Hyper Backup)

`backups/` gets a fresh database copy every night (the newest 30 are kept).
They're on the same disk as the database, so also copy them somewhere else.
In Hyper Backup, create a task to a USB drive or cloud storage, select
`finances/backups`, turn on client-side encryption, and schedule it after 3:10
AM, for example 4:00 AM.

## 9. Plaid keys

1. Sign in at dashboard.plaid.com → **Developers → Keys**. Note the
   **client_id** and the **Sandbox** secret. Don't paste them anywhere but
   `.env`.
2. **Developers → API → Allowed redirect URIs**: add your app's address
   followed by `/link/oauth`, e.g. `https://ds218.tail1234.ts.net/link/oauth`
   (the address from `tailscale serve status`). Banks that log in on their own
   site (Chase, Bank of America, Capital One, ...) send you back there.
   You only type it into Plaid; there's no need to open it. (Before step 4
   it shows "Not Found", because that page arrives with the update.)
3. Edit `.env`:

   ```bash
   sudo -u finances vi /volume1/finances/.env
   ```

   Set (or add) these lines. Remove any `#` in front of them.

   ```
   PLAID_ENV=sandbox
   PLAID_CLIENT_ID=your client_id
   PLAID_SECRET=your sandbox secret
   PLAID_REDIRECT_URI=https://ds218.tail1234.ts.net/link/oauth
   ```

   In `vi`: press `i` to type, `Esc` then `:wq` and Enter to save.
4. Update and restart: run `update.sh` (below).

Open **Accounts** in the app. In sandbox, every bank is a test bank: log in
with `user_good` / `pass_good` (code `1234` if asked).

## Everyday commands

Update to the latest version (after each build step):

```bash
sudo -u finances /volume1/finances/app/deploy/synology/update.sh
```

Status and recent log lines:

```bash
sudo -u finances /volume1/finances/app/deploy/synology/status.sh
```

Full log:

```bash
sudo -u finances tail -n 50 /volume1/finances/logs/app.log
```

Stop it:

```bash
sudo -u finances /volume1/finances/app/deploy/synology/stop.sh
```

Start it:

```bash
sudo -u finances /volume1/finances/app/deploy/synology/run.sh
```

Edit settings (then run update.sh or stop/start):

```bash
sudo -u finances vi /volume1/finances/.env
```

## Adding your husband later

If he wasn't on Tailscale at install time, enter `husband@pending.invalid` when
`install.sh` asks for his email. `.invalid` can never be a real address. When
he joins:

1. Tailscale admin console → **Users → Invite users**. He signs in with the
   account he prefers (Google, Apple, ...) and turns on two-factor there.
2. Copy his email as shown in **Users**, and add it to `group:household` in
   the access policy.
3. Edit `HUSBAND_EMAIL=` in `.env`:

   ```bash
   sudo -u finances vi /volume1/finances/.env
   ```

4. Restart the app (`stop.sh`, then `run.sh`, as above).

## Transactions and categories

Transactions sync daily at 5 AM (NAS time) and whenever you press **Sync now**
on the dashboard or the Accounts page. The **Categories** page lists merchants
that need a category, lets you change any merchant's category, and manages the
rules; **Settings** holds incomes, home value and mortgage details Plaid
doesn't provide. The same can be done from SSH: `F` below stands for
`sudo -u finances /volume1/finances/app/deploy/synology/finances.sh`.

| What | Command |
|---|---|
| Merchants with no category, biggest first | `F uncategorized` |
| Give a merchant a category (creates a rule) | `F add-rule "blue bottle" Dining` |
| Leave a merchant out of spending | `F add-rule "venmo" Exclude` |
| What is stored: counts, spending by category, what was left out | `F summary` |
| Each investment holding and its Stocks/Bonds/Cash/Other split | `F holdings` |
| List rules / categories | `F rules` / `F categories` |
| Delete a rule | `F delete-rule 12` |
| Sync now from SSH | `F sync` |
| Check Plaid keys and redirect address | `F plaid-check` |
| Sandbox only: make logins need a new bank login (to try Reconnect) | `F sandbox-break-login` |

A rule's pattern matches anywhere in the merchant name, ignoring case. Higher
`--priority` wins (default 60; the built-in rules use 50–100).

## Restoring a backup

1. Stop the app (`stop.sh` above).
2. Copy the backup over the database. Use the backup's real file name:

   ```bash
   sudo -u finances cp /volume1/finances/backups/finances-YYYYMMDD-HHMMSS.db /volume1/finances/data/finances.db
   ```

3. Remove the database's temporary files:

   ```bash
   sudo -u finances rm -f /volume1/finances/data/finances.db-wal /volume1/finances/data/finances.db-shm
   ```

4. Start the app (`run.sh` above).

If you restore onto a new NAS, also restore `.env`, or at least its
`TOKEN_ENCRYPTION_KEY`.

## Connecting over SSH

Turn on SSH in Control Panel → Terminal & SNMP. Then, from Terminal (Mac) or
PowerShell (Windows) on a computer at home:

```bash
ssh your-admin-user@192.168.x.x
```

## Security notes

- The app accepts only requests from the NAS itself that carry a Tailscale
  sign-in email, and only your two emails. Tailscale Serve is the only way in
  from outside. The NAS's normal network doesn't expose it.
- Two-factor sign-in comes from the accounts you use to sign in to Tailscale.
  Turn it on in both.
- Anyone who can run programs on the NAS (DSM administrators) could reach the
  app directly. Keep the admin accounts to yourselves, with two-factor on DSM
  sign-in too (Personal → Security → 2-Factor Authentication).
- You can turn SSH off again when you aren't using it.
