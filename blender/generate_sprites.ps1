# One-click reusable generator for 2012 Infiniti M37 (Y51) HD Layered Car Sprites
# Re-run anytime after editing assets/infiniti_m37_y51.glb or camera/light settings in render_car_sprites.py!
$blender = "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"
$script  = Join-Path $PSScriptRoot "render_car_sprites.py"

if (-not (Test-Path $blender)) {
    Write-Error "Blender 5.3 not found at $blender"
    exit 1
}

Write-Host "Rendering all HD Obsidian Black Infiniti M37 sprite layers (Hero, Rear, Top x Doors/Lights)..." -ForegroundColor Cyan
& $blender --background --python $script
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`nGenerated sprites in assets\sprites\:" -ForegroundColor Green
Get-ChildItem (Join-Path (Split-Path $PSScriptRoot) "assets\sprites") | Select-Object Name, @{N='KB';E={[math]::Round($_.Length/1024,1)}} | Format-Table -AutoSize
