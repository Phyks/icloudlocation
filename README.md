iCloud to self-host location backend
====================================

Apple iCloud "Find My" only lets you see your latest position, but sometimes
you want to scroll back in time and find previous positions. This daemon periodically reads your iPhone location from iCloud and stores it in
Nextcloud Maps or Dawarich so you can view the location history.


## Installation

First, git clone and install the dependencies with Python 3.10 or newer:

```bash
git clone …
cd icloudlocation
python -m venv .venv
./.venv/bin/pip install -r requirements.txt
```

Then, set up the configuration:

```bash
cp config.example.ini config.ini
$EDITOR config.ini
```

Keep the configured `cookie_directory` private: it contains session data. If
you put credentials in `config.ini`, keep that file private too. Use a dedicated
backend token where supported.
Run only one process per cookie directory, including when using the `icloud`
CLI to update the same session.

### Apple password and saved sessions

You can leave `apple.password` out of the INI. PyiCloud can reuse a saved
session, but if Apple stops accepting that session, a fresh login may need
your password and, in some cases, interactive verification.

- **System keyring:** Run `icloud auth login` as the daemon's user with the
  same account and `--session-dir` as the daemon, and choose to save the
  password. The keyring must be accessible and unlocked when the daemon starts.
- **Headless systemd service:** Point `ICLOUD_PASSWORD_FILE` at a UTF-8
  file containing only the password. With systemd, provision an encrypted
  credential and add these settings under `[Service]`:

  ```ini
  LoadCredentialEncrypted=apple-password:/etc/credstore.encrypted/apple-password
  Environment=ICLOUD_PASSWORD_FILE=%d/apple-password
  ```

  The environment variable contains the file path. The file takes precedence
  over `apple.password`, which remains supported for existing setups.
- **Saved session only:** Sign in interactively as described below and decline
  to save the password. Run the daemon without a password source. To skip
  keyring lookup in this mode, set `PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring`
  for the daemon. If Apple rejects the saved session and requires a new sign-in,
  stop the daemon, sign in again, and restart it.

### Backend credentials

For Nextcloud, omit `nextcloud.password` and point `NEXTCLOUD_PASSWORD_FILE`
at a UTF-8 file containing the Nextcloud app password. For Dawarich, omit
`dawarich.api_key` and point `DAWARICH_API_KEY_FILE` at a UTF-8 file containing
the API key. A configured file takes precedence over the corresponding INI
value. Existing INI credentials still work when no file is configured.

For an encrypted systemd credential, use the matching pair under `[Service]`:

```ini
# Nextcloud
LoadCredentialEncrypted=nextcloud-password:/etc/credstore.encrypted/nextcloud-password
Environment=NEXTCLOUD_PASSWORD_FILE=%d/nextcloud-password

# Dawarich
LoadCredentialEncrypted=dawarich-api-key:/etc/credstore.encrypted/dawarich-api-key
Environment=DAWARICH_API_KEY_FILE=%d/dawarich-api-key
```

## Usage

Replace any existing cron job with a single long-running process:

```bash
./.venv/bin/python post_icloud_location.py --config config.ini
```

The process runs in the foreground for use under a supervisor such as systemd.
It polls immediately, then every 300 seconds by default. Each poll asks Find My
for a location fix, which can use device battery. The daemon keeps one PyiCloud
client and asks Apple for an extended login every 3600 seconds by default.
PyiCloud persists session updates in `cookie_directory` and handles Find My
reauthentication if Apple rejects the live session. Set `poll_interval` and
`token_refresh_interval` in `[daemon]` to change the intervals (in seconds).
A failed poll or post is logged and the daemon tries again on the next poll.

Pass `--once` for a single poll and upload, or omit `--config` to read the INI
from stdin. `--once` exits nonzero if no location was posted.

### Does Find My need 2FA?

Usually no verification code is needed for Find My. The daemon uses PyiCloud's
[documented `pause_2fa` mode](https://github.com/timlaing/pyicloud/blob/2026.12.4/docs/guides/authentication.md#minimal-authentication-for-find-my-pause_2fa)
and can reuse a saved trusted session when one is available. You can leave 2FA
enabled on your Apple Account and remove any `code_2fa` entry from the INI.

Apple decides whether limited access is available and how long sessions last.
If Apple requires verification before granting Find My access, stop the daemon,
sign in interactively using the same account and cookie directory, then restart:

```bash
./.venv/bin/icloud auth login --username apple_username --session-dir /path/to/cookie_directory
```

## License

Code published under an MIT license.

```
Copyright 2024 Phyks

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```
