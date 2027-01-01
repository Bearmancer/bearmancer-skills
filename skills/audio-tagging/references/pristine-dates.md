# Date Pristine Classical albums

Gives every track of a Pristine Classical album its recording date in `DATE`, and touches no other tag. `toolbox audio tag` is not for this: it removes every key outside its own list.

The script finds the easy dates and names the rest. **It knows no album**: what it can't place, you read, and on a layout it has not met that can be a third of the tracks. Never add a rule to it for one page. A parsing rule earns its place when at least three albums by two conductors need it, and goes when they no longer do. When a page misleads the script, prefer a general check that marks the track `unclear`.

## What counts as the date

- The day the music was played: the session, concert or live broadcast. Not the issue, remaster, review, premiere or composition date, nor the year in an album title when a fuller date exists.
- Each work has its own. One album often joins sessions years apart, and a bonus track often comes from another concert than the rest.
- Written as ADR 0013 of the Toolbox checkout says: `1962-03-12`, `1962-03`, `1962`, `1962-65`. An approximate date (`c. May 1916`), which the script leaves `unclear`, keeps its year only.
- No source, or two that disagree with nothing to settle them: leave the file's date, and report the track with both quotes.

## Sources, in this order

1. The album's page on pristineclassical.com, which the script reads.
2. The booklet and back cover in the album folder. Read the page images, not the extracted text, when that is empty, garbled or set in columns: small print is where the full dates are.
3. Another album's page or booklet that holds the same performance.

A page and a booklet that agree to the year but differ in detail: take the more exact one. When they contradict each other, it is a finding for the owner.

## Steps

`<work>` is a temporary folder outside the library. Put the script's path, as below, in quotes.

1. **Compare.** `uv run "<skill dir>/scripts/pristine_dates.py" "<library>" --work "<work>"`, with `--only CODE ...` for some albums. It loads one page at a time, so run a whole library in the background. A second run reads the saved pages. Done when its track count equals your own count of the FLACs.

2. **Sort `report.csv`** by `matched`, which says how a date was tied to its track:

	| `matched`          | The page                                                                                   | You                       |
	| ------------------ | ------------------------------------------------------------------------------------------ | ------------------------- |
	| `direct`           | gives one date for this work, or for the whole album                                       | accept                    |
	| `named`            | names the composer or work beside the date                                                 | accept                    |
	| `in order`         | lists as many dates as works, and ties none                                                | confirm in the booklet    |
	| `unclear` or blank | has dates that disagree or are unread, numbers its tracks unlike the files, or has no date | read the page and booklet |

	`page_date` is the date to write for an accepted row. Three results need your eyes whatever `matched` says: `DIFFERENT YEAR`, `SAME YEAR, DIFFERENT DATE` and `TAG IS MORE EXACT`. The page can be wrong, and a file's better date stays.

	Then hold 10 accepted albums, chosen among those with several works, against their pages. One wrong row: check every accepted album with several works.

3. **Read the rest.** Do it yourself for up to 20 albums. Beyond that, give a subagent up to 20 albums of one conductor each, and no album to two. It returns a dates file with two more columns, `source` and `quote`, the exact words that hold the date. It writes no tag and never guesses.

4. **Audit what was read.** Every quote is in its source, and every date belongs to the work and not only to the album. Check each bonus track and each album with more than one date, and at least 10 other rows for each subagent. One wrong row: check all of that subagent's rows.

5. **Dates file.** UTF-8 CSV with the columns `code`, `file` and `new_date`, one row for each track that changes. Run step 1 again with `--new "<dates file>"`. Done when each row that is not `MATCH` has a reason you can state.

6. **Ask.** Show the owner how many tracks change, each year that changes, and each track without a date. Before the first write, show one album written on a copy. Wait for their yes.

7. **Write.** Step 1's command with `--apply "<dates file>"` in place of `--new`. It stops before the first write when a file is missing, and checks each tag and the audio bytes of each file afterwards. Done when it prints the count, and a second run says `0 written`.

8. **Report** the tracks written, those left and why, and where `undo-*.csv` is. `--apply` on that file puts the old dates back. Keep it until the owner is content, then delete `<work>`.
