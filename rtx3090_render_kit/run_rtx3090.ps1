<#
.SYNOPSIS
  Windows PowerShell launcher for the Infiniti M37 (Y51) RTX 3090 Cycles GPU Sprite Kit.

.DESCRIPTION
  Auto-detects Blender (4.2 LTS - 5.3+), verifies NVIDIA GPU via nvidia-smi, validates the
  read-only master .blend path, and invokes render_m37_rtx3090.py (or check_rtx3090_env.py).

.EXAMPLE
  .\run_rtx3090.ps1 -CheckOnly
  .\run_rtx3090.ps1 -Preset full -DryRun
  .\run_rtx3090.ps1 -Blend "D:\Models\Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend" -Preset full -Resume
#>

[CmdletBinding()]
param(
    [string]$Blend = "",
    [string]$Out = "",
    [ValidateSet("core", "extended", "full")]
    [string]$Preset = "full",
    [ValidateSet("auto", "cycles", "eevee")]
    [string]$Engine = "auto",
    [ValidateSet("optix", "cuda")]
    [string]$Backend = "optix",
    [string]$Only = "",
    [string]$Categories = "",
    [int]$Orbit = -1,
    [int]$Samples = 0,
    [int]$LightSamples = 0,
    [string]$Res = "1920x1080",
    [ValidateSet("webp", "png")]
    [string]$Format = "webp",
    [int]$Quality = 90,
    [switch]$AlphaLights,
    [switch]$Rings,
    [switch]$Resume,
    [switch]$DryRun,
    [switch]$CheckOnly,
    [string]$BlenderPath = ""
)

$ErrorActionPreference = "Stop"

$KitDir = $PSScriptRoot
$RenderScript = Join-Path $KitDir "render_m37_rtx3090.py"
$CheckScript  = Join-Path $KitDir "check_rtx3090_env.py"

if (-not $Out) {
    $Out = Join-Path $KitDir "output_sprites"
}

if (-not $Blend) {
    $candidates = @(
        (Join-Path $KitDir "Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend"),
        (Join-Path $env:USERPROFILE "Downloads\Infiniti Q70 Hybrid L (Y51) 2015\Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend")
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { $Blend = $c; break }
    }
    if (-not $Blend) { $Blend = $candidates[1] }
}

function Find-Blender {
    param([string]$Explicit)
    if ($Explicit -and (Test-Path $Explicit)) { return $Explicit }
    $cmd = Get-Command "blender" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $baseDir = "C:\Program Files\Blender Foundation"
    if (Test-Path $baseDir) {
        $dirs = Get-ChildItem $baseDir -Directory | Sort-Object Name -Descending
        foreach ($d in $dirs) {
            $exe = Join-Path $d.FullName "blender.exe"
            if (Test-Path $exe) { return $exe }
        }
    }
    return $null
}

$Blender = Find-Blender -Explicit $BlenderPath
if (-not $Blender) {
    Write-Error "Blender (4.2 LTS - 5.3+) not found. Install Blender or pass -BlenderPath 'C:\path\to\blender.exe'."
    exit 1
}

Write-Host "=== Infiniti M37 (Y51) RTX 3090 Cycles GPU Render Kit ===" -ForegroundColor Cyan
Write-Host "Blender : $Blender" -ForegroundColor Gray

# Check NVIDIA GPU via nvidia-smi
$nvidiaSmi = Get-Command "nvidia-smi" -ErrorAction SilentlyContinue
if ($nvidiaSmi) {
    $gpuInfo = & nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>$null
    if ($LASTEXITCODE -eq 0 -and $gpuInfo) {
        Write-Host "GPU     : $gpuInfo" -ForegroundColor Green
    }
} else {
    Write-Warning "nvidia-smi not found in PATH — verify NVIDIA GPU drivers are installed."
}

if ($CheckOnly) {
    $cArgs = @("--background", "--python", $CheckScript, "--")
    if ($Blend) { $cArgs += @("--blend", $Blend) }
    & $Blender @cArgs
    exit $LASTEXITCODE
}

if (-not $DryRun -and -not (Test-Path $Blend)) {
    Write-Error "Master .blend not found at: $Blend`nPlace the file there or pass -Blend 'C:\path\to\Infiniti Q70 Hybrid L (Y51) 2015_ObsidianBlack.blend'."
    exit 2
}

$pyArgs = @(
    "--blend", $Blend,
    "--out", $Out,
    "--preset", $Preset,
    "--engine", $Engine,
    "--backend", $Backend,
    "--res", $Res,
    "--format", $Format,
    "--quality", $Quality
)
if ($Samples -gt 0)      { $pyArgs += @("--samples", $Samples) }
if ($LightSamples -gt 0) { $pyArgs += @("--light-samples", $LightSamples) }
if ($Only)        { $pyArgs += @("--only", $Only) }
if ($Categories)  { $pyArgs += @("--categories", $Categories) }
if ($Orbit -ge 0) { $pyArgs += @("--orbit", $Orbit) }
if ($AlphaLights) { $pyArgs += "--alpha-lights" }
if ($Rings)       { $pyArgs += "--rings" }
if ($Resume)      { $pyArgs += "--resume" }
if ($DryRun)      { $pyArgs += "--dry-run" }

Write-Host "Preset  : $Preset | Engine: $($Engine.ToUpper()) | Backend: $($Backend.ToUpper()) | Out: $Out" -ForegroundColor Cyan
& $Blender --background --python $RenderScript -- @pyArgs
$code = $LASTEXITCODE
if ($code -ne 0) {
    Write-Error "Render exited with code $code"
    exit $code
}

if (-not $DryRun -and (Test-Path $Out)) {
    $sprites = Get-ChildItem $Out -Filter "*.$Format" -File | Sort-Object Name
    $totalMB = [math]::Round((($sprites | Measure-Object -Property Length -Sum).Sum) / 1MB, 2)
    Write-Host "`nCompleted: $($sprites.Count) .$Format sprites + manifest.json ($totalMB MB) in $Out" -ForegroundColor Green
}
