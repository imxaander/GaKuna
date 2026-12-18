param([int[]]$Seeds = @(41209,41210,41211), [string]$Environment = "$HOME/miniconda3/envs/mlagents", [int]$Port = 5670, [switch]$ExportOnly)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $env:Path = "$Environment;$Environment/Library/bin;$Environment/Scripts;$env:Path"
    $env:OMP_NUM_THREADS = '1'
    $env:MKL_NUM_THREADS = '1'
    $env:PYTHONUNBUFFERED = '1'
    $assembly = Get-Item Builds/V6/SignV6_Data/Managed/Assembly-CSharp.dll
    if ($assembly.LastWriteTimeUtc -lt (Get-Item Assets/Scripts/SignAgent.cs).LastWriteTimeUtc) {
        throw "Rebuild the V6 sign player first"
    }
    if (($Seeds | Sort-Object -Unique | Measure-Object).Count -ne $Seeds.Count) {throw "Duplicate seeds"}
    foreach ($seed in $Seeds) {
        if ((!$ExportOnly -and (Test-Path "results/v61-$seed")) -or (Test-Path "Artifacts/V61-$seed.onnx")) {throw "Existing V6.1 seed $seed"}
    }
    New-Item -ItemType Directory -Path Logs -Force | Out-Null
    if (!$ExportOnly) {
        & "$Environment/python.exe" generate_v61.py
        if ($LASTEXITCODE) {throw "Bank generation failed"}
    }
    $bank = (Resolve-Path Builds/sign-v61.json).Path
    $jobs = @{}
    foreach ($seed in $Seeds) {
        if ($ExportOnly) {break}
        $run = "v61-$seed"
        $arguments = @('ppo-v6.yaml','--env','Builds/V6/SignV6.exe','--no-graphics',
            '--time-scale','30','--torch-device','cpu','--run-id',$run,'--seed',$seed,
            '--base-port',$Port,'--env-args','--sign-bank',('"' + $bank + '"'))
        $jobs[$seed] = Start-Process -FilePath "$Environment/Scripts/mlagents-learn.exe" -ArgumentList $arguments -WindowStyle Hidden -PassThru -RedirectStandardOutput "Logs/$run.log" -RedirectStandardError "Logs/$run.err"
        $Port += 10
    }
    foreach ($seed in $Seeds) {
        if (!$ExportOnly) {
            $job = $jobs[$seed]
            $job.WaitForExit()
            if ($null -ne $job.ExitCode -and $job.ExitCode -ne 0) {throw "Trainer failed for $seed"}
        }
        $path = "results/v61-$seed/SignV6.onnx"
        $status = Get-Content "results/v61-$seed/run_logs/training_status.json" -Raw | ConvertFrom-Json
        if ($status.SignV6.final_checkpoint.steps -lt 20000 -or !(Test-Path $path)) {throw "Incomplete run for $seed"}
        $last = $status.SignV6.checkpoints[-1]
        if ($last.steps -ne $status.SignV6.final_checkpoint.steps -or (Get-FileHash $path).Hash -ne (Get-FileHash $last.file_path).Hash) {throw "Checkpoint mismatch for $seed"}
        & "$Environment/python.exe" check_v6.py $path --v61
        if ($LASTEXITCODE) {throw "Invalid export for seed $seed"}
        Copy-Item $path "Artifacts/V61-$seed.onnx"
    }
} finally {
    Pop-Location
}
