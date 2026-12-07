param(
  [Parameter(Mandatory = $true)] [string]$Profile,
  [Parameter(Mandatory = $true)] [string]$UploadDir,
  [switch]$Run,
  [switch]$VerifyLogin
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$script = Join-Path $PSScriptRoot 'direct_upload.py'
$arguments = @($script, '--profile', $Profile, '--upload-dir', $UploadDir)
if ($Run) { $arguments += '--run' }
if ($VerifyLogin) { $arguments += '--verify-login' }
& python @arguments
exit $LASTEXITCODE
