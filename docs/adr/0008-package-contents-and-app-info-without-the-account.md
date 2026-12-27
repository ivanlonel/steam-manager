# Package contents and app info are asked without the account

Steam's client protocol tells what a package holds, which turns an account's licenses into apps, and
app info: how large an app is, how it starts and where its saves are. None of it is about the
account: whoever asks gets the same answer, but for the apps that tell strangers less than their
owners. ArchiSteamFarm asks for packages over the account's connection, which a sync opens about once
a day anyway.

steam-manager asks for both over a second connection, logged on as Steam's anonymous user. The
account's connection goes on sending what ADR 0007 lists and nothing else: the calls that begin,
renew and end a sign-in, the heartbeat and the log-off. The licenses themselves arrive on it without
being asked for.

## Considered options

- **The account's connection.** One connection instead of two, and Steam would hold nothing back from
  an app's owner. Every request on it is the account's, though, and these needn't be.
- **The Steam client's files on the computer.** No request at all. They exist only beside a Steam
  client signed in to the same account, nobody documents their formats, and the formats change: app
  info was one file and became 256 in a new layout.

## Consequences

- A profile that isn't signed in gets app info too.
- A sync that asks for either logs on once more, as nobody, once its account's connection is closed.
- An app whose info Steam gives in part to a stranger stays incomplete, and its row says so. Steam
  hands out an access token for very few of these, so none is asked for.
- Should Steam stop answering anonymous users about packages, what it told before stays, and new
  licenses would name packages and no apps, until the owner of the project decides whether the account
  may ask.
