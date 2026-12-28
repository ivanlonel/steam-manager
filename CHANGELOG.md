# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.8.0] - 2026-12-28

### Added

- Sync: the `collections` step reads your library collections, the groups you put games into in the library of the Steam client, from the file that the client keeps on this computer. It asks Steam nothing and needs no sign-in, so every profile has it. A sync that finds none says so, and what an earlier one read stays.
- Database schema: `library_collection_app` keeps the apps of each library collection. The schema changes, so the first open of this release rebuilds the database once.
- Reports: `v_games` shows the library collections each app is in (`library_collections`), to filter by as by `custom_lists`. A dynamic collection, whose games only the Steam client works out, is left out. The preset *Owned* shows the column, so a cloud copy that uses it gains the column at its next export, *Hidden* among the names; the export's preview names it first, and the docs' *Cloud copies* page says how to leave it out.

### Fixed

- The *Cloud copies* and *Sync* pages, and the bars of a command, show no `0` beside a part that has no total and has counted nothing, such as a preview that is still reading the copy.
- `cloud export` and `cloud import` show that they are reading the copy, which takes a while for a large one, instead of printing nothing until its preview.
- An artbook called *The Art of* something no longer counts as missing DLC. A campaign or an expansion of such a name still does.
- The header of a list column finds a name that has a space at either end, as Steam's tags *Dystopian* and *Parody* have: choosing one of them kept no row.

## [0.7.0] - 2026-12-28

### Added

- Reports: `v_games` and `v_wishlist` show how many DLC each game lacks (`missing_dlc_count`) and what they cost together in the home store now (`missing_dlc_price_in_cents`): the DLC that the store lists for the game, that the account doesn't have and that is sold by itself. Soundtracks, artbooks and other extras that their names tell don't count. The wishlist's grid shows the amount by default.
- Web interface: the *Bundles* page lists the Steam bundles that cost less than the apps you care about in them would cost separately, at Steam or at the shops you choose. You care about the wishlist, one of its categories or a custom list. Beside each bundle stand what those apps cost before, what their missing DLC costs, what else it brings and when its sale ends. It works from what a sync already brings.

### Changed

- The wishlist's grid answers a filter or a sort in a fraction of the time, as SQLite no longer works out the columns that nobody asked for.

### Fixed

- `tracking show`, `lists show` and the previews of a ranking and of the other Steam writes name an app that only the library or app info names, as `v_games` does, instead of `(not fetched yet)`.
- A new cloud copy no longer takes over the export record of an earlier one of its name, as one taken out of `settings.json` by hand leaves: it read as exported, and its first import compared with what the old one had sent. Adding one now waits up to 5 seconds for another program that writes the database, as renaming and removing one do.
- The *Cloud copies* page shows that a preview is reading the copy, which takes a while for a large one.
- The advice to export to a cloud copy before importing from it quotes the copy's name, which can hold a space.
- Saving a new home country on the *Profile* page keeps what a command changed in the settings while the save waited for the database, such as a cloud copy it added.

## [0.6.0] - 2026-12-27

### Added

- A run that has to renew the sign-in of an account Steam has locked says so, and asks nothing more with it: a sync runs the steps that need no sign-in and ends with code 1, and a Steam write changes nothing. The sign-in is kept, and tried again by the next run; `signout` can still end it.
- Sync: signed in, the `licenses` step gathers what each package the account has a license of holds. Steam sends the licenses themselves, which say when, how and from which country the account got each package, whenever the sign-in is renewed, so the account asks for nothing more; the step asks about the packages without signing in, and again once a week. A pasted token brings no licenses, which the summary says.
- Sync: the `app-info` step gathers what Steam tells its own client about each account app, and each app of the account's licenses, such as how large it is, how it starts and where its saves are. It asks without signing in, so every profile has it, and asks about an app again once a week.
- Database schema: `license` keeps every license of the account, those that ended included, `package` what Steam says of each license's package, and `package_app` the apps a package holds. The schema changes, so the first open of this release rebuilds the database once.
- Database schema: `itad_shop_price` keeps what every shop IsThereAnyDeal follows asks for each app now, with its cut and the lowest price recorded there, so that a filter can look only at the shops you buy from. A sync asks IsThereAnyDeal for nothing more. The docs' *Reports* page gives a filter for the wishlist's apps that cost as little as they ever did at the shops you choose.
- Database schema: `app_info` keeps all that Steam tells its own client about each app, as JSON, with the size of what Steam would install of it on Windows, in English, and of the download for that.
- Reports: `v_games` shows when, how and from which country the account got each app (`license_date`, `license_payment` and `license_country`, of the earliest license in force that holds it) and how many such licenses there are (`license_count`), DLC included. A date can be older than the app itself, as a publisher can add an app to a package later. `owned` still says what the library lists.
- Reports: `v_games` shows how large each app is on Windows, in English: `install_mb`, what Steam installs, and `download_mb`, what it downloads for that, in millions of bytes. Most DLC is blank, as Steam lists its files under the game, and so is a download for which Steam's own figure can't be true. An app that neither the store nor the library names takes its name from app info, and one the store doesn't describe its type, so a search by name or a filter for DLC finds these too.
- Web interface: an app's page shows the licenses that hold the app and their packages, with all that Steam says of each package folded, and the grid of `package` hides that column until the user shows it.
- Web interface: an app's page shows all that Steam tells its own client about the app, folded, and takes its title from the library, or else from app info, when the store has no name for it. The grid of `app_info` hides that column until the user shows it.

### Changed

- A logon Steam refuses after too many attempts now says so, beside the number of Steam's result.

### Fixed

- An answer with a number too large for the database, or a time no calendar reaches, no longer keeps the profile from opening: the answer is reported as malformed and skipped, as others are.

## [0.5.0] - 2026-12-27

### Added

- Command line: `notion keep` keeps a profile's Notion token, a personal access token or an internal connection's, once Notion accepts it, in the system's credential store, and `notion forget` forgets it. `profile show` says whether one is kept, and `profile remove` forgets it too.
- Command line: `google keep <key file>` keeps a profile's Google service account key, once Google accepts it, in the system's credential store, and names the address to share spreadsheets with; `google forget` forgets it. `profile show` names the service account whose key is kept, and `profile remove` forgets it too.
- Command line: cloud copies keep a profile's tracking statuses and custom lists in a Notion database or a sheet of a Google spreadsheet, of the games a preset of `v_games` picks, with the preset's columns. `cloud add --notion` takes a page shared with the token, and `cloud add --sheets` a spreadsheet shared with the service account, or either takes the database or sheet a copy made on another computer; `cloud export` reads the copy, shows what it adds, changes and removes there and each edit made in it that it would overwrite, then asks; `cloud import` brings back the statuses and list memberships edited in the copy since the last export, after a preview too, or all of them when nothing was exported from the profile; `cloud list` lists the copies, `cloud rename` renames one, `cloud preset` gives it another preset, and `cloud remove` forgets it. An export changes rows, then removes them from the last up, then adds them, so that a run cut off never holds more rows than the copy will. In a sheet, the statuses and lists are dropdowns, the lists as chips, and an export stops before it writes at a row sorted or moved since its preview.
- Web interface: the *Cloud copies* page, linked from every page, adds, exports, imports, renames and removes a profile's cloud copies, and gives them another preset. An export or an import shows the command's preview first, then runs in the server, beside a sync if one is running, and can be stopped. The Profile page keeps and forgets the Notion token and the service account's key, and deleting a preset names the cloud copies that export it.

### Changed

- Signing in: `signin`, and the browser, sign a profile in as a Steam client, over the protocol Steam's own client speaks, instead of as the Steam Mobile App. A sign-in an earlier version made is no longer used, and a sync that needs one ends with code 1 until you run `steam-manager signin` again. That forgets the earlier sign-in without ending it at Steam, so remove the earlier steam-manager from the account's authorized devices there, as the command says. A pasted token still serves.
- Signed in, the token a sync gets to read the account is kept in the system's credential store for the day it lasts, so that a day's syncs and Steam writes log on to Steam once. The name the account signs in with is kept there too, and so is Steam's number for the area the computer connects from: each logon sends both.
- Reports: `genres` is a JSON array of the names, as every other list is, instead of the names joined by a comma and a space. A filter written for the old text, such as one a preset or a bookmarked address keeps, no longer matches: choose the genre in the header filter again.
- Reports: `v_games` lists every app the store described, also those without review totals that are on none of the account's lists.
- `export --preset` takes a column the preset names in any case, as the report spells it, and each column once. A preset none of whose columns the report still has is refused, rather than exporting every column. `export` with an unknown table and a preset names the table, not the preset.
- A settings file edited by hand that holds two presets of one grid whose names differ only in case or spacing, or a grid preset named as one steam-manager brings, is refused with both names: one of each pair could be listed but never opened.
- The tag commands, and the browser's tag runs, go a hundred apps at a time: they read those apps' pages, send their votes and read the pages again before the next hundred, so a run Steam refuses ends within minutes instead of after hours of reading pages.
- `wishlist rank --preset` with a name no ranking has says that there is no such ranking, rather than no such preset.
- Web interface: a ranking preset can be saved for `v_wishlist` alone, the one report a page ranks.

### Removed

- Reports: `v_app_scores`, whose every column `v_games` holds. Opening a profile drops its view.

### Fixed

- A sign-in that Steam refuses only for now, as after too many attempts, is no longer taken for one that is over: `signout` keeps it, and says so, instead of forgetting it, and a sync gives Steam's reason instead of asking to sign in again.
- Web interface: a Profile page left open while `web` restarts no longer keeps a dead QR code: each server numbers its codes from the moment it starts. A page still showing a code hides it, and says why, once another tab begins a sign-in by password.
- Web interface: a Profile page left open on an account removed and added again no longer says that the removed profile's sign-in was kept.
- Web interface: a grid shows the columns a preset edited by hand names in other capitals, instead of calling them gone, as `export --preset` now does.
- Web interface: a column shown or hidden on a grid whose address asks for columns stays so after a reload.
- Web interface: Back to a grid or a Chart page always fetches it again, so its preset menu is never from before a preset was renamed or deleted.
- Web interface: a chart of a report no longer works out columns it doesn't show to count its rows.
- A wishlist category that Steam answers without saying whether it created it is reported as one that may exist.
- Two programs that open a profile an older release wrote, at the same moment, no longer end one of them with a missing view.

## [0.4.0] - 2026-12-18

### Added

- Command line: `wishlist add` and `wishlist remove`, `follow` and `unfollow`, and `ignore` and `unignore` change the signed-in account's lists on Steam. Each shows what it would change and what that loses, asks, sends an app a second, and fetches the list again.
- Command line: `wishlist rank` sorts the Steam wishlist by any columns of its report (`--by "wilson_score DESC"`), keeps the apps at chosen ranks (`--keep 1-20`), shows each new rank beside the current one, and sends the order once confirmed. The profile keeps the last ranking, so the next needs no options, and `--undo` puts back the order from before it.
- Command line: `wishlist category add` and `remove` put wishlisted apps in one of Steam's wishlist categories and take them out; `match` makes a category hold exactly the apps an SQL filter keeps; `rename` renames one, and `notify` turns its notifications on or off. Steam can't delete a category, so a name the wishlist doesn't have is refused without `--create`.
- Command line: `tag add` and `tag remove` apply a tag to apps on Steam and withdraw it, and `tag report` and `tag unreport` report one as wrong for them and take that back. Each reads the apps' store pages first and sends only what changes. Both votes are public, which the preview says, and a tag Steam doesn't list is refused without `--create`.
- Reports: `v_steam_writes` shows the write log, which the profile now keeps: every app those commands sent, when, what became of it, the rank a ranking gave it, the wishlist category it was put in or taken out of, the tag applied, reported or withdrawn, and what the change lost, such as a wishlist item's rank, date and categories.
- Web interface: a grid's Steam menu changes the ticked rows, or every row the filter keeps, on the account's lists on Steam, and an app's page shows which lists it is on and changes them. Each shows the preview and asks first, then runs on the Sync page.
- Web interface: the same menu and an app's page put wishlisted apps in a wishlist category and take them out, and the menu makes a category match the filter. The Statuses and lists page renames the categories and switches their notifications.
- Web interface: the same menu and an app's page apply a tag, withdraw it, report one as wrong and take that back. The tags Steam lists and your own are offered, and a name neither has is applied only once you agree to the preview, which says so. An app's page shows the tags you applied to it and reported on it.
- Web interface: **Rank**, on the `v_wishlist` grid, opens the Ranking page, which shows every app's new and current rank for an ORDER BY and the ranks to keep, and sends that order to Steam or puts back the one from before the last ranking.
- Sync: signed in, the `applied-tags` step reads the tags you applied to apps in the store, or reported as wrong there, into `applied_tag`. Steam has no list of them, so a sync of chosen apps reads each one's store page, and an ordinary sync reads those of the apps known to have one again once a week.
- Reports: `v_achievement_status` names each app, and `v_wishlist_category_size` each category.
- Reports: `v_games` shows every column the database holds once per app after its own: the store data, the short texts, the three review summaries, the best offer and its home price, the other sources' figures, and the library, achievement, wishlist and ignored details.
- Reports: `v_games` lists each app's tags, the heaviest first, its genres, store categories, content descriptors, and the languages of its interface, full audio and subtitles; the header filter offers the tags' and languages' names.
- Reports: `v_applied_tags` lists the tags you applied to each app, or reported on it, and `v_games` shows the applied ones in `applied_tags`, which its header filters.
- Reports: `v_games` lists every app on one of the account's lists or organized by you, those the store no longer describes too, and shows what only the lists' own reports had: wishlist categories, discounts, publishers, developers, franchises, demos, playtests, Steam awards and more.
- Command line: `export --preset` exports only the rows a preset of the grid keeps, in its order and columns; `wishlist rank --preset` ranks by a ranking saved under a name, and `wishlist category match --preset` takes the filter of a preset of `v_wishlist`. `v_games` brings four presets: *Owned*, *Ignored*, *Followed* and *Tracked*.
- Web interface: **Preset**, above a grid, opens a preset and saves the grid's filter, order and columns under a name, renames and deletes one; the Chart and Ranking pages save charts and rankings the same way. Nothing changes a preset until **Save**, and the presets `v_games` brings are only saved under another name.
- Web interface: the pager offers 500, 1000, 2500, 5000 and 10000 rows a page, and All, which shows every row the filter keeps on one page, up to 5 million values.

### Changed

- Reports: `v_wishlist` orders the apps Steam keeps one number for, the unranked ones above all, by the date added and then the appid, as the store's page does, so its `original_sort_order` is the rank shown there.
- Web interface: a grid opens on 100 rows a page instead of 50.
- Web interface: a page carries only the columns the grid shows, so a large page of a wide report loads faster; showing a column reads the page again.
- Web interface: a grid counts its rows without working out the columns the filter doesn't read, which makes `v_games` open faster.
- Reports: in `v_games`, a game owned and never played shows 0 minutes instead of blanks, and an app without a name in the store takes the one your library gives it.

### Removed

- **Breaking:** the reports `v_owned`, `v_ignored`, `v_followed` and `v_tracked`, whose views opening a profile drops. `v_games` holds every fact they had, and its presets keep the same apps: *Owned* for `v_owned`, *Ignored* for `v_ignored`, *Followed* for `v_followed` and *Tracked* for `v_tracked`, in the web interface's **Preset** menu or with `export v_games --preset Tracked`. A view of your own that reads one of them needs `v_games` instead, where some columns take another form: `steam_release_date` is a day (`2011-04-18`), not a day and time; `release_from_early_access_date` is a date and time as text, not Unix seconds; `playtime_2weeks` is 0, not blank, for an owned game not played lately; and `percent_positive`, `review_count`, `is_free`, `is_early_access` and `is_coming_soon` are blank where the retired reports showed 0, for an app without reviews or a flag the store never sent, so `is_free IS NOT 1` finds the games that aren't free. The age rating's interactive elements, which `v_ignored`, `v_followed` and `v_tracked` called `interactive_elements`, are `rating_interactive_elements` there, and `interactive_elements` is what they called `survey_interactive_elements`.

### Fixed

- Web interface: **Organize** and **Sync**, for every row the filter keeps, say `apply the filter first` while the WHERE box holds a filter not applied. They worked on the rows of the last one applied.
- Web interface: Back to a grid reads its rows again, so it shows what a sync or a change just did; and **Organize** offers the lists again when it is set to change a custom list. It offered the statuses.
- Command line: a question whose input ends without an answer, as with `< NUL` on Windows or Ctrl-D, exits 1 and says to confirm with `--yes`. It exited 0, as after a no.
- Web interface: a page of a profile whose `settings.json` can't be read, or a column choice that can't be saved, says why instead of `Internal Server Error`.
- Web interface: a sign-in cancelled before Steam answered its beginning no longer goes on waiting in the server, nor, begun with the password, ends the sign-in the profile had; and a sign-in waiting in two tabs no longer hides one tab's QR code, nor leaves one tab with a code Steam has renewed. Once one tab has kept its approval, the others now say that the profile is signed in, also on Cancel.
- Web interface: one sign-in, sign-out or removal of a profile goes on at a time, and another is refused until it ends. An approval that reached the server while another tab signed out or removed the profile was kept after it, and so stayed working at Steam; so could an IGDB or IsThereAnyDeal key be kept for a profile just removed. One that comes as Cancel is clicked is now ended at Steam, or the page says how to end it; one being kept already stays, and the page shows so.
- Web interface: a sign-in goes on waiting for its approval while Steam can't be reached, and each of its requests gives up after one retry instead of minutes of them.
- Web interface: removing a profile no longer keeps every other profile's settings and column choices waiting while Steam ends its sign-in.
- Web interface: a chart of a column holding an infinite or enormous number leaves it out and counts it, instead of failing.
- Web interface: a histogram of integers as large as a SteamID64 bins and labels them exactly, instead of failing.
- Web interface: a bar chart of a number column labels each bar with every digit, so two close values no longer share a label.
- Web interface: error messages are readable in dark mode.
- Web interface: a table you added to the database, with a text column named as a report's list, such as `tags`, filters that column as text instead of failing.
- Sync: two hints Steam began sending on 2026-12-18 for its own store page, `basic_info.featured_creator_home_sort` and each featured app's `creator_clan_account_id`, are read and not stored, so a sync no longer reports them as unknown fields.
- Sync: a DLC that an app's store page highlights and lists again among its other DLC is no longer reported as a mismatch, `dlc_for_purchase.dlc[] repeats`.

## [0.3.0] - 2026-12-14

### Added

- Command line: `web` serves every profile's reports and tables in the browser, on this computer alone (`127.0.0.1`), with the `web` extra (`steam-manager[web]`). Each opens in a grid a page at a time, with a WHERE box that takes a SQL condition and an ORDER BY box that a header click fills; each report opens on its main columns. The SQL runs read-only, refused anything but reading, and stopped after 10 seconds.
- Web interface: an appid opens the app's page, with everything the database holds about it, its prices included, and its images from Steam's servers, and Download writes what a grid shows, its rows, order and columns, in any of the export formats.
- Web interface: a filter under each header writes its SQL into the WHERE box, shaped by what the column holds (text, a number, a flag or a list of names), and a Columns list shows, hides and orders a grid's columns, kept in the profile's settings.
- Web interface: a grid whose rows name apps has boxes to tick and an Organize menu, which sets or clears the tracking status and adds to or removes from a custom list, for the ticked rows or, once asked, every row the filter keeps. A status or list named for the first time is created on the way.
- Web interface: an app's page shows its tracking status and custom lists and changes them, and a Statuses and lists page adds, renames and removes the tracking statuses, moves one up or down, and creates, renames and deletes the custom lists.
- Web interface: a Sync page starts a sync, with the command's steps and options, or a full catalog fetch, shows each part's progress while it runs, and stops it. One runs at a time, in the server, so closing the page leaves it running, and every profile's Sync page names the profile whose run goes on; Ctrl-C on the server stops it as it stops the command.
- Web interface: an app's page syncs that app, and a grid's Sync menu syncs the ticked rows or, once asked, every row the filter keeps. Every source the profile asks is asked about the chosen apps again, and about no other app.
- Web interface: a Profile page, linked from every page, shows a profile's folder and sign-in, saves its settings (the home and fallback countries, the language, Augmented Steam and IsThereAnyDeal, and each maximum age), checked as `profile add` checks them, and keeps and forgets its Twitch app and IsThereAnyDeal key, each checked by its service first. A Sync page whose run ended with errors links to it.
- Web interface: a Profiles page lists the profiles and adds one, served at once, and a profile's page removes it, as `profile remove` does, after asking. `web` with no profile starts on the Profiles page instead of exiting.
- Web interface: a profile's page signs it in, by a QR code it draws and redraws as Steam renews it, by the account name and password with the Steam Guard code or approval Steam asks for, or by a pasted token, and signs it out, as `signin` and `signout` do. Cancel ends a sign-in that waits.
- Web interface: a grid's Chart link draws the rows its filter keeps as a bar chart, a histogram, a line over a date column by year or month, or a scatter chart whose points open their apps' pages. The address keeps the chart, and a Data table under it holds its figures.

### Changed

- HTTP transport: steam-manager sends its requests with httpx2 instead of httpx.

### Fixed

- Command line: `profile remove` on a profile whose files another program holds, such as a SQL tool on Windows, keeps its sign-in, Twitch app and IsThereAnyDeal key. It signed the profile out and forgot both before it found the files held, and kept the profile without them.
- Command line: `sync`, `catalog fetch --full`, `catalog import`, `rebuild`, `export`, `web` and the `tracking` and `lists` commands show opening the profile as a part, `opening`, when the open loads; a `tracking` or `lists` command on a loaded profile shows none. After an upgrade, the open loads the whole archive, which takes minutes, and showed nothing: a sync seemed stuck after its `sign-in` bar. A part Ctrl-C interrupts ends failed instead of done, the open a sync's second Ctrl-C stops included; a sync's first Ctrl-C still ends its step's part with the count it reached.
- Sync: three failed batches in a row end the `itad` or `igdb` step, with `stopping IsThereAnyDeal's batches: 3 failed in a row` (or IGDB's) among the hosts that stopped, and exit code 1. Each batch that got an answer reset the host's failure count, so an outage, or a home country IsThereAnyDeal doesn't know, added minutes of retries for every batch left.
- IsThereAnyDeal: an answer in more than one currency names them all; a deal's `voucher` is reported as a field nothing stores instead of dropped; an answer holding one game twice fails its batch; and `itad keep` says so when IsThereAnyDeal names no game for app 620, which checks the key, instead of sending an empty list.
- Sync: a genre Steam never names is asked about once a month (`app_genres`' new maximum age, `P30D`), not on every sync, unless forced, and a sync of chosen apps asks only the chosen apps about their own unnamed genres.
- Reports: `genres` leaves out a genre Steam never names instead of showing its id, such as `34`, among the names: Steam's `appdetails`, the one source of genre names, leaves some genres out of the very apps whose store entry lists them.
- Command line: `profile show` says `IsThereAnyDeal: off` when the setting is off and the credential store fails; `igdb keep` refuses a client ID that isn't printable ASCII, such as one saved with a byte order mark, before anything is kept.

## [0.2.0] - 2026-12-12

### Added

- Command line: `signin` keeps a profile's sign-in, by a QR code the Steam Mobile App approves, by the account name, password and Steam Guard code, or by a token pasted from the browser's `steamLoginSecure` cookie, in the system's credential store; `signout` ends it at Steam and forgets it. `profile show` says until when a profile is signed in, and `profile remove` signs it out first.
- HTTP transport: POST requests, and headers given to one request alone.
- Command line: `profile add` also takes the bare name a custom profile URL ends in, such as `gabelogannewell`.
- Database schema: the tables of what only a signed-in account can read, as the notebooks have them: `owned_game`, `playtime`, `achievement_progress`, `game_note`, `private_app`, `ignored_app`, `wishlist_category` and `wishlist_item_category`. The schema changes, so the first open of this release rebuilds the database once.
- Sync: signed in, the `ignored` and `library` steps fetch the ignored apps, the library with its play times, private apps, achievement progress and game notes, and the `wishlist` step a private profile's wishlist and the wishlist's categories. `sync` renews the profile's sign-in on its own, and keeps the longer one when Steam extends it; one that no longer works leaves the other steps to run, and the summary says so with code 1.
- Sync: the library and the ignored apps are account apps, so they get full entries, review histograms and, for a profile that turned Augmented Steam on, its figures, private apps included. A profile that already turned it on asks about these apps too from its first signed-in sync.
- Reports: `v_owned`, `v_ignored`, `v_achievement_status` and `v_wishlist_category_size`; `v_games` says whether each app is owned or ignored, and `v_wishlist` lists each app's wishlist categories.
- Reports: `v_games`, `v_wishlist`, `v_owned`, `v_followed` and `v_ignored` show what Augmented Steam says of each app: HowLongToBeat's three times, the day's and the all-time peak of players, and Metacritic users' and OpenCritic's scores.
- Database schema: `offer_price.is_free_to_keep`, `offer_price.free_to_keep_ends`, `offer.free_to_keep_base_package` and `app.is_free_temporarily` keep a free-to-keep promotion: until when a package is given away, and which one. A sync no longer reports them as fields nothing stores. The schema changes, so the first open of this release rebuilds the database once.
- Database schema: `app_dlc_dependency` and `app.dlc_packageid` keep what a DLC's store page has said since 2026-11-30: the other DLC it requires, with their packages, and its own package. A sync no longer reports them as fields nothing stores.
- Sync: the DLC an account DLC requires gets a full entry, as the account app's own DLC do.
- Database: the first tables of the user's own data, `tracking_status`, `tracked_app`, `custom_list` and `custom_list_app`, which keep each app's tracking status, the day it changed and the custom lists it is in. Every profile, new or existing, starts with the statuses backlog, playing, played, dropped and on-hold. Nothing rebuilds these tables: `rebuild` and a new release's schema keep them, and Alembic migrates them. A database a newer release migrated is refused with one line.
- Reports: `v_games`, `v_wishlist`, `v_owned`, `v_followed` and `v_ignored` show each app's tracking status, the day it changed and its custom lists; `v_tracked` lists every app with a tracking status or in a custom list, apps no sync has fetched yet included.
- Sync: an app with a tracking status or in a custom list is an account app: it gets a full entry, its figures and, for a profile that turned Augmented Steam on, that server's.
- Database schema: `igdb_app` keeps IGDB's time to beat for each app IGDB knows: the IGDB game its appid names, IGDB's three times in minutes and the number of submissions behind them. The schema changes, so the first open of this release rebuilds the database once.
- Reports: `v_games`, `v_wishlist`, `v_owned`, `v_followed`, `v_ignored` and `v_tracked` show IGDB's time to beat right after HowLongToBeat's: its three times, the submissions behind them and the IGDB game matched.
- Command line: `igdb keep` checks a Twitch app's client ID and secret with Twitch and keeps them in the system's credential store, the secret typed unseen; `igdb forget` forgets them. `profile show` says whether the profile asks IGDB.
- Sync: the `igdb` step, after `apps`, asks IGDB which game every catalog app is and how long it takes to beat, for a profile that keeps a Twitch app. Twitch refusing it lets the other steps run, and the summary says so with code 1.
- Database schema: `app.public_branch_time_updated` keeps when an app's public build last changed, which Steam began sending on 2026-12-09. Steam's two `featured_creator_home_*` hints are read and not stored, so a sync no longer reports them as fields nothing stores. The schema changes, so the first open of this release rebuilds the database once.
- Database schema: `itad_app` keeps IsThereAnyDeal's prices for each account app it knows, in the home country's currency: the best deal now at any store, the historical low with its store and date, and the lows of the last year and three months. The schema changes, so the first open of this release rebuilds the database once.
- Reports: `v_games`, `v_wishlist`, `v_owned`, `v_followed`, `v_ignored` and `v_tracked` show IsThereAnyDeal's prices right after Steam's.
- Command line: `itad keep` checks an IsThereAnyDeal key with IsThereAnyDeal and keeps it in the system's credential store, typed unseen; `itad forget` forgets it. A new profile setting, `itad` (`profile add --itad`), turns IsThereAnyDeal on, and `profile show` says whether the profile asks it.
- Sync: the `itad` step, after `apps`, asks IsThereAnyDeal for the account apps' prices in the home country, for a profile that turned it on and keeps a key; each request tells IsThereAnyDeal, under that key, which apps the account cares about. A refused key, or none the credential store can give, lets the other steps run, and the summary says so with code 1.
- Command line: `tracking set`, `clear` and `show` give apps a tracking status, named by appid or store URL, and `statuses`, `add-status`, `rename-status` and `remove-status` customize the statuses; `lists create`, `delete`, `rename`, `add`, `remove` and `show` keep custom lists. `tracking import` and `lists import` replace them from a CSV file, such as an export of `v_tracked` edited in a spreadsheet, after saying what changes and asking. `profile remove` says it deletes them too.

### Changed

- Command line: `profile remove` forgets the profile's Twitch app too, as it signs the profile out.

### Fixed

- Command line: a `settings.json` whose `steamid` isn't its profile folder's name, as a tool that reads JSON numbers as floating point leaves it (JavaScript's `JSON.parse`, jq 1.6), is an error line naming both, instead of a profile that syncs another account.
- Command line: `lists add` says "2 apps were in it already", and an app no sync has fetched yet is "it", not "them"; `lists import` counts the apps it moves, not their memberships; a status or list name holding a control character is refused, typed or imported; a store URL is read by its ASCII digits alone, and an error never shows a URL's user name and password; and a bug met while a command loads is a traceback, not one error line.
- Sync: IGDB's answer holding a row for an appid or game not asked is retried, then reported, instead of dropped; an app whose own answer is cut short fails alone, not its batch; and the app token each sync and `igdb keep` mint is ended once they are done with it. A Twitch app kept with a blank client ID or secret is damaged, and `sync igdb` says so alone.
- Command line: end of input at a hidden prompt (Ctrl-D on Linux and macOS), such as `signin --token`'s, ends the command with one line instead of a traceback.
- Loader: when a store item sends an offer's price twice, on its page and in a shorter record that leaves fields out, the price keeps the page's values: a free promotion's original price and its 100% discount were lost, and the sync reported a `discount_pct` mismatch.
- HTTP transport: no cookie a server sets is kept and sent again.
- Export: a Parquet column no row fills, such as Augmented Steam's figures before any app has them, takes its declared type instead of `null`, so the file's schema no longer changes once a row fills it.
- Credential store: an error a backend raises that keyring doesn't wrap, such as Windows' with no logon session under OpenSSH or a scheduled task, is a one-line error, not a traceback.
- Command line: an unknown command lists every command, not only `profile`, and the help no longer shows negative flags that only restate a default (`--no-yes`, `--no-full`, `--empty-steps`).
- Command line: an unknown SteamID in `STEAM_MANAGER_PROFILE` names the variable; without `LOCALAPPDATA` the data folder is found in the user's `AppData\Local`; end of input at `profile remove`'s question keeps the profile.
- Command line: `profile add` checks its settings before asking Steam, a failed lookup is an error line, and a lookup answered with a page that isn't the profile's, such as a rate limit, is retried instead of read as "no profile".
- Command line: `profile list` shows the readable profiles when one `settings.json` is broken, names it, and exits 1.
- Command line: an archive or database that isn't SQLite, or is damaged, is an error line in every command, not a traceback.
- Sync: a part that failed says so (", failed" on a pipe, "(failed)" on a bar); a part without a total shows its count; ended bars are whole. An unreadable listing no longer stops the summary, `catalog fetch --full` on a profile never listed says to list first, Ctrl-C during a load waits for it, as does a second one, and the sign-in renewal shows as a part.
- Sync: an app whose batch failed in the home store is no longer asked of the fallback stores in the same run, which could describe it from the wrong store; the next sync asks the home store again.
- Sync: a catalog part ends at the number of apps the store listed, where it could end at "205838 of 205837".
- Command line: when another program keeps writing a profile's files, a command says so on one line, not in a traceback.
- Command line: an error the system gave no reason for shows its text instead of "None".
- Sign-in: a damaged credential entry is named, `signout` clears it and `profile show` no longer crashes. A store that fails after an approval ends the sign-in at Steam; another account's approval whose revocation failed names both accounts; a failed store's summary no longer advises `signin`. A game note with neither an appid nor a shortcut id is skipped instead of ending the sync.
- Sign-in: the QR code is pure black on white, redrawn in place, with warnings printed above it.
- Export: `--output` naming a folder and a missing extra are error lines checked before the profile loads, an extra that is installed but won't import, such as a pyarrow whose DLL fails to load, counts as missing, and a full disk while writing an Excel sheet is an error line too; two exports to one file no longer share a part file, and an export deletes the part files that killed exports to the same file left over a day ago; one row reads "1 row".
- Kaggle import: a raw file dated in the future, one that isn't gzip and a file that can't be opened are refused; the summary counts the answers the archive took, so importing again says none, and counts the review totals left without a name once they are loaded.
- HTTP transport: a host that gives no answer to three requests in a row is asked nothing more, and once such requests went to more than one host, no host is, so an offline sync ends in about 18 minutes instead of asking each host for about 45 minutes; a request already retrying then stops too, and the summary has one "every host" line.
- Reports: every view column declares INTEGER, REAL or TEXT, so other SQLite tools no longer show the figures a report works out, such as `v_games`' scores, price and flags, as text. The next open rewrites the views.
- Catalog: a listing whose total shrinks while it is listed ends at the new total instead of failing, and a store item without an id, or a page without its total, fails its request, naming the endpoint, instead of raising a bare `KeyError`.
- Augmented Steam: an answer missing one of its five sections, such as `{}`, is retried like a failed request and never archived, instead of an empty row fresh for 14 days; a pause asked for longer than the server's hour ends the step instead of stalling the sync, and the summary names it; the wait for the hour shows until when.
- Loader: a listing's unknown fields, and a listing that can't be read, are reported once, not by every load; a short record's images, screenshots and trailers report a new field at its own path, and images or a review summary sent as `{}` load as missing; a review histogram or an Augmented Steam row is taken from its app's latest answer, so an older import never replaces a newer one; an app known only as a reference or by its player count gets `is_listed` without waiting for a listing to change; an app whose failed answer arrives after short records filled it takes the one a rebuild would take; a catalog sync no longer describes again every app that has a full entry, which made its load long after an import; a library answer whose rows can't be built no longer drops achievement progress.
- Raw archive: a copy of the archive that wrote as often as its original is no longer taken for it, so a database that loaded one loads the other's answers too; importing the same files again no longer makes the next command load.
- HTTP transport: a `Retry-After` date counts from the answer's own `Date`, not this computer's clock; a redirect is never followed, even through a client set to follow them; an error's endpoint keeps its port.
- Raw archive: a SQLite file holding other tables is refused instead of made an archive, and so is a time UTC can't hold; the WAL is cut back to 64 MiB once a long read let it grow; a file kept in another journal mode is used with a warning; two processes opening a new or an older archive take turns; a current archive opens without waiting for a sync that is writing it; a refused file is left as it was, and the error says to move it.
- Database: `offer_price.discount_pct` divides before it scales, as Steam does, so a bundle exactly 28.5% off shows 28% as on Steam, and a full catalog's import no longer reports it as a mismatch.
- Loader: a subscription that a short record includes is checked against its renewal, not against the groups its page lists, so a full catalog's import no longer reports nine `included_offer.package_group` mismatches that were none; a renewal sent empty is none.
- Docs: the install commands follow the release instead of naming v0.1.0, the usage pages link the Commands page, and the front page and README no longer say there is no sign-in.
- Steam: a batch's items are dated when its answer arrived; a batch that leaves out apps names them, achievement progress included; a field Steam adds beside every batch's items is reported once a run, not once a batch; genres are asked in the home country.
- Database: a flag refuses a value that only looks like one, such as `"1"` or `2`; a file kept in another journal mode is used with a warning; two processes opening right after an upgrade rebuild the Steam tables once, in one transaction that an interruption rolls back; a current database opens without waiting for a sync that is loading it.

## [0.1.0] - 2026-12-01

### Added

- Project scaffold: packaging, quality gates, git hooks and continuous integration.
- Documentation site, release workflow, Renovate configuration, pull-request labels and issue templates.
- HTTP transport: per-host pacing, retries honouring `Retry-After`, a stop after ten failures in a row, and secrets kept out of errors and logs.
- Steam endpoints for milestone 1, needing no login: the catalog listing, store items, lookups, exact review totals, the review histogram, current players, profile resolution, wishlists and followed apps. Their answers are validated by payload models that report any field Steam adds.
- Raw archive: the latest answer per source, kind, key and country, compressed, in a per-profile SQLite file.
- Database schema, part 1: lookups, apps, classification and credits, as the notebooks have them, dropped and recreated empty whenever their schema changes.
- Database schema, part 2: relations, offers, media, store lists, requirements, reviews, the wishlist and followed apps.
- Reports: app scores, games, the wishlist and followed apps, computed by the application and written into the database as views.
- Loader: fills the database from the raw archive, loading only what changed, and reports the fields nothing stores, the values that don't follow and the answers it skipped.
- Profiles and the sync: settings per profile, and a sync that fetches only what is stale, archives as it goes and loads after each step.
- Command line: `steam-manager` (or `python -m steam_manager`) with the profile commands, `rebuild`, `status` and `db path | check`. Opening a profile skips the load when the archive holds nothing new. The raw archive's layout is now version 2: once this release opens an archive, an older release refuses it.
- Command line: `sync` and `catalog fetch --full`, with a progress bar per part on a terminal and plain lines when piped; the summary lists failed requests by endpoint, and a country whose store lists nothing is warned about.
- Command line: `export` writes any table or report as CSV, TSV, JSON or JSON Lines, and with the `parquet` and `excel` extras as Parquet or an Excel sheet.
- Loader: soundtracks' tracks and credits, season-pass backfilled releases, review histogram events, the Steam Deck review's announcement, a video's running time and an app's first franchise.
- Loader: a row apps share (an offer, its price, a creator page, a trailer) keeps the newest answer's values, whatever order answers load in. The schema changes, so the first open of this release rebuilds the database once.
- Command line: `catalog import <folder>` imports the steam-games Kaggle notebook's catalog, its full store items and exact review totals, in minutes instead of a full fetch's hours.
- Sync: the opt-in `augmented` step stores HowLongToBeat's times, player peaks, Metacritic users' and OpenCritic's scores and the Widescreen Gaming Forum's grades for the account apps, from Augmented Steam's server (`profile add --augmented-steam`). A run of failures on a host now stops only that host, and the later steps go on. The schema changes, so the first open of this release rebuilds the database once.
- Sync: the `augmented` step runs alongside the later steps and waits out Augmented Steam's hourly limit of 200 requests; the summary says how many apps wait, and the sync exits 0. `sync --augmented-all` asks every stale app, 18 s apart.
- Usage documentation: installing a release, a first profile, sync and export, the settings, every sync step and its summary, the reports and export formats, and a command reference generated from the program's own help.
