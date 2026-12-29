# Security — Echo Home Control, in simple words

Please read this before you use Echo Home Control.
It explains, in plain language, what is safe, what is risky,
and what control you keep.

## The digital key

- You log in **once**, on Amazon's own website, in your own browser.
- We never see your password. We never see your OTP / 2FA code.
  You type those only on Amazon's page.
- After login, Amazon gives this program a **digital key**.
  The key is how the program talks to your Echo without asking
  for your password every time — like the Alexa app staying
  logged in on your phone.
- The key is stored **locked (encrypted)** on your own computer
  or server. It is never put in GitHub, never sent to us,
  and never shared with anyone.
- Treat the key like a password. Do not copy it, do not share
  the folder it is in, and do not put it in a backup that
  other people can open.

## What this program can do

Only these things:

- See your Echo devices
- Make Echo speak or announce a message
- Change volume, or stop playback
- See, run, create, edit, and delete routines
  (editing and deleting ask you to confirm, and a backup
  of the routine is saved first)

## What this program cannot do

These buttons do not exist in our code:

- No shopping or purchases
- No calls and no Drop In
- No voice history
- No shopping lists or to-do lists
- No door locks
- No Alexa Guard on/off

They are also blocked inside routines, unless you clearly
approve one specific routine yourself.

## Risks we cannot remove — please understand these

1. **The key is powerful.**
   Amazon decides what the key can do, and Amazon's key can do
   a lot: locks, lists, voice history, Guard, calls, routines.
   Our program only uses the small list above, but we cannot
   make Amazon's key smaller. If someone steals the key,
   that is serious. This is why it is stored locked, and why
   you must not share it.

2. **Amazon did not officially give us this way in.**
   Amazon offers no public way for a program like this to make
   an Echo speak or edit routines. So this program talks to
   Amazon the same way the Alexa app does.
   Amazon can stop this at any time, or flag the account.
   If that happens, the program may simply stop working.
   Use it only if you accept this risk.

3. **Anyone can copy the code.**
   The code is public. Copying it is useless without your key,
   because the key is never inside the code. Your key stays
   on your device only.

## How we protect you

- **Password never seen:** login happens on Amazon's page only.
- **Key locked away:** encrypted storage, locked file,
  never in GitHub, chat, or logs.
- **Only allowed actions exist:** dangerous actions were
  removed from the code, not just hidden.
- **Safe messages:** special voice commands hidden inside a
  message are removed, messages have a size limit, and only
  Echo devices you allow can be used.
- **No spam:** limits on how many messages and routine edits
  can be sent, so your home and your account are not flooded.
- **Record kept:** sends and routine changes are written in a
  log on your device, so you can check what happened. The log
  contains hashes, not your message text or your key.
- **Local only:** the control page works only on your own
  computer by default, and needs its own password key.
  Do not open it to the internet.
- **No tracking:** no telemetry, no update checks, no sending
  your data to us or anyone else. The program talks only
  to Amazon.

## Your control — stop access anytime

You can cut off this program's access whenever you want:

1. Go to Amazon → **Manage Your Content and Devices** → **Devices**.
2. Find the Alexa app registration created on the day you
   logged in with this program.
3. Click **Deregister**.

Access stops. Your real Echo device is a separate entry —
do not deregister that one unless you want to remove the Echo
itself.

If you think your key may have leaked: deregister as above,
change your Amazon password, turn on 2FA, and delete the
program's state folder (`work/`).

Safer option: use a separate Amazon account just for Echo.
Then even a leaked key can reach less. The downside is losing
your existing routines, devices, and Prime/music links on
that account. Your choice.

## For public users

- Each person logs in with their own Amazon account.
- Each person's key stays on their own computer or server.
- We do not collect keys, passwords, or usage data.
- Never share your key or your state folder with anyone,
  including us. Nobody helping you should ever ask for it.

## Report a security problem

If you find a security problem, please do not post keys,
passwords, or private account details in public.
Open a GitHub issue with only a general description
("the key file can be read by other users", for example),
and wait for a reply before sharing details.

---

## Technical appendix (short)

- Auth: browser paste-URL enrollment (PKCE), refresh token +
  mac_dms stored AES-256-GCM encrypted, file mode 600. Vault key
  from `ECHO_HOME_CONTROL_VAULT_KEY` if set, else a generated
  `vault.key` file (mode 600) in the same state folder — so
  encryption protects against accidental sharing of the vault
  file alone, not against theft of the whole state folder.
  OS keychain storage is not implemented yet.
- Wrapper: allowlist only (devices, speak, announce, volume,
  stop, routine list/backup/create/edit/delete/run). Many
  upstream methods for blocked capabilities were removed from
  the vendored fork (Apache-2.0, attribution kept; see
  vendor/STRIPPED.md). The vendored login code still contains
  upstream password/TOTP paths, but this program's login flow
  never asks for or uses a password. Importing vendor internals
  directly bypasses the wrapper guards.
- Input: SSML escaped, 500-char text cap, routine payload
  schema validation + 64KB cap, device allowlist by serial,
  audit log hash-only.
- Network: program calls Amazon endpoints (the vendored client
  builds regional Amazon URLs); HTTP API binds 127.0.0.1
  by default, bearer token mode 600, constant-time compare,
  `/health` only unauthenticated endpoint; remote access only
  via Tailscale/SSH tunnel, never port-forward.
- Rate caps: 60 sends/day, 5/min burst, 20 routine edits/day,
  backoff on 429.
- Supply chain: vendored third-party code with pinned direct
  dependency versions (transitive versions resolved by pip);
  no runtime dependence on the upstream developer.
- State: `$ECHO_HOME_CONTROL_STATE`, else project `work/`,
  else per-user state dir; never in git or Docker image.
