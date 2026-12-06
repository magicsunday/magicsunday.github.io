# magicsunday.github.io, agent notes

This file collects contributor conventions for the repository of the account site.

## Layout

| Path | Purpose |
| --- | --- |
| `index.template.html`, `style.css` | The page. The two `<!-- projects:… -->` markers are replaced by the build. |
| `activity.template.html`, `activity.css` | The activity page. The `<!-- activity:… -->` markers are replaced by the build. |
| `assets/` | Screenshots of the chart modules and the fan chart of the hero. |
| `site.json` | Curated parts of the project list, see `README.md`. |
| `scripts/build.py` | Build, standard library only. |
| `scripts/activity.py` | Collects the figures of the activity page and draws its charts as inline SVG, standard library only. |
| `tests/` | Tests of the build, run with `python3 -m unittest discover -s tests`. |
| `.github/workflows/pages.yml` | Test, build and deploy to GitHub Pages. |

## Content

- Only public repositories of the account are listed, never forks, archived or private ones.
- A description of a project states what the repository itself says. Check it against the repository description and its README before it goes into `site.json`.
- The screenshots show persons who died before 1950 only.
- The yearly total of the activity page is the figure of the public contribution graph of the profile, so it matches what a visitor sees there.

## Git flow

- Commit subjects and the pull-request title are governed by the shared `commit-convention` gate of `magicsunday/.github`. In short, a `GH-`-prefixed subject must match `^GH-\d+: [A-Z]`, every other subject `^[A-Z]`, a capitalised English imperative, and conventional-commit prefixes (`feat:`, `Fix:`, …) are rejected. It runs on every pull request via `.github/workflows/commit-lint.yml`.
- Branches for an issue are named exactly `GH-<N>`. The pull-request body closes the issue with `Closes #<N>`.
- Never add a `Co-Authored-By:` trailer or any other AI attribution.
