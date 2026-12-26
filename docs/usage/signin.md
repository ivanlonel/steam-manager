# Signing in

Without a sign-in, steam-manager reads what anyone can see of an account: its public wishlist and
the apps it follows. A **sign-in** lets it also read what only the account's owner sees: the
library with its play times, achievement progress, the apps marked private, game notes, the
ignored apps, the wishlist's categories, the tags they applied to apps, the **licenses** that say when
and how they got each app, and a private profile's wishlist. It also lets you change the wishlist, the
followed and the ignored apps, and the tags you apply to apps, from here
([Changing your lists on Steam](steam-writes.md)). Syncs renew it on their own
([Syncing](sync.md#signed-in)).

steam-manager signs in as a Steam client, over the protocol Steam's own client speaks. It logs on
for a few seconds, to get a token that reads the account for a day or to sign out, and does nothing
else there: it shows no online status and plays no game. At each logon Steam sends the account's
licenses unasked, and a sync or a Steam write keeps them.

A sign-in belongs to a profile, and is kept in the system's credential store (Windows Credential
Manager, the macOS Keychain, or the Secret Service on Linux), never in the profile's folder.

The web interface signs a profile in and out the same ways, from its page
([Signing in](web.md#signing-in)).

## After an upgrade

steam-manager 0.4.0 and earlier signed in as the Steam Mobile App. Such a sign-in is no longer
used, and nothing is sent to Steam with it. A sync that needs it says so and exits 1:

```text
Sign-in: the sign-in kept is an earlier version's, which steam-manager no longer uses; run steam-manager signin.
```

Run `steam-manager signin` again. It forgets the earlier sign-in, but can't end it at Steam, and
says so:

```text
Forgot an earlier version's sign-in, which Steam may still accept: remove that steam-manager from the account's authorized devices on Steam.
```

Removing it before you approve the new one saves telling them apart: Steam lists both as
**steam-manager**, the new one as a Steam client. `signout` and `profile remove` forget an
earlier sign-in the same way. A pasted token still serves until it expires.

## By QR code

```text
steam-manager signin
```

prints a QR code. In the Steam Mobile App, open **Steam Guard**, tap the QR icon, scan the code
and approve. Steam renews the code every 20 seconds or so; the new one replaces the old on the
screen. Once approved, the command prints `Signed in`, and Steam lists **steam-manager** among
the account's authorized devices.

This sign-in lasts about seven months, and longer when Steam extends it during a sync. When it
does is up to Steam; `steam-manager profile show` says until when the sign-in lasts.

The account that approves must be the profile's: another one is refused, and its sign-in ended at
Steam. Signing in again ends the profile's earlier sign-in first.

## By account name and password

```text
steam-manager signin --password
```

asks for the account's sign-in name: the one the Steam client's sign-in box takes, shown at the
top of **Account details** on the store, which is often not the name in the profile's URL. Then it
asks for the password, which isn't shown as you type. When the account has Steam Guard, it asks for
a code: the one the Steam Mobile App shows under **Steam Guard**, or the one Steam emails. A wrong
or stale code is asked for again. The Steam Mobile App may also ask you to approve the sign-in:
approve it there and press Enter at the code's prompt, or type the code. The prompt says where
Steam takes the approval: in the app, or by the link in an email. An account Steam Guard
confirms only by an approval is told where to approve, and the command waits for it.

This sign-in renews itself as a QR code's does, and Steam lists **steam-manager** among the
account's authorized devices. The password is never kept, and neither it nor the name is ever an
argument of the command. The name must be the profile's account: another one is refused before any
code is asked. The profile's earlier sign-in ends once Steam accepts the password, so a mistyped
password leaves it as it was, and so does a Steam Guard confirmation steam-manager can't give.

## By pasting a token

Where the mobile app isn't at hand, a browser signed in to the Steam store holds a token that
lasts at most a day, isn't renewed and brings no licenses, in its `steamLoginSecure` cookie:

1. On <https://store.steampowered.com>, open the browser's developer tools (F12).
1. Open **Application** (Chrome, Edge) or **Storage** (Firefox), then **Cookies**, then
   `https://store.steampowered.com`.
1. Copy the whole value of `steamLoginSecure`. It begins with the account's SteamID, which
   steam-manager drops.
1. Run `steam-manager signin --token` and paste it when asked. It isn't shown as you type.

To pass it from a file instead, pipe it in. In PowerShell:

```text
Get-Content token.txt | steam-manager signin --token
```

In a POSIX shell:

```text
steam-manager signin --token < token.txt
```

The token is never an argument of the command, which shell history and process lists would keep.
A token of another account, or one that expired, is refused.

## Signing out

```text
steam-manager signout
```

ends a QR or password sign-in at Steam and forgets it. A pasted token is only forgotten: it expires
within the day. If Steam can't be reached, refuses for now or doesn't end the sign-in, it stays
kept and the command says so; try again later, or remove **steam-manager** from the account's
authorized devices on Steam. `profile remove` signs a profile out before deleting it.

`steam-manager profile show` ends with `Signed in: until …` and the time the sign-in expires, in
UTC, or `Signed in: no`, or `Signed in: no, the pasted token expired at …`, or
`Signed in: no, an earlier version's sign-in is no longer used: sign in again`, or
`Signed in: unknown, …` with the reason when it can't tell.

An entry in the credential store that steam-manager can't read as a sign-in, such as one edited by
hand, is reported as `the sign-in kept for <steamid> is damaged: run steam-manager signout`.
`signout` forgets it, and `signin` replaces it.

## When Steam locks the account

Steam can lock an account. Its client says why, and steam-manager can't lift the lock. A run that
has to renew the sign-in logs on, hears of the lock and asks nothing more with it. A sync then runs
only the steps that need no sign-in, exits 1 and ends:

```text
Sign-in: Steam has locked this account, as the Steam client explains.
```

A command that changes a list on Steam changes nothing, and says so too:

```text
error: wishlist add needs a sign-in: Steam has locked this account, as the Steam client explains
```

The sign-in is renewed about once a day. Until then the token it gave can go on serving, and nothing
here shows the lock. The sign-in stays kept, and each later sync tries it again. `signout` can still
end it meanwhile, unless Steam refuses even the logon.

## What is kept

The credential store holds up to four entries for a profile's sign-in, each under its SteamID64:

- `steam-manager`: the sign-in, until it is replaced or signed out, and with it the name the account
  signs in with. Steam gives that name once a sign-in is approved, and each logon sends it back;
  steam-manager never shows it.
- `steam-manager-access`: the token that reads the account, kept for the day it lasts so that a
  day's syncs log on to Steam once. It goes with the sign-in.
- `steam-manager-machine`: the **machine ID**, random characters by which Steam tells this computer
  from the account's others. It stays after a sign-out, so that signing in again is the same
  computer's, and `profile remove` forgets it.
- `steam-manager-cell`: the **cell ID**, Steam's number for the area this computer connects from.
  Steam gives it when a sync or a Steam write logs on, and the next logon sends it back. It stays and
  goes as the machine ID does.

## Without a credential store

A system with no credential store, such as a Linux server without a Secret Service, can't keep a
sign-in. `signin` says so and asks Steam nothing; every other command works as before.

[Commands](../reference/generated/commands.rst) lists every command and its options.
