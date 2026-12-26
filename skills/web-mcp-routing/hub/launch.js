// What the scheduled task runs, with wscript.exe, which has no window. It runs the keeper beside it with window style 0,
// which hides it, waits, so that the task has one instance at a time, and passes its exit code on. The argument is the
// path of bun.exe.
var shell = new ActiveXObject("WScript.Shell");
var files = new ActiveXObject("Scripting.FileSystemObject");
var beside = WScript.ScriptFullName.replace(/[^\\]*$/, "");
var folder = shell.ExpandEnvironmentStrings("%USERPROFILE%\\.rigor\\hub\\");
var hold = folder + "keeper.hold";
var failed = folder + "keeper.failed";

// `web-data-hub stop` holds the Hub off by a file, so that the program that runs both can be replaced. It is looked at
// here because even the keeper would run bun.exe. An old one counts no more: a PC that restarts in the middle of an
// update gets its Hub back.
var HOLD_MS = 90 * 60 * 1000;
if (files.FileExists(hold)) {
	var age = new Date() - new Date(files.GetFile(hold).DateLastModified);
	if (age >= 0 && age < HOLD_MS) WScript.Quit(0);
}

// How many checks in a row did not come to an end of their own, or "told". It is counted before the check runs, because
// the task ends this launcher too when a keeper hangs. A keeper that ran ends with 0 or 2, and has told of its failure
// itself. One that could not run, or did not end, can tell nothing, so it is told here: once, after two in a row, as one
// may fall in the middle of an install.
var APART_MS = 30 * 1000; // two starts closer than this are one check
var ROW_MS = 7 * 60 * 1000; // one that hangs lasts until the task's time limit, and the next starts within a minute
var count = "0";
var since = ROW_MS;
if (files.FileExists(failed)) {
	var note = files.OpenTextFile(failed);
	count = note.AtEndOfStream ? "0" : note.ReadAll();
	note.Close();
	since = new Date() - new Date(files.GetFile(failed).DateLastModified);
}
if (count === "2" && since >= 0 && since < ROW_MS) {
	if (tell()) write(count = "told"); // the second one ran into the task's time limit, so nothing was told
} else if (count !== "told") {
	if (since < 0 || since >= ROW_MS) count = "0";
	if (count === "0" || since >= APART_MS) write(count = String(Number(count) + 1));
}

var code;
try {
	code = shell.Run("\"" + WScript.Arguments(0) + "\" \"" + beside + "keeper.ts\"", 0, true);
} catch (error) {
	code = 1; // no bun.exe there
}

if (code === 0 || code === 2) {
	if (files.FileExists(failed)) files.DeleteFile(failed);
} else if (count === "2" && tell()) write("told");
WScript.Quit(code);

function write(text) {
	if (!files.FolderExists(folder)) return; // the Hub has never been started here
	var file = files.CreateTextFile(failed, true);
	file.Write(text);
	file.Close();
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
