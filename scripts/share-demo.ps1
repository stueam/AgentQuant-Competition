param(
    [int]$Port = 8000,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$runtime = Join-Path $projectRoot '.agentquant'
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$cloudflared = Join-Path $runtime 'tools\cloudflared.exe'

if (!(Test-Path -LiteralPath $python)) {
    throw 'Run uv sync --locked before sharing the demo.'
}
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use. Choose another with -Port."
}
New-Item -ItemType Directory -Path (Split-Path -Parent $cloudflared) -Force | Out-Null
if (!(Test-Path -LiteralPath $cloudflared)) {
    Invoke-WebRequest -Uri 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' -OutFile $cloudflared
}
if (!$SkipBuild) {
    & npm.cmd --prefix apps/web run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
}

$server = Start-Process -FilePath $python -ArgumentList @('-m', 'uvicorn', 'agentquant.web:app', '--host', '127.0.0.1', '--port', $Port) -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtime 'share-server.log') -RedirectStandardError (Join-Path $runtime 'share-server.err.log') -PassThru
$worker = Start-Process -FilePath $python -ArgumentList @('-m', 'agentquant.worker') -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtime 'share-worker.log') -RedirectStandardError (Join-Path $runtime 'share-worker.err.log') -PassThru

$healthy = $false
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/" -UseBasicParsing -TimeoutSec 2
        if ($response.StatusCode -eq 200) { $healthy = $true; break }
    } catch { Start-Sleep -Seconds 1 }
}
if (!$healthy) { throw 'Demo did not start. See .agentquant/share-server.err.log.' }

$tunnelLog = Join-Path $runtime 'share-tunnel.err.log'
$tunnel = Start-Process -FilePath $cloudflared -ArgumentList @('tunnel', '--url', "http://127.0.0.1:$Port", '--protocol', 'http2', '--no-autoupdate') -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtime 'share-tunnel.log') -RedirectStandardError $tunnelLog -PassThru
@{ server = $server.Id; worker = $worker.Id; tunnel = $tunnel.Id; port = $Port } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $runtime 'share-processes.json')

for ($attempt = 0; $attempt -lt 60; $attempt++) {
    $log = Get-Content -LiteralPath $tunnelLog -Raw -ErrorAction SilentlyContinue
    if ($log -match 'https://[a-z0-9-]+\.trycloudflare\.com') {
        $publicUrl = $Matches[0]
        Set-Content -LiteralPath (Join-Path $runtime 'share-url.txt') -Value $publicUrl
        Write-Output "Demo link: $publicUrl"
        Write-Output 'Keep this computer online. Restarting the tunnel generates a new link.'
        return
    }
    Start-Sleep -Seconds 1
}
throw 'Cloudflare did not return a URL. See .agentquant/share-tunnel.err.log.'
