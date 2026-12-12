# Tabulator 6.7.1

The grid the web interface draws its tables with: <https://tabulator.info>, MIT licensed (`LICENSE`).
These are the release's own files, byte for byte, from the npm package `tabulator-tables@6.7.1`,
whose tarball matched the registry's integrity
(`sha512-6CMy17XdemQaIdg1BOqD5K6nzF2xoD47eRNiBYJBK+QrLWji7sgukyPjKXYrjRdWLwbGENdUsiAYJrNS3XeUfw==`):

| File | From the package | SHA-256 |
| --- | --- | --- |
| `tabulator.min.js` | `dist/js/tabulator.min.js` | `4e218e8d309e9b704089e7808f5484f5257ea645ba4e4808c0ae13969500d55c` |
| `tabulator.min.css` | `dist/css/tabulator.min.css` | `ff598d8e961398e09a8e52ab21740e5ed952c84feebbdacec8f8a362dd3f73db` |
| `LICENSE` | `LICENSE` | `191a2ee554684e1064c897b432f0e1bc6dfa714ca045d3f6ea2cf692cbd398b7` |

Renovate doesn't track these files. To update them, by hand and in a pull request of its own:

1. Download the new version's tarball from `https://registry.npmjs.org/tabulator-tables/<version>`
   (its `dist.tarball`), into an empty folder, and check it against that answer's `dist.integrity`.
1. Copy the three files above from it, replace the version and the checksums here, and read the
   release notes for changes to the options and events `../../app.js` uses.
1. Check the grid in a browser, its console free of errors.

The git hooks skip this folder, and `.gitattributes` keeps git from changing its line ends or
showing its diffs.
