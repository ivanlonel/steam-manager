# A profile signs in as a Steam client

Steam gives a sign-in to one kind of program: its own client, its mobile app or a web browser. Each
kind is renewed in its own way and reaches its own things. Up to v0.4.0 a profile signed in as the
mobile app, whose sign-in is the only kind Steam still renews over HTTPS (since 2025-04-30, says
node-steam-session), and HTTPS was all the application spoke. Licenses, PICS and library
collections, which come next, are told only to a client logged on over Steam's client protocol,
which ADR 0001 decided to implement here.

A profile therefore signs in as a Steam client, as ArchiSteamFarm does, before any of that data is
read. The sign-in, its renewal and its end are calls to one of Steam's client servers; the
account's data is still read over HTTPS, with the access token a renewal gives. One sign-in then
serves the HTTPS requests and the client protocol alike, and Steam lists it among the account's
authorized devices as what it is.

## Considered options

- **The mobile app's sign-in, with a client's beside it once a stage needs one.** The user would
  approve two sign-ins and see two devices for one program, and the change would only come later,
  when more people have a sign-in to replace.
- **A web browser's sign-in.** Steam refuses to renew it with the call the other kinds use
  (`AccessDenied`, says node-steam-session), and the client protocol doesn't take it.
- **The mobile app's calls kept to end the sign-ins made with them.** A second way of speaking to
  Steam, with its tests, to do once what the account's owner does with a click.

## Consequences

- A sign-in an earlier version made is never used again, and nothing is sent to Steam with it. Its
  owner signs in again and removes the old one from the account's authorized devices; the commands
  say so.
- A renewal is now a logon, and Steam limits how often an address logs on. The access token is
  therefore kept in the credential store for the day it lasts, and a random machine ID, kept there
  too, makes each logon the same computer's.
- Logged on, the application sends the calls above, the heartbeat Steam asks for and a log-off:
  never an online status, nor a game.
- `websockets`, `protobuf` and one generated module join the core, as ADR 0001 foresaw.
- CI can't sign in to Steam. The tests speak the protocol to a fake server, and each change to the
  sign-in needs a live check before its release.
