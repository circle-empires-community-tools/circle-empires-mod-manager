# Accounts and profile sync

This guide applies to manager 1.3.1. Sign-in and sync require a compatible store service.

## Choose an account

Browsing, subscribing, downloading, updating and launching work while signed out. Open an ordinary account by entering its name. **The same name shares the same configuration space**, so reuse a name when you intend to share that space. Developers sign in with passwords. A registered administrator device can use “Sign in as administrator on this device” in Account. Use that entry again after the session expires. Upgrading an ordinary account preserves its configuration and revokes its passwordless sessions.

## What sync covers

Sync includes profile names, Mod membership and selected versions, enabled states, order, dependency exclusions, subscriptions and auto-update settings. Game paths, ZIP files, credentials, logs, window layout and the currently selected profile stay on the device. When a selected version is missing from a device, the profile keeps the reference and marks it pending. Availability depends on the subscription and store state.

The first sign-in merges device and cloud profiles. Different profiles with the same name are both retained. Offline edits are kept on the device and synced after reconnection. Profile edit conflicts preserve a copy by default so you can review the differences.

## Claim an existing author identity

If the legacy-author prompt appears after updating, answer based on your upload history. Authors can claim an existing identity with its original local publisher credential. Contact an administrator for recovery if that credential is missing. If interrupted, continue from the account controls. After claiming, use the developer account to manage the author's works and incoming feedback.
