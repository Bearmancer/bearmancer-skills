# Registers the one scheduled task that runs the keeper, at the owner's log on and every minute, and starts it; removes
# it; or waits until no check of it runs. The task runs the launcher in this folder. This script runs no keeper itself,
# so that a terminal run as administrator starts no Hub that a plain keeper could not stop.
param([string]$Name = 'KeyRotator', [switch]$Remove, [switch]$Wait)
$ErrorActionPreference = 'Stop'
# The task ends a check that takes longer. launch.js is told of it.
$minutes = 5
$limit = New-TimeSpan -Minutes $minutes

if ($Remove) {
	Unregister-ScheduledTask -TaskName $Name -Confirm:$false
	# The name under which toast.ps1 sends the notifications.
	Remove-Item 'HKCU:\Software\Classes\AppUserModelId\KeyRotator' -Recurse -ErrorAction SilentlyContinue
	return
}

if ($Wait) {
	$until = (Get-Date) + $limit + (New-TimeSpan -Minutes 1)
	while ((Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue).State -eq 'Running') {
		if ((Get-Date) -ge $until) { throw "the check of the task $Name does not end" }
		Start-Sleep -Milliseconds 200
	}
	return
}

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$bun = (Get-Command bun -CommandType Application | Select-Object -First 1).Source
if (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $Name }
# wscript.exe has no window, and launch.js hides the one the keeper's console would have.
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\wscript.exe" `
	-Argument "//B //Nologo //E:JScript `"$PSScriptRoot\launch.js`" `"$bun`" $minutes"
$triggers = @(
	New-ScheduledTaskTrigger -AtLogOn -User $user
	New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
)
# Interactive: it runs only while the owner is logged on, in their session, so that it can show a notification.
# https://learn.microsoft.com/windows/win32/taskschd/principal-logontype
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
# By default a task neither starts nor goes on while the PC runs on its battery.
# A task runs below normal priority unless told otherwise, and the Hub it starts would too:
# https://learn.microsoft.com/windows/win32/taskschd/tasksettings-priority
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
	-MultipleInstances IgnoreNew -ExecutionTimeLimit $limit -Priority 4
$null = Register-ScheduledTask -TaskName $Name -Action $action -Trigger $triggers -Principal $principal `
	-Settings $settings -Force
Start-ScheduledTask -TaskName $Name
$port = if ($env:HUB_PORT) { $env:HUB_PORT } else { 8787 }
$until = (Get-Date).AddSeconds(30)
do {
	try {
		if ((Invoke-RestMethod "http://127.0.0.1:$port/check" -TimeoutSec 2).name -eq 'key-rotator') { return }
	}
	catch {} # Nothing answers yet.
	# Also after an answer of another program, or the loop would spin.
	Start-Sleep -Milliseconds 500
} while ((Get-Date) -lt $until)
throw "the Hub did not answer within 30 seconds: see $env:USERPROFILE\.rigor\hub\hub.log"
