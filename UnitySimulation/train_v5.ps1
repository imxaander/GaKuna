param([int]$Seed = 41209, [string]$Environment = "$HOME/miniconda3/envs/mlagents", [int]$Port = 5600)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:Path = "$Environment;$Environment/Library/bin;$Environment/Scripts;$env:Path"
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:PYTHONUNBUFFERED = '1'
$run = "v5-masked-$Seed"
$assembly = (Resolve-Path Builds/V3/SignV3_Data/Managed/Assembly-CSharp.dll).Path
$bytes = [IO.File]::ReadAllBytes($assembly)
$marker = "--sign-bank".ToCharArray() -join [char]0
if (![Text.Encoding]::UTF8.GetString($bytes).Contains($marker) -or
    (Get-Item $assembly).LastWriteTimeUtc -lt (Get-Item Assets/Scripts/SignAgent.cs).LastWriteTimeUtc) {
    throw "Rebuild the sign training player in Unity first"
}
if ((Test-Path "results/$run") -or (Test-Path "Artifacts/V5-$Seed.onnx")) {
    throw "Use a fresh seed to preserve $run"
}
New-Item -ItemType Directory -Path Logs -Force | Out-Null
& "$Environment/python.exe" generate_v5.py
if ($LASTEXITCODE) { throw "Training bank generation failed" }
$bank = (Resolve-Path Builds/sign-v5.json).Path
$arguments = @('ppo-v5.yaml','--env','Builds/V3/SignV3.exe','--no-graphics',
    '--time-scale','30','--torch-device','cpu','--run-id',$run,'--seed',$Seed,
    '--base-port',$Port,'--env-args','--sign-bank',('"' + $bank + '"'))
$job = Start-Process -FilePath "$Environment/Scripts/mlagents-learn.exe" -ArgumentList $arguments -WindowStyle Hidden -PassThru -Wait -RedirectStandardOutput "Logs/$run.log" -RedirectStandardError "Logs/$run.err"
if ($job.ExitCode -ne 0 -or !(Select-String -Path "Logs/$run.log" -SimpleMatch 'Step: 20000.')) {
    throw "Check Logs/$run.log and .err before exporting"
}
Copy-Item "results/$run/SignV3.onnx" "Artifacts/V5-$Seed.onnx"
if (Test-Path "Artifacts/V4-$Seed.onnx") {
    & "$Environment/python.exe" evaluate_v5.py $Seed
    if ($LASTEXITCODE) { throw "Evaluation failed" }
} else {
    Write-Output "Exported V5. A paired comparison requires Artifacts/V4-$Seed.onnx."
}
