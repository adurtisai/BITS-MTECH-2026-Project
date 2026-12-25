$ErrorActionPreference='Stop'
$astroState=Join-Path $PSScriptRoot 'data\api-process.json'
if(!(Test-Path -LiteralPath $astroState)){Write-Host 'No ASTRO process record.';return}
$astroSaved=Get-Content -LiteralPath $astroState -Raw|ConvertFrom-Json
$astroProcess=Get-CimInstance Win32_Process -Filter "ProcessId=$($astroSaved.pid)" -ErrorAction SilentlyContinue
if($astroProcess) {
    if($astroSaved.root -ne $PSScriptRoot -or $astroProcess.CommandLine -notlike '*uvicorn*api.main:app*' -or $astroProcess.ExecutablePath -ne $astroSaved.python){throw 'Process identity did not match ASTRO; nothing was stopped.'}
    $astroChildren=Get-CimInstance Win32_Process -Filter "ParentProcessId=$($astroSaved.pid)"
    foreach($astroChild in $astroChildren){
        if($astroChild.CommandLine -like '*uvicorn*api.main:app*' -and $astroChild.CommandLine -like "*$($astroSaved.python)*") {Stop-Process -Id $astroChild.ProcessId -ErrorAction SilentlyContinue}
    }
    Stop-Process -Id $astroSaved.pid
    Write-Host 'Stopped ASTRO portal.'
}
Remove-Item -LiteralPath $astroState
