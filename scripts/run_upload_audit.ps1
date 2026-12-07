param(
  [Parameter(Mandatory = $true)][ValidateSet('09:00','15:00','21:00')][string]$Slot,
  [switch]$Final
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$logDir = Join-Path $root 'logs'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$python = 'C:\Users\admin\AppData\Local\Python\pythoncore-3.14-64\python.exe'
$arguments = @('-u', (Join-Path $root 'scripts\upload_audit_collect.py'), '--slot', $Slot)
if ($Final) { $arguments += '--final' }
& $python @arguments *>> (Join-Path $logDir 'upload-audit.log')
$auditExit = $LASTEXITCODE
& $python -u (Join-Path $root 'scripts\upload_audit_runtime.py') *>> (Join-Path $logDir 'upload-audit.log')
$runtimeExit = $LASTEXITCODE
if ($auditExit -ne 0) { exit $auditExit }
exit $runtimeExit
