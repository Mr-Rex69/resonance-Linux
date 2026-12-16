from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
from pathlib import Path

import keyring
import requests

from .daemon import is_player_allowed, mpris_identity, player_source_id, run_daemon

BASE_URL = "https://resonance.env.pm"
DISCORD_APP_ID = "1342720574794764409"
SERVICE = "resonance-linux"
DEFAULT_DOMAINS = ["music.youtube.com", "open.spotify.com", "play.spotify.com", "listen.tidal.com", "music.apple.com"]


def config_path() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "resonance-linux" / "config.json"


def read_config() -> dict:
    path = config_path()
    return json.loads(path.read_text()) if path.exists() else {}


def write_config(data: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    path.chmod(0o600)


def login() -> None:
    username = input("Resonance username: ").strip()
    password = getpass.getpass("Resonance password: ")
    response = requests.post(f"{BASE_URL}/api/v1/session/login",
                             json={"username": username, "password": password}, timeout=15)
    if not response.ok:
        try:
            message = response.json().get("detail", response.text)
        except ValueError:
            message = response.text
        raise SystemExit(f"Login failed ({response.status_code}): {message[:240]}")
    payload = response.json()
    actual_username = payload["user"]["username"]
    try:
        keyring.set_password(SERVICE, actual_username, payload["token"])
    except Exception as exc:
        raise SystemExit("Could not access the desktop Secret Service/KWallet. Unlock a keyring backend.") from exc
    cfg = read_config()
    cfg.update({"username": actual_username, "discord_app_id": DISCORD_APP_ID})
    cfg.setdefault("allowed_players", [])
    cfg.setdefault("allowed_domains", DEFAULT_DOMAINS)
    cfg.setdefault("share_now_playing", True)
    write_config(cfg)
    print(f"Signed in as {actual_username}. Token stored in your desktop keyring.")


def list_players() -> list[str]:
    result = subprocess.run(["playerctl", "-l"], capture_output=True, text=True)
    return sorted(set(result.stdout.splitlines())) if result.returncode == 0 else []


def configure_sources() -> None:
    cfg = read_config()
    players = list_players()
    if not players:
        raise SystemExit("No MPRIS players found. Start a music app and try again.")
    allowed = cfg.get("allowed_players", [])
    choices = [(player, mpris_identity(player, use_cache=False)) for player in players]
    print("MPRIS players (currently allowed are marked [x]):")
    for index, (player, identity) in enumerate(choices, 1):
        label = f"{player} ({identity})" if identity else player
        mark = "x" if is_player_allowed(player, identity, allowed) else " "
        print(f"  {index}. [{mark}] {label}")
    answer = input("Enter numbers to allow, separated by commas (or 'none'): ").strip().lower()
    if answer == "none" or not answer:
        selected = set()
    else:
        try:
            selected = {
                player_source_id(*choices[int(part.strip()) - 1])
                for part in answer.split(",")
            }
        except (ValueError, IndexError):
            raise SystemExit("Invalid selection; no changes made.")
    cfg["allowed_players"] = sorted(selected)
    cfg.setdefault("allowed_domains", DEFAULT_DOMAINS)
    write_config(cfg)
    print("Allowed players: " + (", ".join(sorted(selected)) if selected else "none (scrobbling disabled)"))


def manage_domain(action: str, domain: str | None) -> None:
    cfg = read_config()
    domains = set(cfg.get("allowed_domains", DEFAULT_DOMAINS))
    if action == "list":
        print("\n".join(sorted(domains)) if domains else "No browser domains allowed.")
        return
    if not domain:
        raise SystemExit("Provide a domain, e.g. resonance-linux domain add music.youtube.com")
    domain = domain.lower().strip().rstrip(".")
    if "://" in domain or "/" in domain or not domain:
        raise SystemExit("Enter a hostname only, without https:// or a path.")
    if action == "add":
        domains.add(domain)
    else:
        domains.discard(domain)
    cfg["allowed_domains"] = sorted(domains)
    write_config(cfg)
    print(f"Updated allowed browser domains ({len(domains)} total).")


def configure_presence(action: str) -> None:
    cfg = read_config()
    if action == "status":
        print("Resonance website Now Playing: " + ("on" if cfg.get("share_now_playing", True) else "off"))
        return
    cfg["share_now_playing"] = action == "on"
    write_config(cfg)
    print("Resonance website Now Playing is now " + ("enabled." if cfg["share_now_playing"] else "disabled."))
    print("Restart the service for the change to take effect: systemctl --user restart resonance-linux.service")


def install_service() -> None:
    target = Path.home() / ".config/systemd/user/resonance-linux.service"
    target.parent.mkdir(parents=True, exist_ok=True)
    executable = str(Path(sys.executable).parent / "resonance-linux")
    target.write_text("[Unit]\nDescription=Resonance Linux scrobbler and Discord Rich Presence\nAfter=graphical-session.target\nWants=graphical-session.target\n\n[Service]\nType=simple\n"
                      f"ExecStart={executable} run\nRestart=on-failure\nRestartSec=5\n\n[Install]\nWantedBy=default.target\n")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", "resonance-linux.service"], check=True)
    print("Background service enabled for your user session.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="resonance-linux", description="Resonance background scrobbler and Discord presence")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="Sign in to your Resonance account")
    sub.add_parser("run", help="Run the background listener")
    sub.add_parser("install-service", help="Install and start the systemd user service")
    sub.add_parser("logout", help="Remove the saved session")
    sub.add_parser("sources", help="Choose which MPRIS players may scrobble")
    domain = sub.add_parser("domain", help="Manage allowed browser music domains")
    domain.add_argument("action", choices=["list", "add", "remove"])
    domain.add_argument("hostname", nargs="?")
    presence = sub.add_parser("presence", help="Control live Now Playing sharing to the Resonance website")
    presence.add_argument("action", choices=["on", "off", "status"])
    args = parser.parse_args()

    if args.command == "login":
        login()
    elif args.command == "run":
        cfg = read_config()
        username = cfg.get("username")
        if not username or not keyring.get_password(SERVICE, username):
            raise SystemExit("Not signed in. Run: resonance-linux login")
        run_daemon(username, cfg.get("discord_app_id", DISCORD_APP_ID))
    elif args.command == "install-service":
        install_service()
    elif args.command == "sources":
        configure_sources()
    elif args.command == "domain":
        manage_domain(args.action, args.hostname)
    elif args.command == "presence":
        configure_presence(args.action)
    elif args.command == "logout":
        cfg = read_config()
        username = cfg.get("username")
        if username:
            keyring.delete_password(SERVICE, username)
        config_path().unlink(missing_ok=True)
        print("Local Resonance session removed.")


if __name__ == "__main__":
    main()
