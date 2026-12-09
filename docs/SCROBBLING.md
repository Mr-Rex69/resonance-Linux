# Android scrobbling architecture

## Detection

`MediaSessionListener` is a `NotificationListenerService`. The user must explicitly grant Notification Access. The service asks `MediaSessionManager` for active sessions and observes playback state and metadata through `MediaController.Callback`.

Metadata currently read: track title, artist (with album-artist fallback), album, duration, and source app package.

Detection quality depends on the player publishing a valid Android media session. Notification Access does not guarantee every audio app exposes complete metadata.

## Eligibility threshold

The starter uses `min(4 minutes, half of known track duration)`. If duration is unknown, it uses four minutes. This first-pass rule must be checked against Resonance's preferred scrobble semantics before release.

A wall-clock timer is not sufficient for pause/resume, seeking, session switches, or process death. The implementation needs an accumulated-playing-time tracker.

## Queue and delivery

`SecureStore` stores pending listens locally. `ScrobbleWorker` submits queued listens using the native API client and removes an item only after a successful response. WorkManager provides persistent background execution and retry scheduling.

Before release, improve this flow with:

1. Transaction-safe queue storage (Room is preferable as the queue grows).
2. Stable deduplication keys and documented server idempotency support, if available.
3. Correct accumulated playback-time accounting across pause/resume and seeks.
4. Handling for multiple simultaneous sessions and rapid track transitions.
5. User-visible queued, submitted, retrying, and failed states.
6. Tests for metadata changes, pause/resume, service restarts, network loss, auth expiry, and duplicate worker execution.

## No playback controls

The app observes playback; it does not own playback. The compact now-playing component is informational and should not expose pause/skip controls.
