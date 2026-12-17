param([string]$Environment = "$HOME/miniconda3/envs/mlagents")
$ErrorActionPreference = 'Stop'
$env:Path = "$Environment;$Environment/Library/bin;$Environment/Scripts;$env:Path"
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:PYTHONUNBUFFERED = '1'
Set-Location $PSScriptRoot
$jobs = @()
New-Item -ItemType Directory -Path "Logs" -Force | Out-Null
foreach ($seed in 41209..41211) {
    $run = "v2-$seed"
    if (Test-Path "results/$run") { throw "Preserving existing results/$run" }
    if (Test-Path "Artifacts/V2-$seed.onnx") { throw "Preserving archived checkpoint for $seed. Train in a fresh output directory." }
}
foreach ($seed in 41209..41211) {
    $run = "v2-$seed"
    $port = 5090 + ($seed - 41209) * 10
    $argsList = @('ppo-v2.yaml','--env','Builds/V2/GaKunaV2.exe','--no-graphics',
        '--time-scale','30','--torch-device','cpu','--run-id',$run,'--seed',$seed,'--base-port',$port)
    $jobs += Start-Process -FilePath "$Environment/Scripts/mlagents-learn.exe" -ArgumentList $argsList -WindowStyle Hidden -PassThru -RedirectStandardOutput "Logs/$run.log" -RedirectStandardError "Logs/$run.err"
}
foreach ($job in $jobs) { $job.WaitForExit() }
foreach ($seed in 41209..41211) {
    if (!(Select-String -Path "Logs/v2-$seed.log" -SimpleMatch 'Step: 100000.')) {
        throw "Check Logs/v2-$seed.log and .err before exporting"
    }
    Copy-Item "results/v2-$seed/GaKunaRoutingV2.onnx" "Artifacts/V2-$seed.onnx"
}
& "$Environment/python.exe" evaluate_v2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& "$Environment/python.exe" summarize_v2.py
exit $LASTEXITCODE
