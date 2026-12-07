$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

# The upload audit is now chained after the 21:00 pull inside the drama
# collector. Remove independent audit tasks so they cannot run before the pull
# or duplicate the final inspection.
$legacyTasks = @(
  'Star upload audit 09',
  'Star upload audit 12',
  'Star upload audit 15',
  'Star upload audit 18',
  'Star upload audit final'
)
$removed = @()
foreach ($name in $legacyTasks) {
  $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
  if ($task) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    $removed += $name
  }
}

if ($removed.Count -eq 0) {
  Write-Host 'No legacy standalone upload-audit tasks found.'
} else {
  Write-Host ('Removed legacy upload-audit tasks: ' + ($removed -join ', '))
}
Write-Host 'The final upload audit now runs after the 21:00 pull from the drama collector.'
