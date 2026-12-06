# magicsunday.github.io

The site of the `magicsunday` account, built from the public repositories of the account.

## Build

`scripts/build.py` fetches the public, own, non-fork and non-archived repositories through the GitHub API and fills the project cards of `index.template.html`. `site.json` holds the curated parts, the repositories that are shown as featured chart cards, the repositories that are left out, the order of the cards and descriptions that replace the one of the repository. A repository without a usable description is skipped and named in the build output.

The build also writes `activity/index.html` from `activity.template.html`. `scripts/activity.py` reads the contribution graph of the public profile, the languages and contributors of the repositories and the download counts of Packagist, and draws four charts as inline SVG, so the page needs no script. The charts count the public, own, non-fork and non-archived repositories except the ones that `site.json` leaves out. A contribution graph, tooltip or response that cannot be read stops the build, and the deployed site stays as it is.

```sh
python3 scripts/build.py --out dist
python3 -m unittest discover -s tests
```

The `Pages` workflow runs the tests, builds the site and deploys it. It runs on every push to `main` and once a day, so a new repository shows up without an edit here. On a pull request it runs the tests and the build only and never deploys.

GitHub disables scheduled workflows of a public repository after a long time without repository activity. Enable the workflow again to restart the daily rebuild.
