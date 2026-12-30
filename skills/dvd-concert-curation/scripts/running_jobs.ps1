# Print the running ffmpeg, makemkvcon and mkvmerge processes as JSON. preflight.py runs it.
$ErrorActionPreference = 'Stop'
@(Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(ffmpeg|makemkvcon|mkvmerge)' } | Select-Object ProcessId, Name, CommandLine) | ConvertTo-Json -Compress
