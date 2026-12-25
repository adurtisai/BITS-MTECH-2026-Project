param([switch]$Build,[switch]$Regenerate,[switch]$RestartApi,[switch]$NoBrowser)
$ErrorActionPreference='Stop'
$astroRoot=$PSScriptRoot
$astroPython=Join-Path $astroRoot '.venv\Scripts\python.exe'
$runtimeRoot=Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies'
if(!(Test-Path -LiteralPath $astroPython)) {
    $basePython=(Get-Command python -ErrorAction SilentlyContinue).Source
    if(!$basePython){$basePython=Join-Path $runtimeRoot 'python\python.exe'}
    & $basePython -m venv (Join-Path $astroRoot '.venv')
    if($LASTEXITCODE -ne 0){throw 'Python 3.12 is required.'}
    & $astroPython -m pip install -r (Join-Path $astroRoot 'requirements.lock.txt')
    if($LASTEXITCODE -ne 0){throw 'Python dependency installation failed.'}
}
Push-Location $astroRoot
try {
    & $astroPython -m database.bootstrap
    if($LASTEXITCODE -ne 0){throw 'PostgreSQL initialization failed; check .env and the PostgreSQL service.'}
    if($Regenerate -or !(Test-Path 'data\manifest.json')) {
        & $astroPython -m data_foundation.generate
        if($LASTEXITCODE -ne 0){throw 'Reference data generation failed.'}
        & $astroPython -m tools.refine_data
    }
    if($Build -or !(Test-Path 'portal\dist\index.html')) {
        $astroNode=(Get-Command node -ErrorAction SilentlyContinue).Source
        if(!$astroNode){$astroNode=Join-Path $runtimeRoot 'node\bin\node.exe'}
        if(!(Test-Path 'portal\node_modules\typescript\bin\tsc')){throw 'Install portal dependencies with npm install in portal, then run start.ps1 -Build.'}
        & $astroNode 'portal\node_modules\typescript\bin\tsc' --noEmit -p 'portal\tsconfig.json'
        if($LASTEXITCODE -ne 0){throw 'TypeScript check failed.'}
        Push-Location portal
        try {& $astroNode 'node_modules\vite\bin\vite.js' build} finally {Pop-Location}
        if($LASTEXITCODE -ne 0){throw 'Portal build failed.'}
    }
    if($RestartApi){& (Join-Path $astroRoot 'stop.ps1')}
    $astroHealth=$null
    try {$astroHealth=Invoke-RestMethod 'http://127.0.0.1:8015/api/health' -TimeoutSec 3} catch {}
    if($astroHealth -and $astroHealth.api_contract_version -eq 1 -and $astroHealth.database -eq 'ASTRO') {
        Write-Host 'ASTRO is already running at http://127.0.0.1:8015'
    } else {
        $listener=Get-NetTCPConnection -LocalPort 8015 -State Listen -ErrorAction SilentlyContinue
        if($listener){throw 'Port 8015 is occupied by another process. It was not stopped.'}
        $astroProc=Start-Process -FilePath $astroPython -ArgumentList '-m','uvicorn','api.main:app','--host','127.0.0.1','--port','8015' -WorkingDirectory $astroRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $astroRoot 'data\api.log') -RedirectStandardError (Join-Path $astroRoot 'data\api-error.log') -PassThru
        @{pid=$astroProc.Id;root=$astroRoot;python=$astroPython}|ConvertTo-Json|Set-Content 'data\api-process.json' -Encoding UTF8
        $ready=$false
        for($attempt=0;$attempt -lt 40;$attempt++) {
            Start-Sleep -Milliseconds 500
            try {$h=Invoke-RestMethod 'http://127.0.0.1:8015/api/health' -TimeoutSec 2;if($h.database -eq 'ASTRO'){$ready=$true;break}} catch {}
            if($astroProc.HasExited){break}
        }
        if(!$ready){throw 'ASTRO did not start. Inspect data\api-error.log.'}
        Write-Host 'ASTRO deployed at http://127.0.0.1:8015'
    }
    if(!$NoBrowser){Start-Process 'http://127.0.0.1:8015'}
} finally {Pop-Location}
