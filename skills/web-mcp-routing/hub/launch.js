// What the scheduled task runs, with wscript.exe, which has no window. It runs the keeper beside it with window style 0,
// which hides it, waits, so that the task has one instance at a time, and passes its exit code on. The arguments are the
// path of bun.exe and the task's time limit in minutes.
var shell = new ActiveXObject("WScript.Shell");
var files = new ActiveXObject("Scripting.FileSystemObject");
var beside = WScript.ScriptFullName.replace(/[^\\]*$/, "");
var folder = shell.ExpandEnvironmentStrings("%USERPROFILE%\\.rigor\\hub\\");
var hold = folder + "keeper.hold";
var failed = folder + "keeper.failed";

// `key-rotator stop` holds the Hub off by a file, so that the program that runs both can be replaced. It is looked at
// here because even the keeper would run bun.exe. An old one counts no more: a PC that restarts in the middle of an
// update gets its Hub back.
var HOLD_MS = 90 * 60 * 1000;
if (files.FileExists(hold)) {
	var age = new Date() - new Date(files.GetFile(hold).DateLastModified);
	if (age >= 0 && age < HOLD_MS) WScript.Quit(0);
}

// What `failed` holds: how many checks in a row did not come to an end of their own, or "told" once the owner has been
// told of them. A check is counted before it runs, because the task ends this launcher too when a keeper hangs. A keeper
// that came to its end has told of its failure itself. One that could not run, or did not end, can tell nothing, so it
// is told here: once, after two in a row, as one may fall in the middle of an install.
var APART_MS = 30 * 1000; // two starts closer than this are one check
// One that hangs lasts until the task's time limit, and the next starts within a minute: a minute more is still in a row.
var ROW_MS = (Number(WScript.Arguments(1)) + 2) * 60 * 1000;
var misses = 0;
var told = false;
var since = ROW_MS;
if (files.FileExists(failed)) {
	var note = files.OpenTextFile(failed);
	var noted = note.AtEndOfStream ? "" : note.ReadAll();
	note.Close();
	told = noted === "told";
	misses = Number(noted) || 0;
	since = new Date() - new Date(files.GetFile(failed).DateLastModified);
}
var inRow = since >= 0 && since < ROW_MS;
if (!told && misses === 2 && inRow) tellOnce(); // the second one ran into the task's time limit, so nothing was told
else if (!told) {
	if (!inRow) misses = 0;
	if (misses === 0 || since >= APART_MS) write(String(++misses));
}

var code;
try {
	code = shell.Run("\"" + WScript.Arguments(0) + "\" \"" + beside + "keeper.ts\"", 0, true);
} catch (error) {
	code = 1; // no bun.exe there
}

// The exit codes with which the keeper ends its check itself: keeper.ts says what each means.
var DONE = 0;
var FAILED = 2;
if (code === DONE || code === FAILED) {
	if (files.FileExists(failed)) files.DeleteFile(failed);
} else if (!told && misses === 2) tellOnce();
WScript.Quit(code);

function write(text) {
	if (!files.FolderExists(folder)) return; // the Hub has never been started here
	var file = files.CreateTextFile(failed, true);
	file.Write(text);
	file.Close();
}

function tellOnce() {
	told = tell();
	if (told) write("told");
}

/** Whether the notification was shown. */
function tell() {
	// No quotes in the text, which is an argument itself.
	var text = "The check that keeps the Hub running cannot run, or does not end. See " + folder
		+ "hub.log, or run keeper.ts with bun in " + beside + " to see why.";
	var powershell = shell.ExpandEnvironmentStrings("%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe");
	var command = "\"" + powershell + "\" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + beside
		+ "toast.ps1\" -Text \"" + text + "\"";
	return shell.Run(command, 0, true) === 0;
}
