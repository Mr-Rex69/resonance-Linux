# Resonance Linux Companion

A standalone Linux desktop companion for [Resonance](https://resonance.env.pm). It watches music players through MPRIS, submits completed listens (scrobbles) to a Resonance account, publishes live Now Playing to the Resonance website, and displays Discord Rich Presence.

It does **not** play audio, capture audio, control players, or scrape browser tabs.

This directory is designed to be usable as its own project. You can copy the **contents of this directory** into a new Git repository without bringing along the Android application.

## Contents

```text
linux-companion/
├── README.md
├── pyproject.toml
├── resonance_linux/
│   ├── __init__.py
│   ├── cli.py
│   └── daemon.py
└── systemd/
    └── resonance-linux.service
```

The Python package and `pyproject.toml` are the application. The CLI generates a user systemd service when you run `resonance-linux install-service`; the service template in `systemd/` is included for reference and packaging.

## Features

- Detects MPRIS-compatible media players using `playerctl`.
- Lets you explicitly choose which players are allowed to scrobble.
- Supports browser domain allowlisting for browser MPRIS players that expose `xesam:url`.
- Counts actual Playing time and submits a scrobble after half the track duration, capped at four minutes. Tracks with unknown duration use a four-minute threshold.
- Stores pending scrobbles in SQLite and retries failed delivery with bounded backoff.
- Publishes live Now Playing to the Resonance website (enabled by default for new configurations).
- Publishes Discord Rich Presence using the Listening activity type, track and artist/album details, playback timestamps, and artwork when the artwork lookup returns a usable image.
- Runs as a per-user systemd service.

## Requirements

- Linux desktop session with a working D-Bus session bus.
- Python 3.10 or newer.
- `playerctl`.
- `systemd --user` (only needed for automatic background startup).
- Discord desktop application running in the same user session (only needed for Discord Rich Presence).
- A working desktop Secret Service/keyring backend, such as GNOME Keyring or a correctly configured KDE Wallet/Secret Service integration. The Resonance access token is stored in the keyring.

### Install system dependencies

**Arch Linux / EndeavourOS / Manjaro**

```bash
sudo pacman -S --needed git python python-pip playerctl libsecret gnome-keyring
```

**Debian / Ubuntu**

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip playerctl libsecret-1-0 gnome-keyring
```

On KDE Plasma, make sure the Secret Service/KWallet integration is installed, unlocked, and available to applications in your graphical session. Do not work around keyring problems by putting the bearer token in the JSON config file.

## Install from a checkout

Clone the project (replace the URL with the URL of your standalone repository if you have moved it):

```bash
git clone https://github.com/Mr-Rex69/resonance-android.git
cd resonance-android/linux-companion
```

Create a virtual environment and install the companion:

**Bash / Zsh**

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .
```

**Fish**

```fish
python -m venv .venv
source .venv/bin/activate.fish
python -m pip install --upgrade pip
python -m pip install .
```

Keep the `.venv` directory in place after installation. The systemd service runs the executable installed inside that environment.

## First-time setup

Run the following commands from the project directory with the virtual environment activated.

### 1. Sign in to Resonance

```bash
resonance-linux login
```

Enter your Resonance username and password when prompted. The password is requested without echoing it. The access token is saved to your desktop keyring; it is not written to the config file.

Signing in also creates the default configuration, including the Discord Application ID used by this companion.

### 2. Start the music apps you want to use

Start each native music app or browser first. Check which MPRIS players are visible:

```bash
playerctl -l
```

If this prints no players, the app is not currently exposing an MPRIS session. Check the player's Linux MPRIS support before continuing.

### 3. Choose allowed players

```bash
resonance-linux sources
```

The command displays the MPRIS players currently detected and marks previously selected players with `[x]`. Enter the numbers of every player you want to allow, separated by commas, for example:

```text
1,3
```

Enter `none` or submit a blank answer to clear the selection and disable scrobbling. Your selection is saved and remains in effect when an app closes, reopens, or the computer restarts. Run `resonance-linux sources` again to change it.

**Browser note:** select the browser itself in this list, just as you would select a native player. Domain rules are an additional filter; they do not replace selecting the browser.

### 4. Configure browser music domains

The default allowlist is:

- `music.youtube.com`
- `open.spotify.com`
- `play.spotify.com`
- `listen.tidal.com`
- `music.apple.com`

List the current domains:

```bash
resonance-linux domain list
```

Add or remove a hostname (do not include `https://` or a path):

```bash
resonance-linux domain add music.youtube.com
resonance-linux domain remove music.youtube.com
```

A browser player must be selected **and** expose its current media URL as MPRIS metadata field `xesam:url`. If it does not expose that URL, the companion rejects that browser playback because it cannot verify the domain. Domain matching accepts the exact hostname and its subdomains. For example, allowing `open.spotify.com` also allows a subdomain of `open.spotify.com`, but does not allow unrelated `youtube.com` pages.

The companion does not inspect browser tabs or read browser history. It relies only on the MPRIS metadata supplied by the browser integration.

### 5. Configure Resonance website Now Playing

Check the current setting:

```bash
resonance-linux presence status
```

Enable or disable live website sharing:

```bash
resonance-linux presence on
resonance-linux presence off
```

For new configurations this setting defaults to **on**. An existing saved setting is preserved. After changing it, restart the service:

```bash
systemctl --user restart resonance-linux.service
```

While a selected player is playing, the companion refreshes Now Playing approximately every 60 seconds with a three-minute expiry. When playback stops, the selected player disappears, or the service exits normally, it attempts to expire the published presence. Your Resonance profile's server-side Now Playing privacy setting still determines who is allowed to see your activity.

### 6. Set up Discord Rich Presence

- Install and sign in to the Discord **desktop** application.
- Keep Discord running in the same graphical user session as the companion.
- Enable activity sharing in Discord's Activity Privacy settings.
- The companion uses Discord Application ID `1342720574794764409`.
- Discord IPC must be available. On many Linux sessions its socket appears under `/run/user/<uid>/discord-ipc-0`.

The companion publishes a Listening activity with the track title, artist and album (when available), playback timestamps, and artwork when a usable image is returned by the artwork lookup. The visible activity name is controlled by the Discord application's registered name/settings.

Discord Rich Presence is optional: if Discord is closed or its IPC socket is unavailable, scrobbling and website Now Playing can continue. The daemon retries the Discord connection.

### 7. Install and start the background service

```bash
resonance-linux install-service
```

This creates and enables `~/.config/systemd/user/resonance-linux.service` and starts it immediately. The service starts automatically in future user sessions.

Check service status:

```bash
systemctl --user status resonance-linux.service
```

Follow live logs:

```bash
journalctl --user -u resonance-linux.service -f
```

Show the most recent logs:

```bash
journalctl --user -u resonance-linux.service -n 100 --no-pager
```

Run in the foreground for troubleshooting (stop the systemd service first to avoid running two daemons):

```bash
systemctl --user stop resonance-linux.service
resonance-linux run
```

Press Ctrl+C to stop the foreground process. Start the service again with:

```bash
systemctl --user start resonance-linux.service
```

## Command reference

| Command | Purpose |
|---|---|
| `resonance-linux login` | Sign in and store the token in the desktop keyring. |
| `resonance-linux sources` | Select which detected MPRIS players are allowed. |
| `resonance-linux domain list` | List allowed browser hostnames. |
| `resonance-linux domain add HOSTNAME` | Add a browser hostname. |
| `resonance-linux domain remove HOSTNAME` | Remove a browser hostname. |
| `resonance-linux presence status` | Show website Now Playing sharing setting. |
| `resonance-linux presence on` | Enable website Now Playing sharing. |
| `resonance-linux presence off` | Disable website Now Playing sharing. |
| `resonance-linux install-service` | Install, enable, and start the user systemd service. |
| `resonance-linux run` | Run the daemon in the foreground. |
| `resonance-linux logout` | Remove the saved keyring token and local config. |

## Where data is stored

The paths respect the standard XDG environment variables when supported.

- Configuration: `~/.config/resonance-linux/config.json` (or `$XDG_CONFIG_HOME/resonance-linux/config.json`). Contains the username, selected player names, allowed domains, Discord application ID, and website Now Playing preference. It is written with owner-only permissions (`0600`).
- Session token: desktop keyring under service name `resonance-linux`. It is not stored in the config file.
- Scrobble retry queue: `~/.local/state/resonance-linux/queue.sqlite3` (or `$XDG_STATE_HOME/resonance-linux/queue.sqlite3`). Pending listens remain here until successfully delivered.
- User service: `~/.config/systemd/user/resonance-linux.service`.

Keep the state directory if you want to preserve queued listens during an update or reinstall.

## Updating

From the project directory:

```bash
git pull
source .venv/bin/activate
python -m pip install .
systemctl --user restart resonance-linux.service
```

For Fish, use `source .venv/bin/activate.fish` instead of the Bash activation command.

If you installed from a copied standalone repository, run `git pull` there. If you downloaded a source archive instead of cloning, replace the source files and rerun `python -m pip install .` from the project root.

## Troubleshooting

### No MPRIS players are listed

1. Start the music app and begin playback.
2. Run `playerctl -l`.
3. If it is still missing, the player may not provide MPRIS on Linux or may need its MPRIS integration enabled.

### A browser is selected but its music is ignored

Inspect its metadata:

```bash
playerctl -l
playerctl -p PLAYER_NAME metadata
playerctl -p PLAYER_NAME metadata xesam:url
```

Replace `PLAYER_NAME` with the exact player name from `playerctl -l`. Confirm the URL hostname is in `resonance-linux domain list`. If `xesam:url` is empty, the companion cannot reliably determine which site is playing and will reject that browser source.

### Scrobbles are not appearing

Check that the correct player is selected, that its title and artist metadata are present, and that it has played long enough to reach the scrobble threshold. Then inspect:

```bash
journalctl --user -u resonance-linux.service -n 100 --no-pager
```

Queued listens are retried automatically. Authentication or validation errors are logged and remain queued for later inspection/retry.

### Discord Rich Presence is not appearing

1. Use the Discord desktop application, not only the web client.
2. Enable activity sharing in Discord Activity Privacy settings.
3. Check whether the IPC socket exists:

```bash
ls -la /run/user/$(id -u)/discord-ipc-*
```

4. Inspect the companion logs:

```bash
journalctl --user -u resonance-linux.service -n 100 --no-pager
```

Look for `Connected to Discord Rich Presence`, `Discord Rich Presence updated`, or `Discord Rich Presence update failed`. Share the exact failure message when asking for help; it identifies whether connection or activity publication failed.

### Keyring or login errors

Make sure your desktop keyring is installed, unlocked, and accessible to applications in the current graphical session. Sign in again with:

```bash
resonance-linux login
```

Do not paste your access token into issue reports or logs.

### Service does not start after moving the project

The systemd unit points to the executable inside the virtual environment. If you move the project directory, recreate the virtual environment, reinstall the package, and reinstall the service:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install .
resonance-linux install-service
```

For Fish, use `source .venv/bin/activate.fish`.

## Uninstall

Stop and disable the service:

```bash
systemctl --user disable --now resonance-linux.service
rm -f ~/.config/systemd/user/resonance-linux.service
systemctl --user daemon-reload
```

Remove the saved Resonance login and config:

```bash
resonance-linux logout
```

Uninstall the Python package from its virtual environment:

```bash
python -m pip uninstall resonance-linux
```

The SQLite retry queue is kept separately under `~/.local/state/resonance-linux/`. Remove that directory **only if** you intentionally want to discard all pending queued listens:

```bash
rm -rf ~/.local/state/resonance-linux
```

You may also delete the project directory and its `.venv` after the service is disabled.

## Make this a separate GitHub project

The companion is self-contained under `linux-companion/`. To make a separate repository, copy the **contents** of that folder (not the parent Android repository) into a new directory:

```bash
mkdir resonance-linux
cp -a linux-companion/. resonance-linux/
cd resonance-linux
git init
git add .
git commit -m "Initial standalone Resonance Linux companion"
```

Create an empty GitHub repository for it, add that repository as the remote, and push the new project. After moving it, update the clone URL in this README to point to the new repository. No Android Gradle files or Android source code are required to build or run this companion.

## Known limitations

- MPRIS support and metadata quality vary by music player.
- Browser domain filtering only works when the browser's MPRIS integration exposes the current media URL as `xesam:url`; browser tabs are not inspected directly.
- The daemon polls MPRIS every two seconds and uses the first eligible Playing player (or a Paused player if none are Playing).
- Discord artwork depends on the artwork lookup returning an image URL that Discord accepts. Text presence can still work without artwork.
- Discord Rich Presence requires the desktop Discord client and an available local IPC connection.
- The companion has been developed against the Resonance API used by the Android client; test against your account and desktop environment when installing on another distribution.
