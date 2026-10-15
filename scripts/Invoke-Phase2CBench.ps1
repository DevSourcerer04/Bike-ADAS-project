param([switch]$CollectOnly)
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
if ($repoRoot -ne 'A:\adas\bike-adas-integrated') { throw 'Unexpected repository root.' }
Set-Location -LiteralPath $repoRoot
$piTarget = 'bikepi@10.119.93.159'
$piStage = '/home/bikepi/bike_adas_phase2c_review'
$knownHosts = (Join-Path $repoRoot '.git\pi_known_hosts').Replace('\', '/')
if (-not (Test-Path -LiteralPath $knownHosts)) { throw 'Verified .git/pi_known_hosts is missing; inspect SSH host identity first.' }
$sshOptions = @('-o','BatchMode=no','-o','NumberOfPasswordPrompts=1','-o','ConnectTimeout=10',
    '-o','StrictHostKeyChecking=yes','-o',"UserKnownHostsFile=$knownHosts")
$reportRoot = Join-Path $repoRoot 'outputs\raw_video_bench\transfer'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Assert-Ignored([string]$path) {
    & git check-ignore -q --no-index -- $path
    if ($LASTEXITCODE -ne 0) { throw "Path is not ignored: $path" }
}

function Save-Report([string]$name, $report) {
    [IO.File]::WriteAllText((Join-Path $reportRoot $name), (ConvertTo-Json -InputObject $report -Depth 50), $utf8)
}

function Invoke-PiHelper($request) {
    $json = ConvertTo-Json -InputObject $request -Depth 15 -Compress
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
    Write-Host "SSH $($request.mode): enter your password at the terminal prompt only."
    $response = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'pi_phase2c_bench.py') |
        & ssh @sshOptions $piTarget "python3 -B - $encoded"
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "SSH/helper failed (exit $code). Exact helper output: $($response -join [Environment]::NewLine)" }
    $report = ($response -join "`n") | ConvertFrom-Json
    if ($report.PSObject.Properties.Name -contains 'error') { throw $report.error }
    return $report
}

Assert-Ignored 'data/raw_bench/probe.avi'
Assert-Ignored 'outputs/raw_video_bench/transfer/preflight.json'
New-Item -ItemType Directory -Force -Path $reportRoot | Out-Null
$expected = @{}
if ([IO.File]::ReadAllText((Join-Path $repoRoot 'pi_recorder/record.sh')).Contains("`r")) {
    throw 'Candidate record.sh contains CR line endings; review it before transferring to Pi Bash.'
}
foreach ($name in @('main.py','record.sh','deploy.prototxt')) {
    $expected[$name] = (Get-FileHash -LiteralPath "pi_recorder/$name" -Algorithm SHA256).Hash.ToLowerInvariant()
}
if ($CollectOnly) {
    $result = Invoke-PiHelper @{mode='collect'}
} else {
    Write-Host 'Connect the official Raspberry Pi power supply and all four sensors. Keep the bench stationary.'
    Write-Host 'Do not start any recorder or service during this test. No installed service will be changed.'
    $confirmed = Read-Host 'Type OFFICIAL to confirm the official supply is physically connected (anything else stops)'
    if ($confirmed -cne 'OFFICIAL') { throw 'Official supply not confirmed; no SSH or capture attempted.' }
    $preflight = Invoke-PiHelper @{mode='prepare'}
    Save-Report 'preflight.json' $preflight
    $preflight.quiet | ConvertTo-Json -Depth 10 | Write-Host
    $preflight.power | ConvertTo-Json -Depth 6 | Write-Host
    $toCopy = @()
    foreach ($name in @('main.py','record.sh','deploy.prototxt')) {
        $existing = $preflight.existing_sources.PSObject.Properties[$name]
        if ($null -ne $existing) {
            if ($existing.Value.sha256 -ne $expected[$name]) { throw "Different staged $name; refusing overwrite. Ask for review." }
        } else { $toCopy += "pi_recorder/$name" }
    }
    if ($toCopy.Count -gt 0) {
        Write-Host 'SCP: transferring only main.py, record.sh and deploy.prototxt; enter the password in this terminal.'
        & scp @sshOptions -p @toCopy "${piTarget}:$piStage/"
        if ($LASTEXITCODE -ne 0) { throw 'Candidate transfer failed; no capture started.' }
    }
    Write-Host 'Starting the isolated 60-second capture. Allow roughly 65-80 seconds for startup/shutdown.'
    Write-Host 'Source hashes, service/process status and power will be checked again before devices are opened.'
    $result = Invoke-PiHelper @{mode='bench'; expected=$expected; official_psu=$true}
}
Save-Report 'remote_before_copy.json' $result
$runId = [string]$result.run_id
if ($runId -notmatch '^\d{8}_\d{6}_\d{6}$') { throw 'Invalid remote run ID.' }
$runDir = Join-Path $repoRoot "data\raw_bench\$runId"
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$toCopy = @()
foreach ($entry in $result.files) {
    $name = [string]$entry.name
    if ($name -notmatch ('^' + [regex]::Escape($runId) + '_(run_info\.json|camera\.jsonl|rplidar\.jsonl|tfmini\.jsonl|mpu6050\.jsonl|annotated\.avi|raw\.avi|sha256\.txt)$') -and
        $name -notin @('bench_evidence.json','bench_console.log')) { throw "Unexpected artifact: $name" }
    $local = Join-Path $runDir $name
    Assert-Ignored $local
    if (Test-Path -LiteralPath $local) {
        if ((Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256) {
            throw "Existing local artifact differs; refusing overwrite: $name"
        }
    } else { $toCopy += "${piTarget}:$piStage/$name" }
}
if ($toCopy.Count -gt 0) {
    Write-Host 'SCP: copying the original bench artifacts and diagnostics to ignored data/. Enter password in terminal.'
    & scp @sshOptions -p @toCopy "$runDir/"
    if ($LASTEXITCODE -ne 0) { throw 'Copy-back interrupted; rerun this helper with -CollectOnly to resume without recording again.' }
}
foreach ($entry in $result.files) {
    $local = Join-Path $runDir ([string]$entry.name)
    if ((Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256 -or
        (Get-Item -LiteralPath $local).Length -ne $entry.bytes) { throw "Copy hash/size mismatch: $local" }
}
$after = Invoke-PiHelper @{mode='collect'}
Save-Report 'remote_after_copy.json' $after
if ((ConvertTo-Json -InputObject $result -Depth 30 -Compress) -ne (ConvertTo-Json -InputObject $after -Depth 30 -Compress)) {
    throw 'Remote artifacts changed during transfer; preserve them for review.'
}
Write-Host "Preserved local bench: $runDir"
if (@($result.missing_artifacts).Count -gt 0) {
    throw "Bench incomplete; diagnostics preserved. Missing: $($result.missing_artifacts -join ', ')"
}
& python -B scripts/Inspect-RawVideoBench.py --run-dir $runDir --pi-hashes "$runDir/${runId}_sha256.txt"
$inspectionCode = $LASTEXITCODE
& git status --short --branch --untracked-files=all
if ($inspectionCode -ne 0) { throw "Inspection failed (exit $inspectionCode); tell Codex the bench files are ready for diagnosis." }
Write-Host 'Machine inspection finished. Tell Codex the bench finished so it can review visuals/power and decide whether to commit.'
Write-Host 'Nothing was staged, committed, deployed to the installed recorder, or pushed.'
