$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path $desktop 'GFMS 预览.lnk'))
$lnk.TargetPath = 'C:\Users\YouXiuXiu\GFMS\scripts\preview.cmd'
$lnk.WorkingDirectory = 'C:\Users\YouXiuXiu\GFMS'
$lnk.IconLocation = 'C:\Windows\System32\imageres.dll,3'
$lnk.Description = '生成并打开 GFMS 进度预览'
$lnk.Save()
Write-Output ('created: ' + (Join-Path $desktop 'GFMS 预览.lnk'))
