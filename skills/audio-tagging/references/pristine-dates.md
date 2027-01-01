# Date Pristine Classical albums

Gives every track of a Pristine Classical album its recording date in `DATE`, and touches no other tag. `toolbox audio tag` is not for this: it removes every key outside its own list.

**The script does the dating.** No agent reads pages in its place, and no dates are typed by hand. When it gets a page wrong, teach it the way of writing that the page uses, never the page: no album code, work, person or sentence of one album. A run over 100 albums or more enforces that. It fails and names each word in a reading rule that fewer than 3 pages hold as an ordinary lower-case word, so a name or a phrase of one page does not pass. Delete what it names.

## What counts as the date

- The day the music was played: the session, concert or live broadcast. Not the issue, remaster, rebroadcast, edition or composition date, nor the year in an album title when a fuller date exists.
- Each work has its own. One album often joins sessions years apart, and a bonus track often comes from another concert than the rest.
- Written as ADR 0013 of the Toolbox checkout says: `1962-03-12`, `1962-03`, `1962`, `1962-65`. An approximate date (`c. May 1916`) keeps its year only.

## What the script does

It reads the track listing of the page, pairs each file with a page track by length, name and number, and ties each date to its tracks. `matched` in `report.csv` says how:

| `matched`                                       | The page                                                      |
| ----------------------------------------------- | ------------------------------------------------------------- |
| `shared`, `above`                               | gives one date below or above the tracks                      |
| `named`, `numbered`, `starred`, `disc`, `track` | names the work, track, star or disc beside the date           |
| `in order`                                      | lists as many dates as works, in the same order               |
| `same work`, `near`                             | dates the other movements, or the music around a spoken track |
| `one of`, `album`                               | does not say which date is whose: the range is written        |
| `unknown`                                       | says that the date is unknown                                 |

`changes.csv` holds the tracks to change. A file's own date stays when it agrees with the page and is more exact, or when it is a year that an undecided page lists.

## Steps

`<work>` is a temporary folder outside the library. Put the script's path, as below, in quotes.

1. **Run.** `uv run "<skill dir>/scripts/pristine_dates.py" "<library>" --work "<work>"`, with `--only CODE ...` for some albums. It loads one new page at a time, so run a whole library in the background. A second run reads the saved pages. Done when its track count equals your own count of the FLACs.

2. **Test.** Hold 20 random albums of `report.csv`, and each `DIFFERENT YEAR` group of `changes.csv`, against the saved pages. After a change to a rule, compare `report.csv` before and after, and account for every row that moved. A wrong row is a fault in a rule: mend the rule, and run again.

3. **Ask.** Show the owner how many tracks change, each year that changes, and each track without a date. Before the first write, show one album written on a copy. Wait for their yes.

4. **Write.** The same command with `--apply "<work>/changes.csv"`. It stops before the first write when a file is missing, and checks each tag and the audio bytes of each file afterwards. Done when it prints the count, and a run without `--apply` says `0 to change`.

5. **Report** the tracks written, those left and why, and where `undo-*.csv` is. `--apply` on that file puts the old dates back. Keep it until the owner is content, then delete `<work>`.
