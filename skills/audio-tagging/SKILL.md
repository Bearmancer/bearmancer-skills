---
name: audio-tagging
description: "Tag classical FLAC folders with toolbox from a MusicBrainz release or a booklet.csv table: make that table, retag, fix disc numbers and dates, date Pristine Classical albums, undo runs. Needs the PC. Not for finding a release or recording fact (music-lookup-artists)."
---

# Audio tagging

`toolbox audio` writes each tag with the value of the box's `booklet.csv`, else of its MusicBrainz release, else the file keeps its own. Your part is the release or [the table](#make-the-table), the review of the preview, [the red list](#fill-the-red-list), and stopping when a check fails. **Never edit MusicBrainz**: every correction is local.

**Never make up or correct a value yourself**, however wrong it looks. A wrong title, name, date or length is corrected by the owner, in the table, and the box is tagged again. A missing value you [look up](#fill-the-red-list). The one value set outside the table is [a DATE that the owner corrects](#a-date-that-the-owner-corrects).

For the dates of Pristine Classical albums (folders named `PASC212 - ...`), follow [Date Pristine Classical albums](references/pristine-dates.md) instead of the steps here.

## Before the first box

- **The PC.** Work where `toolbox --version` answers and the folder opens. The `arr-api-reference` skill says how to run a script on another PC. Put an accented path in a UTF-8 file that the script reads, never in the command. With no PC in reach, hand over the release id and the commands below.
- **The shell.** Run `[Console]::OutputEncoding = [Text.Encoding]::UTF8` first, or PowerShell garbles the accents and arrows that it saves to a file.
- **The exe.** An old one runs old code without a word. The checkout is the folder that holds `artifacts` in the path of `(Get-Command toolbox).Source`, and the version ends in the commit that the exe was built from: `git -C <checkout> diff --quiet <commit> -- src "*.props"`. On any exit code but 0, or when the version names no commit, run `dotnet publish <checkout>\src\App -c Release`.

## Make the table

A table serves a box that MusicBrainz lacks or that has files from [a disc other than a CD or SACD](#tag-a-box), or gives a MusicBrainz box what its booklet prints: it beats the release wherever a cell is filled. Its columns and faults are in ADR 0019 of the checkout. Save it as `booklet.csv`, in UTF-8, in the box folder: Excel's plain CSV is not UTF-8, and Toolbox refuses it.

- One row for each audio track, at the disc and track position of its file.
- Copy what a source says and correct nothing: where no source says anything, leave the cell blank, and MusicBrainz or the file supplies the value.
- `work` is the composition, for a box whose release gives none.
- `jacket` is the cover of the recording's original issue, not a reissue's. One filled cell serves its whole disc.
- Where the source gives one title to a group of tracks, leave `title` blank.
- Write each name as the source does, without a role or a number such as ` (2)`, with its Discogs artist id beside it. Toolbox turns the name into its sort name.
- For a box tagged from its table alone, fill `total_discs` in every row with the number of discs in the release. Toolbox counts them only from a MusicBrainz release: with a blank cell the file keeps its old `TOTALDISCS`, or has none.
- For a Discogs release, the API call that the `music-lookup-artists` skill allows gives the positions, credits and artist ids.
- For a box tagged with a MusicBrainz release, give every track a row. Fill `disc`, `track` and what the booklet prints.

The owner checks the table before a run reads it.

## Tag a box

Tag one box at a time: Toolbox spaces its MusicBrainz requests within one run only.

1. **Probe.** `toolbox audio probe "<folder>"` prints the number of files, their keys, and the stray keys that a write removes. Done when `Files` equals your own count from `fd -u -e flac . "<folder>"`. On Google Drive, `Get-ChildItem -Recurse` can come back empty.

	An SACD ISO goes through `toolbox audio sacd-convert` first. That writes a new folder beside the box, which is the one to tag, and keeps the folders in it: give each ISO its own `Disc 1`, `Disc 2`, since ISOs that share a folder each get one with the ISO's name. An APE image is split into FLACs. Video belongs to the `dvd-concert-curation` skill.

2. **Release.** The `music-lookup-artists` skill finds it, and knows the editions already settled. For a box that MusicBrainz lacks, [make its table](#make-the-table) and go to the preview. Done when one CD or SACD release has every disc and track of the folder at the same positions. Only CDs and SACDs count as discs, so a DVD in front of them shifts the numbers: `toolbox audio lookup --mbid <id>` prints the positions that Toolbox uses. The release may have more than the folder. With several editions, say which you took and why.

	A box that MusicBrainz splits into a release for each volume is tagged volume by volume.

	A Blu-ray, DVD, vinyl or download disc has no rows in Toolbox: a run with its release refuses the files that come from it, or pairs them with a CD of a mixed box. For such files the release is the source of the table instead: take the edition that the files came from, on MusicBrainz or Discogs, and read it as the `music-lookup-artists` skill says. [Make the table](#make-the-table), and go to the preview. Where the folder also holds the files of the box's CDs, one table serves them all; where it holds only those, tag them with the release. Done when the table has a row for every file, and the release has each of those tracks.

3. **Preview.** `toolbox audio tag "<folder>" <release> --preview > preview.txt`. Without `--preview` the command writes at once. The release is a MusicBrainz id or link. A box that is tagged from its table alone takes no release. A run with a release reads `booklet.csv` too when the folder holds one, so the owner checks the table before either. Done when a line reads `Paired N, Errors 0` and N is your count.

	An `ERROR` line blocks the whole write: report it and stop. Toolbox pairs by name alone: a folder begins `CD 1` or `Disc 1`, whatever the medium, and a file with its track number. `BD 1` counts as a folder without a number. With one disc in the release or table, such a folder is disc 1. With several, such folders pair only when none has a number and their files, in order, fill every disc. So check the release or table before you blame a name. Propose new names and wait, since the files are the owner's.

4. **Review** `preview.txt` and the file that its `Full list:` line names, which has every change of every file. Done when each of these is settled:

	- **The edition.** Compare the new `TITLE` of the first and last track of each disc with the old one and with the file's name, where the run sets one, and see that `ALBUM` and `LABEL` are those of your edition.
	- **`WARNING`, a length that differs.** Hold each against the `Length` of that row and its neighbours in `toolbox audio lookup --mbid <id>`: a match next door is a shifted disc, and none is another edition or performance. The absence of warnings proves little, since Toolbox is silent up to 12 seconds, and where the source has no length.
	- **Values that go.** Count by key the lines with nothing after the arrow in the full list. The stray keys are meant to go. Another key that a whole disc loses is a finding; a few tracks go in the report.
	- **People and ensembles** in a script that is not Latin: a finding.
	- **Lines about the table.** `no Discogs artist id for <name>` means that the name is written as the table has it, not as a sort name: add the id, or ask. Check a `DATE` that contradicts MusicBrainz against the booklet: what the booklet prints stands, anything else is a finding.

	A finding, or a warning that you can't explain, goes to the owner **before** you write. A clean review needs no yes.

5. **Write.** The same command without `--preview`. Done when it exits 0 and printed a `Run ID`, or `0 files` because nothing was left to change. An `ERROR` after the `Run ID` names a file that could not be saved, mostly because another program holds it. The rest is written: free that file and run the command again, which takes only what is left.

6. **Verify.** `toolbox audio verify "<folder>"` prints `[]`, and a second preview says `0 files, 0 changes` for the same N. You need both: `verify` looks at keys and numbers only, and prints `[]` for a folder without a FLAC. Then delete your logs.

7. **Report** the release, N, the `Run ID`, the files that [kept an old value](#what-the-preview-doesnt-show), and what [the red list](#fill-the-red-list) still holds.

A box of hundreds of discs can stand at `Fetching release` for long, because its credits come page by page. Leave it running.

## Fill the red list

Every run ends with a red list of the tags still missing and the odd names: `[unknown]`, `[no artist]`, one person written two ways. The full list names the files. It never stops a write, so the gaps are filled afterwards.

1. For each entry, search the box's booklet, then the sources that the `music-lookup-artists` skill allows, Discogs included.
2. Put what you find in `booklet.csv` and name its source in the report. A cell beats both MusicBrainz and the file.
3. The owner checks the table, then tag the box again.

Done when each entry is gone or reported as one that no source has. `SOLOISTS` is never on the list, and spoken tracks need no mark.

## Looks wrong, is right

- `DATE` `1962-65`: several sessions become one span.
- `INFO CD media without a folder`, a `TOTALDISCS` above the folder's discs, a `TOTALTRACKS` below the release's: the library holds parts of many boxes, and `TOTALTRACKS` counts the files paired on that disc. Never ask about a short box.
- `WORK` in the composer's language beside an English `TITLE`.
- From a table, a track whose `title` cell is blank keeps its own title.
- A name that keeps an accent MusicBrainz lacks: the spelling with more accents wins, from the file or the source.

## What the preview doesn't show

It lists what changes, never what a file keeps:

- **From MusicBrainz:** the old `DATE` and `WORK` of a track for which neither source has one. An old `DATE` is often the year of the box. `toolbox audio lookup --mbid <id>` shows the release's gaps as `"Date": null` or `"Works": []`. The old front cover stays too on a disc with no jacket in the table and none in the Cover Art Archive: the progress line `Cover art:` counts the discs that the Archive has one for.
- **`ARTIST`:** built from the soloists, conductor and orchestra that the file ends up with. A track with none of the three keeps its old one.
- **From a table:** whatever has a blank cell.
- **Always:** `GENRE`, `COMMENT`, `PERFORMER`, `RATING`, ReplayGain, and every picture but the front cover. No Toolbox command removes them: say so when the owner asks for it.

The rules and their reasons are in `docs/adr` of the checkout: 0005 journal, 0008 credits, 0010 keys, 0011 `TITLE` and `WORK`, 0012 where values come from, 0013 `DATE`, 0019 pairing, discs and covers.

## Tag a box again

- **It had the wrong release:** the right one overwrites it, except for what [a file keeps](#what-the-preview-doesnt-show). When the right source is a table, that is every value with a blank cell. Tell the owner which of those values stay wrong, and offer [an undo](#undo).
- **foobar2000 changed its tags:** it writes its own key names, and the placeholder that it shows for mixed values as a real value. A run puts that right, except for what a file keeps.

## Undo

`toolbox audio untag "<folder>"` restores, at once, every run since the last untag on the files under that folder. It has no preview. A folder that holds several boxes restores them all, so name the box.

1. List what it would restore, one line for each run, with its number of files and one of their paths:

	```powershell
	sqlite3 -readonly "<checkout>\state\toolbox.db" "select run_id, count(distinct path), min(path) from tag_write_journal group by run_id"
	```

2. Tell the owner that the box goes back to how it was before the first of those runs, and that a `DATE` set by hand goes back too, where one of them had changed it. Wait for their yes. To put right one value, tag the box again.
3. Probe one file of the box, run `untag`, and probe it again. Done when it exits 0 and its values are the old ones. A file that it names as missing was moved or can't be read: its values stay in the journal, so put it right and run `untag` again. The same goes for a file that is in use, which stops the run.

## A DATE that the owner corrects

MusicBrainz can hold the wrong session. Report the difference and change nothing. Only when the owner asks for it, for a box that they name, set it file by file:

```powershell
metaflac --remove-tag=DATE --set-tag=DATE=<value> "<file>"
```

Take each path from what `fd -u` prints and never type it: an accented name can be stored decomposed. Read the file back with `toolbox audio probe "<file>"`. The journal doesn't hold this change, and the next run on that box writes MusicBrainz's date again. In a box with a `booklet.csv`, put the date in the table instead and tag again.
