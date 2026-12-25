param(
    [switch]$DemoGroup,
    [ValidateRange(1, 65535)][int]$Port = 8080,
    [ValidateRange(1, 65535)][int]$AgentPort = 8000
)
$ErrorActionPreference = 'Stop'
$relayPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
$relayRequirements = Join-Path $PSScriptRoot 'agent/requirements.txt'
$relayStamp = Join-Path $PSScriptRoot '.venv/requirements.sha256'
if (-not (Test-Path -LiteralPath $relayPython)) {
    python -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
$relayHash = (Get-FileHash -LiteralPath $relayRequirements -Algorithm SHA256).Hash
if (-not (Test-Path -LiteralPath $relayStamp) -or (Get-Content -Raw -LiteralPath $relayStamp).Trim() -ne $relayHash) {
    & $relayPython -m pip install -r $relayRequirements
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Set-Content -LiteralPath $relayStamp -Value $relayHash
}
$relayPom = Join-Path $PSScriptRoot 'backend/pom.xml'
mvn -B -q -f $relayPom package
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$relayArgs = @('--port', $Port, '--agent-port', $AgentPort)
if ($DemoGroup) { $relayArgs += '--demo-group' }
& $relayPython (Join-Path $PSScriptRoot 'scripts/local.py') @relayArgs
exit $LASTEXITCODE
