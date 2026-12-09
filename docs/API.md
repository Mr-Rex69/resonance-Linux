# Resonance API integration notes

The canonical reference is the [live API documentation](https://resonance.env.pm/docs). The [upstream source](https://github.com/itsmeadarsh2008/resonance) can help verify implementation details.

## Base URL

The starter client defaults to `https://resonance.env.pm`. Self-hosting is not part of the current product scope.

## Routes used by the starter client

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/session/login` | Authenticate and obtain a bearer token. |
| `POST` | `/api/v1/users/{username}/listens` | Submit a listen/scrobble. Requires scrobble permission. |
| `GET` | `/api/v1/users/{username}/listens?limit=30` | Retrieve recent listens. |

## Authentication

The initial client uses `Authorization: Bearer <token>`. Resonance also supports API keys with permissions/scopes. API-key setup should follow the live docs; never commit credentials, API keys, or user tokens.

## Payload and errors

The initial client sends artist, track, optional album, and an RFC 3339 listen timestamp. Confirm accepted fields and timestamp semantics against the live API docs before changing the payload.

- Treat authentication and validation errors as actionable user errors.
- Retry transient network failures, rate limits, and server errors with bounded backoff.
- Remove an item from the local queue only after a successful server response.
- Avoid duplicate submissions on worker retries. Use server idempotency only if its contract is documented.
- Never log bearer tokens, API keys, passwords, or private listening metadata.
