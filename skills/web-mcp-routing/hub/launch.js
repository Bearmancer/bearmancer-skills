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

var code;
try {
	code = shell.Run("\"" + WScript.Arguments(0) + "\" \"" + beside + "keeper.ts\"", 0, true);
} catch (error) {
	code = 1; // no bun.exe there
}

// A keeper that ran ends with 0 or 2, and has told of its failure itself. One that could not run can tell nothing, so it
// is told here: once, when two checks in a row have failed so, as one may fall in the middle of an install. The first
// leaves an empty file, and the notification fills it.
if (code === 0 || code === 2) {
	if (files.FileExists(failed)) files.DeleteFile(failed);
} else if (!files.FileExists(failed)) {
	if (files.FolderExists(folder)) files.CreateTextFile(failed).Close();
} else if (files.GetFile(failed).Size === 0) {
	// No quotes in the text, which is an argument itself.
	var text = "The check that keeps the Hub running cannot run. To see why, run keeper.ts with bun in " + beside
		+ " and read what it says.";
	var powershell = shell.ExpandEnvironmentStrings("%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe");
	var tell = "\"" + powershell + "\" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + beside
		+ "toast.ps1\" -Text \"" + text + "\"";
	var toast = shell.Run(tell, 0, true);
	if (toast === 0) {
		var told = files.CreateTextFile(failed, true);
		told.WriteLine("told");
		told.Close();
	}
}
WScript.Quit(code);
