# Reusable GPU-accelerated generator for 2012 Infiniti M37 (Y51) 1920x1080 Studio Sprites
# Supports pass-through CLI flags to render_car_sprites.py (e.g. --only hero,front --samples 24 --lights-only)
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PassThruArgs
)

$blender = "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"
$script  = Join-Path $PSScriptRoot "render_car_sprites.py"

if (-not (Test-Path $blender)) {
    Write-Error "Blender 5.3 not found at $blender"
    exit 1
}

Write-Host "Rendering 1920x1080 GPU-accelerated Obsidian Black Infiniti M37 sprites..." -ForegroundColor Cyan
if ($PassThruArgs -and $PassThruArgs.Count -gt 0) {
    & $blender --background --python $script -- @PassThruArgs
} else {
    & $blender --background --python $script
}
if ($LASTEXITCODE -ne 0) {
    Write-Error "Blender render failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

$spritesDir = Join-Path (Split-Path $PSScriptRoot) "assets\sprites"
$files = Get-ChildItem $spritesDir -Filter "*.webp" | Sort-Object Name
$totalMB = [math]::Round((($files | Measure-Object -Property Length -Sum).Sum) / 1MB, 2)

Write-Host "`nGenerated $($files.Count) sprites in assets\sprites\ (Total: $totalMB MB):" -ForegroundColor Green
$files | Select-Object Name, @{N='KB';E={[math]::Round($_.Length/1024,1)}} | Format-Table -AutoSize
