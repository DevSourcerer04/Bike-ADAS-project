param([string]$TransactionId = '', [switch]$CollectOnly, [switch]$Rollback, [switch]$InspectOnly,
      [switch]$TestInstalledOnly, [switch]$PersonRestartTest, [string]$InspectionReport = '',
      [ValidatePattern('^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$')]
      [string]$PiHost = '10.119.93.159')
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
if ($repoRoot -ne 'A:\adas\bike-adas-integrated') { throw 'Unexpected repository root.' }
Set-Location -LiteralPath $repoRoot
if (@($CollectOnly,$Rollback,$InspectOnly,$TestInstalledOnly,$PersonRestartTest | Where-Object { $_ }).Count -gt 1) { throw 'Choose only one operation mode.' }
if ($PersonRestartTest) { $TestInstalledOnly = $true }
if (($CollectOnly -or $Rollback -or $InspectOnly) -and -not $TransactionId) { throw 'Provide -TransactionId from the initial deployment.' }
if (-not $TransactionId) { $TransactionId = (Get-Date).ToUniversalTime().ToString('yyyyMMdd_HHmmss_ffffff') }
if ($TransactionId -notmatch '^\d{8}_\d{6}_\d{6}$') { throw 'Invalid transaction ID.' }
$piTarget = "bikepi@$PiHost"
$piRoot = "/home/bikepi/bike_adas_phase2d/$TransactionId"
$knownHosts = (Join-Path $repoRoot '.git\pi_known_hosts').Replace('\','/')
if (-not (Test-Path -LiteralPath $knownHosts)) { throw 'Verified known-hosts file is missing; inspect host identity first.' }
$sshOptions = @('-o','BatchMode=no','-o','NumberOfPasswordPrompts=1','-o','ConnectTimeout=10',
    '-o','HostKeyAlias=10.119.93.159',
    '-o','StrictHostKeyChecking=yes','-o',"UserKnownHostsFile=$knownHosts")
$transferDir = Join-Path $repoRoot "outputs\phase2d_deploy\$TransactionId"
$utf8 = New-Object System.Text.UTF8Encoding($false)
if ($InspectOnly) {
    $inspectionId = (Get-Date).ToUniversalTime().ToString('yyyyMMdd_HHmmss_ffffff')
    $inspectionDir = Join-Path $transferDir "inspection_$inspectionId"
    $snapshotPath = Join-Path $inspectionDir 'snapshot.json'
    & git check-ignore -q --no-index -- $snapshotPath
    if ($LASTEXITCODE -ne 0) { throw 'Inspection output must be ignored.' }
    if (Test-Path -LiteralPath $inspectionDir) { throw 'Inspection destination exists; refusing overwrite.' }
    New-Item -ItemType Directory -Path $inspectionDir | Out-Null
    Write-Host 'READ-ONLY INSPECTION: no staging, lock, backup, deployment, rollback or capture on the Pi.'
    Write-Host 'Enter your SSH password at the native terminal prompt only.'
    $response = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'Inspect-Phase2DBaseline.py') |
        & ssh @sshOptions $piTarget "python3 -B - --remote $TransactionId"
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "Read-only SSH inspection failed (exit $code). Output: $($response -join [Environment]::NewLine)" }
    [IO.File]::WriteAllText($snapshotPath, ($response -join "`n"), $utf8)
    & python -B scripts/Inspect-Phase2DBaseline.py --report $snapshotPath
    if ($LASTEXITCODE -ne 0) { throw "Local comparison failed. Preserve snapshot at $snapshotPath" }
    Write-Host "Tell Codex the read-only inspection finished. Evidence: $inspectionDir"
    return
}
function Assert-Ignored([string]$path) {
    & git check-ignore -q --no-index -- $path
    if ($LASTEXITCODE -ne 0) { throw "Not ignored: $path" }
}
function Save-Report([string]$name, $report) {
    [IO.File]::WriteAllText((Join-Path $transferDir $name), (ConvertTo-Json -InputObject $report -Depth 60), $utf8)
}
function Invoke-PiHelper($request) {
    $json = ConvertTo-Json -InputObject $request -Depth 15 -Compress
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
    Write-Host "SSH $($request.mode): enter your password at the terminal prompt only."
    $response = & ssh @sshOptions $piTarget "python3 -B $piRoot/candidate/pi_phase2d_deploy.py $encoded"
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "SSH/helper failed (exit $code). Output: $($response -join [Environment]::NewLine). Transaction: $TransactionId" }
    $report = ($response -join "`n") | ConvertFrom-Json
    if ($report.PSObject.Properties.Name -contains 'error') { throw $report.error }
    return $report
}
Assert-Ignored "outputs/phase2d_deploy/$TransactionId/report.json"
Assert-Ignored "data/installed_bench/$TransactionId/bench_evidence.json"
New-Item -ItemType Directory -Force -Path $transferDir | Out-Null
Write-Host "TRANSACTION_ID=$TransactionId"
Write-Host "Backup and candidate directory: $piRoot"
if ($Rollback) {
    $result = Invoke-PiHelper @{mode='rollback'; transaction_id=$TransactionId}
    Save-Report 'rollback.json' $result
    $result | ConvertTo-Json -Depth 20 | Write-Host
    Write-Host 'Restored the two original source files. Units, models and recordings were not modified. No service was started.'
    return
}
if ($CollectOnly) {
    $result = Invoke-PiHelper @{mode='collect'; transaction_id=$TransactionId}
} else {
    if ($TestInstalledOnly) {
        Write-Host 'TEST ONLY: verify reviewed installed files and run existing record.sh. No deployment or source replacement.'
    } else {
        Write-Host 'This updates only installed main.py and record.sh after verified backups, then records for 60 seconds.'
    }
    Write-Host 'Connect the official Raspberry Pi supply and all sensors. Keep the bike stationary. Do not start another recorder.'
    if ($PersonRestartTest) {
        Write-Host 'PERSON/REOPEN TEST: two consecutive 30-second captures, each followed by shutdown observation.'
        Write-Host 'Aim the USB camera at a well-lit person, with head/torso/legs visible; avoid the ceiling/lamp view.'
        Write-Host 'Keep that person clearly in view for BOTH captures. Set the camera before continuing.'
        Write-Host "Optional live view during each capture: http://${PiHost}:8000/"
        $confirmed = Read-Host 'Type PERSON-STATIONARY-OFFICIAL to confirm person positioning, stationary setup and official supply'
        if ($confirmed -cne 'PERSON-STATIONARY-OFFICIAL') { throw 'Person test conditions not confirmed; no SSH attempted.' }
    } else {
        $confirmed = Read-Host 'Type STATIONARY-OFFICIAL to confirm these physical conditions (anything else stops)'
        if ($confirmed -cne 'STATIONARY-OFFICIAL') { throw 'Physical test conditions not confirmed; no SSH attempted.' }
    }
    if (-not $TestInstalledOnly -and [IO.File]::ReadAllText((Join-Path $repoRoot 'pi_recorder/record.sh')).Contains("`r")) {
        throw 'record.sh contains CR line endings; review before staging to Linux.'
    }
    $expected = @{}
    if ($TestInstalledOnly) {
        if (-not $InspectionReport) {
            $InspectionReport = 'outputs/phase2d_deploy/20261015_231739_052590/inspection_20261015_232844_682500/snapshot.json'
        }
        $snapshotPath = [IO.Path]::GetFullPath((Join-Path $repoRoot $InspectionReport))
        if (-not $snapshotPath.StartsWith((Join-Path $repoRoot 'outputs') + '\', [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Reviewed inspection must be under repository outputs/.'
        }
        $snapshot = Get-Content -Raw -LiteralPath $snapshotPath | ConvertFrom-Json
        $sourcePaths = @('main.py','record.sh','run_recording.py','deploy.prototxt','bike-adas.service','RUNNER_README.md','install-service.sh')
        $pathMapping = @{}
        foreach ($name in $sourcePaths) { $pathMapping["/home/bikepi/bike_adas/$name"] = "pi_recorder/$name" }
        $pathMapping['/etc/systemd/system/bike-adas.service'] = 'pi_recorder/systemd/bike-adas.service'
        foreach ($remote in $pathMapping.Keys) {
            $entry = $snapshot.files.PSObject.Properties[$remote].Value
            if (-not $entry.exists -or -not $entry.stable_during_read) { throw "Missing/unstable reviewed file: $remote" }
            $bytes = [Convert]::FromBase64String([string]$entry.base64)
            $algorithm = [Security.Cryptography.SHA256]::Create()
            try { $actual = ([BitConverter]::ToString($algorithm.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
            finally { $algorithm.Dispose() }
            $localHash = (Get-FileHash -LiteralPath $pathMapping[$remote] -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($bytes.Length -ne $entry.bytes -or $actual -ne $entry.sha256 -or $actual -ne $localHash) {
                throw "Reviewed snapshot/byte hash/local reviewed file mismatch: $remote"
            }
            $expected[$remote] = $actual
        }
    } else {
        foreach ($name in @('main.py','record.sh')) {
            $expected[$name] = (Get-FileHash -LiteralPath "pi_recorder/$name" -Algorithm SHA256).Hash.ToLowerInvariant()
        }
    }
    # All paths below are fixed or validated timestamp IDs; no installed file is touched here.
    $stageCommand = "test ! -L /home/bikepi/bike_adas_phase2d && mkdir -p -m 700 /home/bikepi/bike_adas_phase2d && test ! -e $piRoot && mkdir -m 700 $piRoot && mkdir -m 700 $piRoot/candidate"
    & ssh @sshOptions $piTarget $stageCommand
    if ($LASTEXITCODE -ne 0) { throw 'Fresh transaction creation failed; no installed sources were changed.' }
    if ($TestInstalledOnly) {
        & scp @sshOptions -p scripts/pi_phase2d_deploy.py scripts/pi_phase2c_bench.py "${piTarget}:$piRoot/candidate/"
    } else {
        & scp @sshOptions -p pi_recorder/main.py pi_recorder/record.sh scripts/pi_phase2d_deploy.py scripts/pi_phase2c_bench.py "${piTarget}:$piRoot/candidate/"
    }
    if ($LASTEXITCODE -ne 0) { throw 'Staging failed; no deployment was started.' }
    if ($TestInstalledOnly) {
        if ($PersonRestartTest) { Write-Host 'Verifying installed source/unit, then running two stationary 30-second captures without changing source.' }
        else { Write-Host 'Verifying installed source/unit against the reviewed inspection, then running a stationary 60-second test without changing source.' }
        $mode = 'test_installed'
        if ($PersonRestartTest) { $mode = 'person_restart' }
    } else {
        Write-Host 'Backing up/hashing source, unit and existing model; then updating two files and running the stationary 60-second test.'
        $mode = 'deploy_test'
    }
    Write-Host 'Allow startup/shutdown, hashing and transfer time. The service will not be started, stopped, enabled or edited.'
    $result = Invoke-PiHelper @{mode=$mode; transaction_id=$TransactionId; expected=$expected; official_stationary=$true; person_in_view=[bool]$PersonRestartTest}
}
Save-Report 'remote_before_copy.json' $result
$runId = [string]$result.run_id
if ($runId -and $runId -notmatch '^\d{8}_\d{6}_\d{6}$') { throw 'Invalid returned run ID.' }
$localRelative = "data/installed_bench/$runId"
if (-not $runId) { $localRelative = "data/deployment_evidence/$TransactionId" }
if ($result.mode -eq 'person_restart') { $localRelative = "data/person_restart/$TransactionId" }
$runDir = Join-Path $repoRoot $localRelative
$copyGroups = @{}
foreach ($entry in $result.files) {
    $relative = [string]$entry.local_relative
    if ($relative -notmatch '^((backup|\d{8}_\d{6}_\d{6}|first_diagnostics|reopen_diagnostics)/)?[A-Za-z0-9_.-]+$') { throw "Unexpected local artifact: $relative" }
    $remote = [string]$entry.path
    if ($remote -notmatch '^/home/bikepi/[A-Za-z0-9_./-]+$' -or $remote.Contains('..')) { throw 'Unexpected remote artifact path.' }
    $local = Join-Path $runDir $relative
    Assert-Ignored $local
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $local) | Out-Null
    if (Test-Path -LiteralPath $local) {
        if ((Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256) {
            throw "Existing copy differs; refusing overwrite: $local"
        }
    } else {
        $destination = Split-Path -Parent $local
        if (-not $copyGroups.ContainsKey($destination)) { $copyGroups[$destination] = @() }
        $copyGroups[$destination] += "${piTarget}:$remote"
    }
}
foreach ($destination in ($copyGroups.Keys | Sort-Object)) {
    Write-Host "SCP: selected files to $destination (terminal password prompt)."
    $sources = $copyGroups[$destination]
    & scp @sshOptions -p @sources "$destination/"
    if ($LASTEXITCODE -ne 0) { throw "Copy interrupted; resume with -CollectOnly -TransactionId $TransactionId" }
}
foreach ($entry in $result.files) {
    $local = Join-Path $runDir ([string]$entry.local_relative)
    if ((Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256 -or
        (Get-Item -LiteralPath $local).Length -ne $entry.bytes) { throw "Copy hash/size mismatch: $local" }
}
$after = Invoke-PiHelper @{mode='collect'; transaction_id=$TransactionId}
Save-Report 'remote_after_copy.json' $after
if ((ConvertTo-Json -InputObject $result -Depth 50 -Compress) -ne (ConvertTo-Json -InputObject $after -Depth 50 -Compress)) {
    throw 'Remote evidence changed during transfer; preserve for review.'
}
Write-Host "Preserved local evidence: $runDir"
if ($result.mode -eq 'person_restart') {
    & python -B scripts/Inspect-PersonRestartTest.py --sequence-dir $runDir
    if ($LASTEXITCODE -ne 0) { throw 'Sequence checks incomplete/failed; preserve files and tell Codex the exact result. No source was deployed.' }
    Write-Host 'Sequence machine checks finished. Tell Codex person/reopen test finished for actual box/label/raw visual review and USB findings.'
    return
}
if ($result.mode -eq 'test_only') { Write-Host 'No installed source was changed; rollback is not applicable to this test.' }
else { Write-Host "Rollback: .\scripts\Invoke-Phase2DDeploy.ps1 -Rollback -TransactionId $TransactionId" }
if (-not $runId -or @($result.missing_artifacts).Count -gt 0) {
    throw "Installed test incomplete. Review $transferDir and $runDir. Test-only mode never deploys or changes installed source."
}
& python -B scripts/Inspect-RawVideoBench.py --run-dir $runDir --pi-hashes "$runDir/${runId}_sha256.txt"
$inspectCode = $LASTEXITCODE
& git status --short --branch --untracked-files=all
if ($inspectCode -ne 0) {
    if ($result.mode -eq 'test_only') { throw 'Installed-path comparison failed. Preserve evidence for review; installed source was unchanged and rollback is inapplicable. Do not begin a normal run.' }
    throw 'Installed-path comparison failed. Preserve files and use rollback if needed; do not begin a normal run.'
}
Write-Host 'Machine comparison passed. Tell Codex Phase 2D finished for visual review, USB-event comparison and final reporting.'
Write-Host 'No 10-minute run, bike ride, Git commit or push was performed.'
