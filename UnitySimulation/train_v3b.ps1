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
    $run = "v3-balanced-$seed"
    if (Test-Path "results/$run") { throw "Preserving existing results/$run" }
    if (Test-Path "Artifacts/V3B-$seed.onnx") { throw "Preserving archived checkpoint for $seed. Train in a fresh output directory." }
}
foreach ($seed in 41209..41211) {
    $run = "v3-balanced-$seed"
    $port = 5390 + ($seed - 41209) * 10
    $argsList = @('ppo-v3.yaml','--env','Builds/V3/SignV3.exe','--no-graphics',
        '--time-scale','30','--torch-device','cpu','--run-id',$run,'--seed',$seed,'--base-port',$port,'--env-args','--balanced')
    $jobs += Start-Process -FilePath "$Environment/Scripts/mlagents-learn.exe" -ArgumentList $argsList -WindowStyle Hidden -PassThru -RedirectStandardOutput "Logs/$run.log" -RedirectStandardError "Logs/$run.err"
}
foreach ($job in $jobs) { $job.WaitForExit() }
foreach ($seed in 41209..41211) {
    if (!(Select-String -Path "Logs/v3-balanced-$seed.log" -SimpleMatch 'Step: 20000.')) {
        throw "Check Logs/v3-$seed.log and .err before exporting"
    }
    Copy-Item "results/v3-balanced-$seed/SignV3.onnx" "Artifacts/V3B-$seed.onnx"
}
& "$Environment/python.exe" evaluate_v3.py --balanced
