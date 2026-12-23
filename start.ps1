param(
    [int]$Port = 8765,
    [string]$Mac = "7B:B7:10:07:15:04",
    [switch]$Rebuild
)

$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $dir "ObdDashServer.cs"
$exe = Join-Path $dir "ObdDashServer.exe"

if ($Rebuild -or -not (Test-Path $exe) -or ((Get-Item $src).LastWriteTime -gt (Get-Item $exe).LastWriteTime)) {
    Write-Host "Compiling ObdDashServer.exe..."
    & "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /optimize+ /out:$exe `
        /r:"C:\Windows\Microsoft.Net\assembly\GAC_MSIL\System.Runtime\v4.0_4.0.0.0__b03f5f7f11d50a3a\System.Runtime.dll" `
        /r:"C:\Windows\Microsoft.Net\assembly\GAC_MSIL\System.Runtime.InteropServices.WindowsRuntime\v4.0_4.0.0.0__b03f5f7f11d50a3a\System.Runtime.InteropServices.WindowsRuntime.dll" `
        /r:"C:\Windows\System32\WinMetadata\Windows.Foundation.winmd" `
        /r:"C:\Windows\System32\WinMetadata\Windows.Devices.winmd" `
        /r:"C:\Windows\System32\WinMetadata\Windows.Storage.winmd" `
        $src
    if ($LASTEXITCODE -ne 0) { throw "Compilation failed." }
    Write-Host "Compiled successfully."
}

Write-Host "Starting OBD-II Live CAN Dashboard at http://localhost:$Port/"
& $exe --port $Port --mac $Mac --dir $dir
