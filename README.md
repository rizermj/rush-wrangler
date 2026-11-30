# Rush Wrangler: Recruitment Scheduler

A website for scheduling recruiters into bump groups, one round at a time.
The person running recruitment uploads CSVs, generates a round, marks no-shows,
finalizes it, and then moves on to the next round. Everything runs in the
browser, so no server is needed. GitHub Pages hosts it for free.

## The Problem

  Every January at the University of Michigan over 1400 underclassmen decide to participate in Panhellenic Recruitment, otherwise known as "Sorority Rush".  While the Panhellenic Association has its own systems for distributing potential new members (PNMs) across chapters, each sorority is left to manage its own side of recruitment.

  Therefore, sororities must their schedule their chapters for each day of recruitment in preparation for waves of PNMs arriving to meet their organization. This task quickly devolves into a giant spreadsheet puzzle: dozens of parties, a hundred-plus members with different class and work schedules, bump groups that need the right number of people, and partners who should (or shouldn't) be paired together. 

  Done by hand, this would take a whole committee an entire night, and the result was prone to errors and couldn't be optimized for anyone's ease. On top of that, chapters often receive their PNM numbers for a day only the night before, so an entire chapter would go to sleep not knowing how intense the next day of recruitment would be.

  ## The Solution

  Rush Wrangler turns that all-night job into minutes. Once the day's PNM numbers arrive, the recruitment chair enters them, uploads recruiter availability, and generates a complete schedule (who works each party, in which bump group, and who works as an alternate), so the chapter can know its plan the same night. 

  Rush Wrangler in addition allows for the recruitment chair to customize their recruitment schedules to match their chapter-specific needs. This includes
  - Allowing for recruiters of different classes to be scheduled with different priority
  - Optimizing for recruiters to maintain their groups between rounds
  - Allowing for the Recruitment chair to pair specific recruiters in groups, as well as separate specific recruiters
  - Always balancing the relative workloads so each recruiter works a fair amount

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



## Privacy note

Recruiter data never leaves the user's browser. It isn't uploaded to GitHub or anywhere else. It's saved in that browser, and users can download a save file to back it up or hand it to someone else. Don't commit real recruiter CSVs to the repository if it's public.
