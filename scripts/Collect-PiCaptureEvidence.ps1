param()
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
if ($repoRoot -ne 'A:\adas\bike-adas-integrated') { throw 'Unexpected repository root.' }
Set-Location -LiteralPath $repoRoot
$piTarget = 'bikepi@10.119.93.159'
$knownHosts = (Join-Path $repoRoot '.git\pi_known_hosts').Replace('\', '/')
if (-not (Test-Path -LiteralPath $knownHosts)) { throw 'Expected repository-local known-hosts file is absent; inspect host identity before proceeding.' }
$sshOptions = @('-o', 'BatchMode=no', '-o', 'NumberOfPasswordPrompts=1', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=yes', '-o', "UserKnownHostsFile=$knownHosts")
$recordRoot = Join-Path $repoRoot 'outputs\pi_capture_transfer'
$helperPath = Join-Path $PSScriptRoot 'pi_capture_inventory.py'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Assert-Ignored([string]$path) {
    & git check-ignore -q --no-index -- $path
    if ($LASTEXITCODE -ne 0) { throw "Path is not ignored: $path" }
}

function Save-Json([string]$name, $value) {
    $json = ConvertTo-Json -InputObject $value -Depth 50
    [IO.File]::WriteAllText((Join-Path $recordRoot $name), $json, $utf8)
}

function Get-PiReport($request) {
    $json = ConvertTo-Json -InputObject $request -Depth 20 -Compress
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
    Write-Host 'SSH: read-only Python inventory/hash helper; enter the Pi password at the SSH prompt.'
    $response = Get-Content -Raw -LiteralPath $helperPath | & ssh @sshOptions $piTarget "python3 -B - $encoded"
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "SSH/helper failed (exit $code). Output: $response" }
    $parsed = ($response -join "`n") | ConvertFrom-Json
    if ($parsed.PSObject.Properties.Name -contains 'error') { throw $parsed.error }
    return $parsed
}

function Copy-VerifiedFile($entry, [string]$destination) {
    $absolute = [IO.Path]::GetFullPath($destination)
    if (-not $absolute.StartsWith($repoRoot + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Copy destination escaped repository.' }
    if (Test-Path -LiteralPath $absolute) {
        if ((Get-FileHash -LiteralPath $absolute -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256) {
            throw "Existing file differs; refusing overwrite: $absolute"
        }
        Write-Host "Already matches: $absolute"
    } else {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $absolute) | Out-Null
        $remotePath = [string]$entry.path
        if ($remotePath -notmatch '^/[A-Za-z0-9_./@+-]+$') { throw "Remote path needs manual quoting/review: $remotePath" }
        $remoteSpec = $piTarget + ':' + $remotePath
        Write-Host "SCP: $remoteSpec -> $absolute (password is entered in the terminal)"
        & scp @sshOptions -p $remoteSpec $absolute
        if ($LASTEXITCODE -ne 0) { throw "SCP failed for $remotePath" }
    }
    $actual = (Get-FileHash -LiteralPath $absolute -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $entry.sha256 -or (Get-Item -LiteralPath $absolute).Length -ne $entry.bytes) {
        throw "Transferred bytes/hash mismatch: $absolute"
    }
    return [PSCustomObject]@{ remote = $entry.path; local = $absolute; bytes = $entry.bytes; sha256 = $actual; matches = $true }
}

& git rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0) { throw 'Not a Git repository.' }
& git merge-base --is-ancestor f71be7923a4e8e15c27dbace0f29fd13ada7e052 HEAD
if ($LASTEXITCODE -ne 0) { throw 'Expected scaffold baseline is not an ancestor of HEAD; inspect this repository before transfer.' }
Assert-Ignored 'outputs/pi_capture_transfer/inventory.json'
Assert-Ignored 'data/real_runs/20261015_172011_118055/manifest.json'
New-Item -ItemType Directory -Force -Path $recordRoot | Out-Null

$inventory = Get-PiReport @{ mode = 'inventory' }
Save-Json 'inventory.json' $inventory
Write-Host "Read-only inventory saved to $recordRoot\inventory.json"
Write-Host 'Review processes and services below to identify the tested entry script and launcher.'
$inventory.processes | ConvertTo-Json -Depth 10 | Write-Host
$inventory.services | ConvertTo-Json -Depth 10 | Write-Host
Write-Host 'Small source/config candidates (these have NOT been copied):'
$inventory.source_candidates | Select-Object path, bytes | Format-Table -AutoSize | Out-Host
Write-Host 'Manifest candidates; compatible_complete is a schema/file prerequisite, not full session validation:'
$inventory.manifest_candidates | Select-Object manifest_path, run_id, compatible_complete, pending_reason | Format-Table -Wrap | Out-Host

$sourceInput = Read-Host 'Enter ONLY tested entry script, launcher, required helper modules/config, requirements, model prototxt and relevant unit paths, comma-separated (relative to installation, or absolute unit path); empty stops after inventory'
if ([string]::IsNullOrWhiteSpace($sourceInput)) {
    Write-Host 'Stopped after inventory. No recorder files or recordings copied; tell Codex the inventory is ready.'
    return
}
$sourcePaths = @($sourceInput.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$preferred = @($inventory.manifest_candidates | Where-Object { $_.run_id -eq '20261015_172011_118055' -and $_.compatible_complete })
$manifestPath = ''
if ($preferred.Count -eq 1) { $manifestPath = [string]$preferred[0].manifest_path }
$prompt = 'Enter an exact complete-run manifest path from the inventory'
if ($manifestPath) { $prompt += " (Enter uses $manifestPath)" }
$chosenManifest = Read-Host $prompt
if (-not [string]::IsNullOrWhiteSpace($chosenManifest)) { $manifestPath = $chosenManifest.Trim() }
if (-not $manifestPath) { throw 'No manifest selected; no files copied.' }

$request = @{ mode = 'selected'; sources = $sourcePaths; manifest = $manifestPath }
$before = Get-PiReport $request
Save-Json 'remote_before.json' $before
$runId = [string]$before.run.run_id
if ($runId -notmatch '^\d{8}_\d{6}_\d{6}$') { throw 'Unexpected run ID.' }
$runRoot = Join-Path $repoRoot ("data\real_runs\" + $runId)
Assert-Ignored ("data/real_runs/$runId/manifest.json")
$targets = @{}
foreach ($entry in $before.sources) {
    $localPath = Join-Path (Join-Path $repoRoot 'pi_recorder') ([string]$entry.local_relative)
    $key = [IO.Path]::GetFullPath($localPath).ToLowerInvariant()
    if ($targets.ContainsKey($key)) { throw "Duplicate local source destination: $localPath" }
    $targets[$key] = $true
    & git check-ignore -q --no-index -- $localPath
    if ($LASTEXITCODE -eq 0) { throw "Selected source is ignored; inspect before copying: $localPath" }
}
foreach ($entry in $before.run.files) {
    $localPath = Join-Path $runRoot ([string]$entry.relative)
    $key = [IO.Path]::GetFullPath($localPath).ToLowerInvariant()
    if ($targets.ContainsKey($key)) { throw "Duplicate local recording destination: $localPath" }
    $targets[$key] = $true
    Assert-Ignored $localPath
}
$copied = @()
foreach ($entry in $before.sources) {
    $copied += Copy-VerifiedFile $entry (Join-Path (Join-Path $repoRoot 'pi_recorder') ([string]$entry.local_relative))
}
foreach ($entry in $before.run.files) {
    $copied += Copy-VerifiedFile $entry (Join-Path $runRoot ([string]$entry.relative))
}
Save-Json 'local_hashes.json' $copied
$after = Get-PiReport $request
Save-Json 'remote_after.json' $after
$afterFiles = @($after.sources) + @($after.run.files)
foreach ($entry in (@($before.sources) + @($before.run.files))) {
    $match = @($afterFiles | Where-Object { $_.path -eq $entry.path })
    if ($match.Count -ne 1 -or $match[0].sha256 -ne $entry.sha256 -or $match[0].bytes -ne $entry.bytes -or $match[0].mtime_ns -ne $entry.mtime_ns) {
        throw "Pi file changed during transfer; run is not verified stable: $($entry.path)"
    }
}
Write-Host 'Transfer finished: source and six original run files match Pi SHA-256 hashes before and after transfer.'
Write-Host 'Full JSONL/video/session inspection is still pending Codex review. Nothing was staged or committed.'
Write-Host "Local run: $runRoot"
& git status --short --branch --untracked-files=all
