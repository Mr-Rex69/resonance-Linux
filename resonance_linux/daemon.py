from __future__ import annotations

import ast
import json
import logging
import os
import re
import signal
import sqlite3
import subprocess
import time
from urllib.parse import quote, urlencode, urlparse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import keyring
import requests
from pypresence import Presence
from pypresence.types import ActivityType, StatusDisplayType

BASE_URL = "https://resonance.env.pm"
SERVICE = "resonance-linux"
POLL_SECONDS = 2
LOG = logging.getLogger("resonance-linux")


def state_dir() -> Path:
    path = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "resonance-linux"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class Track:
    player: str
    artist: str
    title: str
    album: str
    duration_ms: int
    listened_at: str
    elapsed: float = 0.0
    last_tick: float = 0.0
    submitted: bool = False

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.player, self.artist, self.title)


class ScrobbleQueue:
    def __init__(self) -> None:
        self.db = sqlite3.connect(state_dir() / "queue.sqlite3")
        self.db.execute("""CREATE TABLE IF NOT EXISTS listens (
            id INTEGER PRIMARY KEY, artist TEXT NOT NULL, title TEXT NOT NULL,
            album TEXT, listened_at TEXT NOT NULL, duration_ms INTEGER,
            attempts INTEGER NOT NULL DEFAULT 0, retry_after REAL NOT NULL DEFAULT 0
        )""")
        self.db.commit()

    def add(self, track: Track) -> None:
        self.db.execute(
            "INSERT INTO listens(artist,title,album,listened_at,duration_ms) VALUES(?,?,?,?,?)",
            (track.artist, track.title, track.album or None, track.listened_at, track.duration_ms or None),
        )
        self.db.commit()

    def deliver(self, username: str, token: str) -> None:
        now = time.time()
        rows = self.db.execute(
            "SELECT id,artist,title,album,listened_at,duration_ms,attempts FROM listens WHERE retry_after <= ? ORDER BY id LIMIT 10",
            (now,),
        ).fetchall()
        for row in rows:
            item_id, artist, title, album, listened_at, duration_ms, attempts = row
            try:
                payload = {"artist": artist, "track": title, "listened_at": listened_at}
                if album:
                    payload["album"] = album
                if duration_ms:
                    payload["duration_ms"] = duration_ms
                response = requests.post(
                    f"{BASE_URL}/api/v1/users/{quote(username, safe='')}/listens",
                    headers={"Authorization": f"Bearer {token}"},
                    json=payload,
                    timeout=15,
                )
                if response.ok:
                    self.db.execute("DELETE FROM listens WHERE id=?", (item_id,))
                    self.db.commit()
                    LOG.info("Scrobbled %s — %s", title, artist)
                    continue
                if response.status_code in (400, 401, 403, 422):
                    LOG.error("Scrobble rejected (%s); keeping it queued: %s", response.status_code, response.text[:180])
                    delay = 3600
                else:
                    raise RuntimeError(f"HTTP {response.status_code}")
            except Exception as exc:
                delay = min(3600, 15 * (2 ** min(attempts, 8)))
                LOG.warning("Scrobble delivery failed; retrying later: %s", exc)
            self.db.execute(
                "UPDATE listens SET attempts=attempts+1,retry_after=? WHERE id=?",
                (time.time() + delay, item_id),
            )
            self.db.commit()


BROWSER_MARKERS = ("firefox", "chrom", "brave", "vivaldi", "opera", "edge", "browser")
_IDENTITY_CACHE: dict[str, str] = {}


def _parse_gdbus_string(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("(<") and raw.endswith(">,)"):
        try:
            value = ast.literal_eval(raw[2:-3].strip())
            if isinstance(value, str):
                return value.strip()
        except (SyntaxError, ValueError):
            pass
    return ""


def mpris_identity(player: str, use_cache: bool = True) -> str:
    """Return the D-Bus MPRIS Identity string for a player, or '' if unavailable."""
    if use_cache and player in _IDENTITY_CACHE:
        return _IDENTITY_CACHE[player]
    try:
        result = subprocess.run(
            [
                "gdbus", "call", "--session",
                "--dest", f"org.mpris.MediaPlayer2.{player}",
                "--object-path", "/org/mpris/MediaPlayer2",
                "--method", "org.freedesktop.DBus.Properties.Get",
                "org.mpris.MediaPlayer2", "Identity",
            ],
            capture_output=True, text=True, timeout=1.0,
        )
    except (subprocess.TimeoutExpired, OSError):
        return ""
    if result.returncode != 0:
        return ""
    identity = _parse_gdbus_string(result.stdout)
    if use_cache and identity:
        if len(_IDENTITY_CACHE) > 64:
            _IDENTITY_CACHE.clear()
        _IDENTITY_CACHE[player] = identity
    return identity


def player_source_id(player: str, identity: str = "") -> str:
    """Return a restart-stable source identifier for PID-scoped Chromium/Electron players."""
    if ".instance" in player and identity:
        return identity
    return player


def is_player_allowed(player: str, identity: str, allowed_players: list[str]) -> bool:
    """Check whether an MPRIS player matches an entry in allowed_players by name or identity."""
    if player in allowed_players:
        return True
    if not identity:
        return False
    if identity in allowed_players:
        return True
    lowered_identity = identity.lower()
    return any(
        bool(allowed) and bool(re.search(rf"(?<![a-z0-9]){re.escape(allowed.lower())}(?![a-z0-9])", lowered_identity))
        for allowed in allowed_players
    )


def is_browser_player(player: str, identity: str = "") -> bool:
    name = (identity or player).lower()
    return any(marker in name for marker in BROWSER_MARKERS)


def domain_allowed(url: str, allowed_domains: list[str]) -> bool:
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    return bool(host) and any(host == domain or host.endswith("." + domain) for domain in allowed_domains)


def player_snapshot(player: str) -> dict | None:
    def read(field: str) -> str:
        result = subprocess.run(
            ["playerctl", "-p", player, "metadata", field],
            capture_output=True, text=True, timeout=1.5,
        )
        return result.stdout.strip() if result.returncode == 0 else ""

    status = subprocess.run(
        ["playerctl", "-p", player, "status"],
        capture_output=True, text=True, timeout=1.5,
    )
    if status.returncode:
        return None
    title, artist = read("xesam:title"), read("xesam:artist")
    if not title or not artist:
        return None
    raw_duration = read("mpris:length")
    try:
        duration_ms = int(raw_duration) // 1000
    except ValueError:
        duration_ms = 0
    return {"player": player, "status": status.stdout.strip(), "title": title,
            "artist": artist, "album": read("xesam:album"), "duration_ms": duration_ms,
            "url": read("xesam:url")}


def current_snapshot(allowed_players: list[str], allowed_domains: list[str]) -> dict | None:
    result = subprocess.run(["playerctl", "-l"], capture_output=True, text=True, timeout=2)
    if result.returncode != 0:
        return None
    snapshots = []
    for player in result.stdout.splitlines():
        identity = mpris_identity(player)
        if not is_player_allowed(player, identity, allowed_players):
            continue
        try:
            snap = player_snapshot(player)
            if snap and is_browser_player(player, identity):
                # Browser players must expose a URL and match an explicit music-domain allowlist.
                if not domain_allowed(snap.get("url", ""), allowed_domains):
                    continue
            if snap:
                snapshots.append(snap)
        except (subprocess.TimeoutExpired, OSError):
            continue
    return next((s for s in snapshots if s["status"] == "Playing"), None) or next(
        (s for s in snapshots if s["status"] == "Paused"), None
    )


class DiscordPresence:
    def __init__(self, app_id: str, token: str) -> None:
        self.app_id = app_id
        self.token = token
        self.rpc = None
        self.last_key = None
        self.retry_at = 0.0
        self.artwork_cache: dict[tuple[str, str, str], str | None] = {}

    def artwork(self, track: Track) -> str | None:
        key = (track.artist, track.title, track.album)
        if key in self.artwork_cache:
            return self.artwork_cache[key]
        try:
            query = urlencode({"artist": track.artist, "track": track.title, "album": track.album})
            response = requests.get(
                f"{BASE_URL}/api/v1/metadata/artwork?{query}",
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=8,
            )
            response.raise_for_status()
            payload = response.json()

            def image_url(value: object) -> str | None:
                if isinstance(value, dict):
                    value = value.get("url")
                if isinstance(value, str) and value.startswith(("https://", "http://")):
                    return value
                return None

            result = image_url(payload.get("cover")) or image_url(payload.get("cover_url")) or image_url(payload.get("coverUrl"))
        except Exception as exc:
            LOG.debug("Could not resolve Discord artwork: %s", exc)
            result = None
        self.artwork_cache[key] = result
        if len(self.artwork_cache) > 100:
            self.artwork_cache.pop(next(iter(self.artwork_cache)))
        return result

    def publish(self, track: Track, playing: bool) -> None:
        key = (track.title, track.artist, track.album, playing)
        if key == self.last_key:
            return
        try:
            if self.rpc is None:
                if time.time() < self.retry_at:
                    return
                self.rpc = Presence(self.app_id)
                self.rpc.connect()
                LOG.info("Connected to Discord Rich Presence (application %s)", self.app_id)
            start = int((time.time() - track.elapsed) * 1000) if playing else None
            end = start + max(1, track.duration_ms) if start is not None and track.duration_ms else None
            artwork = self.artwork(track)
            activity = {
                "name": "Resonance",
                "details": track.title[:128],
                "state": (f"{track.artist} · {track.album}" if track.album else track.artist)[:128],
                "start": start,
                "end": end,
                "large_text": (track.album or track.title)[:128],
                "activity_type": ActivityType.LISTENING,
                "status_display_type": StatusDisplayType.DETAILS,
            }
            if artwork:
                activity["large_image"] = artwork
            self.rpc.update(**activity)
            self.last_key = key
            LOG.info("Discord Rich Presence updated: %s — %s", track.title, track.artist)
        except Exception as exc:
            LOG.warning("Discord Rich Presence update failed: %s", exc)
            self.rpc = None
            self.retry_at = time.time() + 15

    def clear(self) -> None:
        if self.rpc is not None:
            try:
                self.rpc.clear()
                self.rpc.close()
            except Exception as exc:
                LOG.warning("Could not clear Discord Rich Presence: %s", exc)
        self.rpc = None
        self.last_key = None


def publish_now_playing(token: str, username: str, track: Track, expires_in: int) -> None:
    payload = {
        "artist": track.artist,
        "track": track.title,
        "expires_in": max(1, min(expires_in, 86400)),
    }
    if track.album:
        payload["album"] = track.album
    response = requests.post(
        f"{BASE_URL}/api/v1/users/{quote(username, safe='')}/nowplaying",
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
        timeout=12,
    )
    if not response.ok:
        raise RuntimeError(f"Now Playing rejected ({response.status_code}): {response.text[:180]}")


def run_daemon(username: str, discord_app_id: str) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    token = keyring.get_password(SERVICE, username)
    if not token:
        raise SystemExit("Resonance session missing from keyring; run resonance-linux login")
    try:
        import shutil
        if not shutil.which("playerctl"):
            raise SystemExit("playerctl is required. Install it with your distribution's package manager.")
        queue = ScrobbleQueue()
        discord = DiscordPresence(discord_app_id, token)
        active: Track | None = None
        remote_presence_active = False
        last_presence_key: tuple[str, str, str] | None = None
        last_presence_at = 0.0
        running = True

        def stop(*_: object) -> None:
            nonlocal running
            running = False

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        cfg_path = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "resonance-linux" / "config.json"
        cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
        share_now_playing = cfg.get("share_now_playing", True)
        allowed_players = cfg.get("allowed_players", [])
        allowed_domains = cfg.get("allowed_domains", ["music.youtube.com", "open.spotify.com", "play.spotify.com", "listen.tidal.com", "music.apple.com"])
        if not allowed_players:
            LOG.warning("No players are enabled. Run 'resonance-linux sources' to choose music apps.")
        LOG.info("Listening for selected MPRIS players as %s", username)
        while running:
            now = time.monotonic()
            snap = current_snapshot(allowed_players, allowed_domains)
            if snap:
                key = (snap["player"], snap["artist"], snap["title"])
                if active is None or active.key != key:
                    active = Track(
                        player=snap["player"], artist=snap["artist"], title=snap["title"],
                        album=snap["album"], duration_ms=snap["duration_ms"],
                        listened_at=datetime.now(timezone.utc).isoformat(),
                        last_tick=now,
                    )
                    LOG.info("Now playing: %s — %s", active.title, active.artist)
                playing = snap["status"] == "Playing"
                if playing:
                    if active.last_tick:
                        active.elapsed += max(0.0, now - active.last_tick)
                    active.last_tick = now
                else:
                    active.last_tick = 0.0
                threshold = min(240.0, active.duration_ms / 2000.0) if active.duration_ms else 240.0
                if playing and not active.submitted and active.elapsed >= threshold:
                    queue.add(active)
                    active.submitted = True
                    LOG.info("Queued scrobble: %s — %s", active.title, active.artist)
                discord.publish(active, playing)
                if share_now_playing and playing:
                    presence_key = (active.artist, active.title, active.album)
                    if presence_key != last_presence_key or time.time() - last_presence_at >= 60:
                        try:
                            publish_now_playing(token, username, active, 180)
                            remote_presence_active = True
                            last_presence_key = presence_key
                            last_presence_at = time.time()
                            LOG.info("Published Resonance Now Playing: %s — %s", active.title, active.artist)
                        except Exception as exc:
                            LOG.warning("Could not publish Resonance Now Playing: %s", exc)
                elif remote_presence_active:
                    try:
                        publish_now_playing(token, username, active, 1)
                    except Exception as exc:
                        LOG.debug("Could not expire Resonance Now Playing: %s", exc)
                    remote_presence_active = False
                    last_presence_key = None
            else:
                if active is not None:
                    discord.clear()
                if remote_presence_active and active is not None:
                    try:
                        publish_now_playing(token, username, active, 1)
                    except Exception as exc:
                        LOG.debug("Could not expire Resonance Now Playing: %s", exc)
                remote_presence_active = False
                last_presence_key = None
                active = None
            queue.deliver(username, token)
            time.sleep(POLL_SECONDS)
        if remote_presence_active and active is not None:
            try:
                publish_now_playing(token, username, active, 1)
            except Exception as exc:
                LOG.debug("Could not expire Resonance Now Playing during shutdown: %s", exc)
        discord.clear()
    except KeyboardInterrupt:
        pass
