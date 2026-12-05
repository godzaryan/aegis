param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8000,
    [string]$DataDir = "D:\Projects\FinalYearProject\local_data\aegis"
)

if ($BindHost -notin @("127.0.0.1", "localhost", "::1")) {
    throw "Refusing non-loopback BindHost '$BindHost'. Only 127.0.0.1/localhost allowed."
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot
$env:AEGIS_HOST = $BindHost
$env:AEGIS_PORT = "$Port"
$env:AEGIS_DATA_DIR = $DataDir

& ".\.venv\Scripts\python.exe" -m uvicorn aegis.api.app:app --host $BindHost --port $Port
