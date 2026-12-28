# steam-manager

A local application that gathers one Steam account's store and account data into a database and
helps its owner manage that account.

## Language

### Accounts and storage

**Profile**:
One Steam account's local data: its database, its raw archive and its settings.
_Avoid_: User, account (for the local data), workspace

**Raw archive**:
The compressed, unmodified answers a source returned, kept so the database can be rebuilt.
_Avoid_: Cache, dump, raw store

**Answer**:
What one source returned for one key, in one country when it depends on one: the unit the raw
archive keeps.
_Avoid_: Response, record

**Source**:
A place raw answers come from: the Steam store, Augmented Steam's server, IGDB, IsThereAnyDeal,
Kaggle files, the Steam client protocol or a file of the Steam client on this computer.
_Avoid_: Provider, backend, fetcher

**Sign-in**:
The permission a profile keeps, in the system's credential store, to read what only its signed-in
account sees, and to change the account's lists.
_Avoid_: Login, session, token (for the sign-in itself)

**Locked account**:
An account Steam has closed until the lock is lifted. Its sign-in is kept, and isn't renewed
meanwhile.
_Avoid_: Banned, limited or suspended account (Steam uses each for something else)

**Machine ID**:
Random characters a profile keeps in the system's credential store, by which Steam tells this computer
from the account's others.
_Avoid_: Hardware ID, device ID, machine token (that is Steam Guard's)

**Cell ID**:
Steam's number for the area a computer connects from, which Steam answers a logon with. A profile
keeps the one it got when its sign-in was last renewed, and its next logon sends it back.
_Avoid_: Region, location, cell (alone: that is a grid's or a sheet's)

**Notion token**:
The token of an internal connection a user creates in their Notion workspace (which Notion used to
call an integration), or a personal access token of theirs, which a profile keeps in the system's
credential store to reach its cloud copies there.
_Avoid_: API key, sign-in

**Service account**:
The Google account a user creates for steam-manager in a Google Cloud project of their own, whose key
a profile keeps in the system's credential store to reach its cloud copies in Google Sheets.
_Avoid_: Google sign-in, OAuth, robot

**Twitch app**:
The application a user registers with Twitch, whose client ID and secret a profile keeps in the
system's credential store to ask IGDB.
_Avoid_: API key, IGDB account, sign-in (that is Steam's)

**IsThereAnyDeal key**:
The API key of the app a user registers with IsThereAnyDeal, which a profile keeps in the
system's credential store to ask prices.
_Avoid_: Token, sign-in, Twitch app

**Sync**:
Fetching what is stale from the sources into the raw archive and loading it into the database.
_Avoid_: Refresh, update, pull

**Rebuild**:
Replaying the raw archive through the loader without contacting any source.
_Avoid_: Reload, regenerate, reindex

**Report**:
A named table of results over the database, such as the games or the wishlist, which the
application computes and also writes into the database as a view.
_Avoid_: View (for the report itself), tab

**Cloud copy**:
A Notion database or a sheet of a Google spreadsheet holding the apps a preset of `v_games` picks,
with their tracking statuses and custom lists, which the user exports to and imports from.
_Avoid_: Mirror, remote, backup, sync (that is the sources')

**Export record**:
What a profile's last export sent to a cloud copy, and its imports brought in since, which an
import compares the cloud with.
_Avoid_: Snapshot, base, sync state

**Managed column**:
A column of a cloud copy that steam-manager writes: those every copy has, and its preset's. The
others are the user's own, which steam-manager never reads.
_Avoid_: System column, own column (that is the user's)

**Preset**:
A named filter, sort and columns of a grid, a named chart, or a named ranking, which a profile keeps or
steam-manager brings.
_Avoid_: Saved filter, saved view, template

### Store data

**App**:
Anything Steam identifies by an appid: a game, DLC, demo, mod, software or playtest.
_Avoid_: Game (unless it really is one), title, product

**Catalog**:
The apps a profile knows about, together with their store data.
_Avoid_: Library (that is the owned apps), store, index

**Light entry**:
A catalog app holding only its name, type and review summary.
_Avoid_: Stub, partial app

**Short record**:
The brief form of an app, package, bundle or creator page that a full entry nests in its own
answer, which only fills gaps that nothing better describes.
_Avoid_: Nested entry, included item, record (alone)

**Full entry**:
A catalog app holding everything the store returns for it.
_Avoid_: Detailed app, complete record

**Offer**:
A package or bundle, identified by its kind and id, which is what a price belongs to.
_Avoid_: Purchase option (Steam's name for an offer listed under one app), product, item

**Package**:
What Steam grants a license for: a set of apps under one number. The store sells some as offers;
others come only with a key or a gift.
_Avoid_: Sub, subscription, product

**Bundle**:
An offer made of packages, each less the bundle's discount, of which an account pays only for those
whose apps it lacks.
_Avoid_: Pack, set, collection, deal, package (that is one part of it)

**App info**:
What Steam tells its own client about an app: the size of its files, how it starts, where its saves
are.
_Avoid_: Product info, metadata, store data (that is the store's)

**Home country**:
The store country a profile asks first.
_Avoid_: Region, locale, primary country

**Fallback country**:
A store country asked, in order, only for apps the home country doesn't sell.
_Avoid_: Secondary region, alternate store

**Historical low**:
The lowest price IsThereAnyDeal has recorded for a game across the stores it follows, in the home
country's currency.
_Avoid_: All-time low, ATL, record low

**Store category**:
A Steam store feature flag on an app, such as single-player or full controller support.
_Avoid_: Feature, tag, category (unqualified)

**Tag**:
A label Steam's players give an app, such as roguelike, weighted by how many gave it.
_Avoid_: Category, custom list

**Applied tag**:
A tag the user gave an app on Steam, one of the votes its weight counts.
_Avoid_: My tag, user tag, custom tag

**Reported tag**:
A tag the user told Steam is wrong for an app. A tag is applied or reported on an app, never both.
_Avoid_: Flagged tag, downvoted tag, banned tag

### The account

**Account apps**:
The apps tied to the account: on its wishlist, in its library, followed, ignored, or given a
tracking status or custom list by the user.
_Avoid_: My games, user apps, owned apps

**Library**:
The apps Steam lists as the account's own, almost all games and software. Its DLC is known by the
licenses.
_Avoid_: Collection, owned list, catalog

**License**:
What the account was granted for one package: when, how and from which country. Steam can end one, so
only a license in force counts.
_Avoid_: Purchase (many weren't bought), ownership, key

**Missing DLC**:
The DLC of a game that the account lacks and the home store sells by itself, but for extras such as
soundtracks, artbooks and wallpapers.
_Avoid_: DLC left, remaining DLC, unowned DLC

**Wishlist category**:
A grouping the user created on Steam for wishlist items.
_Avoid_: List, tag, status

**Library collection**:
A grouping of library apps in the Steam client: one the user created there, or Steam's own Favorites
or Hidden. The apps of a dynamic one come from a filter, which only the client runs.
_Avoid_: Category, list, folder

**Tracking status**:
The user's single, optional state for an app, chosen from a set the user can customize.
_Avoid_: Category, list, collection, state

**Custom list**:
A named set of apps defined by the user in steam-manager; an app can be in many.
_Avoid_: Category, collection, tag, tracking status

**Steam write**:
A change to one of the account's lists on Steam, sent once the user confirms its preview.
_Avoid_: Change event (that is a sync's), edit, action

**Write log**:
The profile's record of each app its Steam writes sent, with its outcome and what the change lost.
_Avoid_: History, audit trail

**Rank**:
An app's place on the wishlist, counted from 1 as the store's wishlist page counts it.
_Avoid_: Priority (the number Steam keeps, which may skip some), position

**Ranking**:
The sort and the kept ranges of ranks that give the wishlist a new order. A profile keeps the last one
sent, and others as presets.
_Avoid_: Order (alone), saved sort

**Change event**:
A persisted record that a sync saw an app released, leave Early Access, get delisted, change its
original price, or gain DLC while owned.
_Avoid_: History, snapshot, log entry
