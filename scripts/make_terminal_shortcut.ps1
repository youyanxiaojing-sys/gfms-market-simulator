$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path $desktop 'GFMS 交易终端.lnk'))
$lnk.TargetPath = 'C:\Users\YouXiuXiu\GFMS\scripts\terminal.cmd'
$lnk.WorkingDirectory = 'C:\Users\YouXiuXiu\GFMS'
$lnk.IconLocation = 'C:\Windows\System32\imageres.dll,4'
$lnk.Description = '启动 GFMS 交易终端'
$lnk.Save()
Write-Output 'ok'
