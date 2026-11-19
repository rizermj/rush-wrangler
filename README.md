# Rush Wrangler: Recruitment Scheduler

A website for scheduling recruiters into bump groups, one round at a time.
The person running recruitment uploads CSVs, generates a round, marks no-shows,
finalizes it, and then moves on to the next round. Everything runs in the
browser, so no server is needed. GitHub Pages hosts it for free.

## The Problem

  Every January at the University of Michigan over 1400 underclassmen decide to participate in Panhellenic Recruitment, otherwise known as "Sorority Rush".  While the Panhellenic Association has its own systems for distributing potential new members (PNMs) across chapters, each sorority is left to manage its own side of recruitment.

  Therefore, sororities must their schedule their chapters for each day of recruitment in preparation for waves of PNMs arriving to meet their organization. This task quickly devolves into a giant spreadsheet puzzle: dozens of parties, a hundred-plus members with different class and work schedules, bump groups that need the right number of people, and partners who should (or shouldn't) be paired together. 

  Done by hand, this would take a whole committee an entire night, and the result was prone to errors and couldn't be optimized for anyone's ease. On top of that, chapters often receive their PNM numbers for a day only the night before, so an entire chapter would go to sleep not knowing how intense the next day of recruitment would be.

  Rush Wrangler turns that all-night job into minutes. Once the day's PNM numbers arrive, the recruitment chair enters them, uploads recruiter availability, and generates a complete schedule (who works each party, in which bump group, and who works as an alternate), so the chapter can know its plan the same night. 

  Rush Wrangler in addition allows for the recruitment chair to make decisions that help them optimize for their specific chapter. 

## What's in this folder

| Folder | What it is |
|---|---|
| `docs/` | **The website.** This is the folder GitHub Pages publishes. |
| `docs/engine/` | The Python scheduling engine. It runs in the browser through [Pyodide](https://pyodide.org). |
| `tests/` | Scripts that run the engine on your computer, so you can check changes without the website. |
| `data/` | Sample CSVs. |
| `scheduler/` | The old Flask version, kept for reference. The website doesn't use it. |

### Where to change things

- **Workload, break and floater rules:** `docs/engine/attendance.py`. The comment at the top explains how it works.
- **How bump groups are chosen:** `docs/engine/grouping.py`, plus `pair_score` in `docs/engine/season.py`.
- **Defaults for every setting:** `docs/engine/settings.py`.
- **CSV reading and error messages:** `docs/engine/csvio.py`.
- **Excel layout:** `docs/engine/export.py`.
- **The web page itself:** `docs/index.html`, `docs/app.js` and `docs/style.css`.

After you change a `.py` file, test it with:

```
python tests/run_sample.py data
```

This prints each round and checks every rule (availability, separations, breaks). It ends with `problems: 0` when everything holds. `python tests/big.py` checks speed with a 150-person chapter.

**When you publish a change,** bump `VERSION` at the top of `docs/app.js` (`"1"` → `"2"`). This makes people's browsers fetch the new engine files instead of using cached ones.

## Putting it online (one-time setup)

You don't need to learn git commands for this. GitHub Desktop does it with buttons.

1. Make a free account at [github.com](https://github.com).
2. Install [GitHub Desktop](https://desktop.github.com) and sign in.
3. In GitHub Desktop, choose **File → Add local repository**. Pick this folder (`recruit-scheduler-app`). When it says the folder isn't a repository yet, click **create a repository**.
4. Click **Publish repository**. Untick "Keep this code private" if you want it public. Pages on private repos needs a paid plan.
5. On github.com, open the repository and go to **Settings → Pages**. Under "Build and deployment", set **Source** to *Deploy from a branch*, set **Branch** to `main`, and choose the **/docs** folder. Click **Save**.
6. After a minute or two, the page shows your site's address, something like `https://YOUR-NAME.github.io/recruit-scheduler-app/`. Share that link.

**Updating the site later:** make your changes, open GitHub Desktop, write a short summary, then click **Commit to main** and **Push origin**. The site updates within a couple of minutes.

## Privacy note

Recruiter data never leaves the user's browser. It isn't uploaded to GitHub or anywhere else. It's saved in that browser, and users can download a save file to back it up or hand it to someone else. Don't commit real recruiter CSVs to the repository if it's public.
