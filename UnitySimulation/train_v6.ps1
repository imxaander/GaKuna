param([int]$Seed = 41209, [string]$Environment = "$HOME/miniconda3/envs/mlagents", [int]$Port = 5650, [switch]$Smoke)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $env:Path = "$Environment;$Environment/Library/bin;$Environment/Scripts;$env:Path"
    $env:OMP_NUM_THREADS = '1'
    $env:MKL_NUM_THREADS = '1'
    $env:PYTHONUNBUFFERED = '1'
    $run = "v6-timing-$Seed"
    $config = 'ppo-v6.yaml'
    if ($Smoke) {
        $run = "v6-smoke-$Seed"
        $config = "Builds/$run.yaml"
    }
    $assembly = Get-Item Builds/V6/SignV6_Data/Managed/Assembly-CSharp.dll
    if ($assembly.LastWriteTimeUtc -lt (Get-Item Assets/Scripts/SignAgent.cs).LastWriteTimeUtc) {
        throw "Rebuild the V6 sign player first"
    }
    if ((Test-Path "results/$run") -or (!$Smoke -and (Test-Path "Artifacts/V6-$Seed.onnx"))) {
        throw "Use a fresh seed to preserve $run"
    }
    New-Item -ItemType Directory -Path Logs -Force | Out-Null
    if ($Smoke) {
        (Get-Content ppo-v6.yaml -Raw).Replace('max_steps: 20000','max_steps: 1024') | Set-Content $config -Encoding ascii
    }
    & "$Environment/python.exe" generate_v6.py
    if ($LASTEXITCODE) { throw "Training bank generation failed" }
    $bank = (Resolve-Path Builds/sign-v6.json).Path
    $arguments = @($config,'--env','Builds/V6/SignV6.exe','--no-graphics',
        '--time-scale','30','--torch-device','cpu','--run-id',$run,'--seed',$Seed,
        '--base-port',$Port,'--env-args','--sign-bank',('"' + $bank + '"'))
    $job = Start-Process -FilePath "$Environment/Scripts/mlagents-learn.exe" -ArgumentList $arguments -WindowStyle Hidden -PassThru -Wait -RedirectStandardOutput "Logs/$run.log" -RedirectStandardError "Logs/$run.err"
    if ($job.ExitCode -ne 0 -or !(Test-Path "results/$run/SignV6.onnx")) {
        throw "Check Logs/$run.log and .err before exporting"
    }
    & "$Environment/python.exe" check_v6.py "results/$run/SignV6.onnx"
    if ($LASTEXITCODE) { throw "Invalid V6 export" }
    if (!$Smoke) { Copy-Item "results/$run/SignV6.onnx" "Artifacts/V6-$Seed.onnx" }
} finally {
    Pop-Location
}
