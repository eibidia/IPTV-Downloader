# Security

## Reporting a problem

Please don't open a public issue. Use [private vulnerability reporting](https://github.com/eibidia/IPTV-Downloader/security/advisories/new), which only the maintainer can read. Say which version you have (it's at the end of Settings), what happens and how to make it happen. Leave your credentials out.

Fixes go into the latest version. Older ones don't get them.

## What the app does with your password

- It keeps it in the Keychain on macOS, in Credential Manager on Windows and in the desktop keyring on Linux. It is never written to a file. When there's no keyring it stays in memory, and the app asks for it the next time.
- An M3U link usually has the username and the password inside, so it's treated as a password too.
- The log has no passwords, usernames, server addresses or titles. It's `log.txt`, in the folder with the settings, in case you're asked for it in an issue.
- Signing out deletes it.

## What it opens to the outside

Nothing. The app listens on `127.0.0.1`, which can't be reached from another computer, and it only answers a browser that came in through the link the app opened. That link works once. Other websites open in the same browser can't send it orders.

## What it can't protect

- With an `http://` provider, the username and the password travel unencrypted, inside the address of every request. That's how these services work, and anyone on the way can read them. If your provider has an `https://` address, use it.
- **Accept this server's certificate even if it isn't valid** turns off the check that tells you who you're talking to. It's off by default, and it's better left that way.
- Your browser loads the covers from the addresses in the provider's catalog. Whoever hosts them sees your IP address, as with any web page.
- Someone who can use your computer with your account can also use the app.
