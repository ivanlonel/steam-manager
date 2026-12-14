# Chart.js 4.6.3

What the web interface draws its charts with: <https://www.chartjs.org>, MIT licensed (`LICENSE.md`).
These are the release's own files, byte for byte, from the npm package `chart.js@4.6.3`, whose
tarball matched the registry's integrity
(`sha512-KbF9XJ3USE/eqhh5yNJh5fNIu/yDtVabYaNk2SueG86wpmN4XPAp+EAiOsTMQWdvnhUEDfvqd3RJuM37cWEKXg==`):

| File | From the package | SHA-256 |
| --- | --- | --- |
| `chart.umd.min.js` | `dist/chart.umd.min.js` | `aa7281a46b2bee72d57d87f710ff7d4e085b6c44681b0eb79556dd2513c96ea8` |
| `LICENSE.md` | `LICENSE.md` | `41a84aa2caba645f966a18d9c2056b73e6d3a81d80bc0046bc0011a2634d4cce` |

The script's last line names a source map this folder leaves out; a browser's developer tools may
say they can't load it.

Renovate doesn't track these files. To update them, by hand and in a pull request of its own:

1. Download the new version's tarball from `https://registry.npmjs.org/chart.js/<version>`
   (its `dist.tarball`), into an empty folder, and check it against that answer's `dist.integrity`.
1. Copy the two files above from it, replace the version and the checksums here, and read the
   release notes for changes to the options `../../charts.js` uses.
1. Check each kind of chart in a browser, its console free of errors.

The git hooks skip this folder, and `.gitattributes` keeps git from changing its line ends or
showing its diffs.
