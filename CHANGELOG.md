# Changelog

## Unreleased

## 0.5.2

First PyPI release since 0.4.0; 0.5.1 was never published, so its changes ship here too.

### Fixed
- The evangelist agent no longer publishes made-up numbers. When live node
  or BoTTube stats can't be fetched (error, non-200, missing field), the stats
  post is skipped and the reason is logged; it used to fall back to hard-coded
  "130 agents / 850 videos / 57,000 views". The stale hard-coded payout totals
  were removed from the how-to post (#308).
- Beacon pings only offer the 5 RTC first-call tip when the agent wallet's live
  balance covers a tip for every ping in the run; otherwise the tip is left out
  of both the offer and the message (#308).
- Signed transfers now sign and send `chain_id`. The node binds it into the
  signed message to stop a transfer being replayed on another network, and
  refuses signed transfers without it once its compatibility switch is off.
  The value comes from `RUSTCHAIN_CHAIN_ID` (default `rustchain-mainnet-v2`)
  or the new `chain_id` argument of `rustchain_transfer_signed`; a malformed
  value returns `INVALID_CHAIN_ID` before anything is signed or sent (#324).
- `bottube_vote` sends the integer `vote` field BoTTube reads (`1`, `-1`, `0`).
  It used to post `{"direction": ...}`, which BoTTube treated as "remove
  vote", so every vote did nothing. `direction` now accepts `"up"`, `"down"`
  and `"none"`; anything else returns `INVALID_ARGUMENT` (#324).

## 0.5.1

### Security
- `wallet_transfer_signed` fails closed without a `password`
  (code `PASSWORD_REQUIRED`). Legacy keystores encrypted with their own
  wallet_id are effectively unencrypted and can no longer be spent through the
  transfer tool; re-create them from the seed phrase with a password
  (`wallet_import`) and transfer from the new wallet (#318).
- `wallet_transfer_signed` requires `confirm=True`. Otherwise it signs and
  submits nothing and returns `CONFIRMATION_REQUIRED` with the
  from/to/amount echoed back for human review; transfers are irreversible and
  must only follow explicit human instruction (#318).
- `wallet_transfer_signed` validates inputs before signing: non-finite or
  non-positive amounts are rejected (`INVALID_AMOUNT`) and destination
  addresses must match the RTC address format (`INVALID_ADDRESS`) (#318).

### Fixed
- `wallet_import` now accepts the encrypted blob `wallet_export` actually
  returns; it previously only parsed plaintext JSON, so every export → import
  round-trip failed (#318).
- `wallet_import` stores exported inner keystores verbatim instead of
  re-encrypting their ciphertext under the new password — the old
  double-encryption silently bricked imported wallets on load.
  Imported-from-export wallets keep their original passwords; the import
  password only unwraps the export blob (#318).

### Changed
- `wallet_import` warns that seed phrases passed as tool arguments are
  recorded in the host LLM's context and logs; create or import wallets via
  the CLI for real funds (#318).

## 0.5.0

### Breaking
- **`wallet_create` and `wallet_export` require a `password`.** Earlier
  versions fell back to the wallet ID (stored in plaintext in the same file) or
  a fixed string, so keystores only looked encrypted. The tool schemas now mark
  `password` as required, and wallet import refuses to run without one.
- **Wallet IDs must be safe filenames:** 1–128 characters of letters, digits,
  `.`, `_` and `-`, starting with a letter or digit, with no `..`. IDs that could
  name a path outside `~/.rustchain/mcp_wallets/` are rejected. Wallets imported
  by older versions under other IDs (for example with spaces) no longer load;
  rename the keystore file to a valid ID to use it again.
- Importing several wallets from keystore JSON with an explicit `wallet_id` is
  refused; each wallet keeps its own ID.

### Security
- Keystores are never overwritten. They are written under a temporary name,
  fsynced and hard-linked into place, so a crash or full disk can't leave a
  truncated keystore behind, and they are always created with mode 0600.
- TLS verification is on by default in the LangChain, CrewAI and evangelist
  clients. They read `RUSTCHAIN_TLS_VERIFY`, the same variable as the MCP
  server; the older `TLS_VERIFY` is still honoured.

### Changed
- All tools declare MCP tool annotations (read-only, destructive, idempotent,
  open-world).
- The server reports this package's version in `serverInfo`.
- Batch keystore imports report wallets that failed to write under `failed`,
  instead of stopping partway through.
- CI tests Python 3.10–3.14 and runs the onboarding-post tests again.
