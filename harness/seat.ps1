# This launcher is executed only by Anode in its secondary interactive session.
param([int]$Seat,[int]$ParentSession,[string]$Stage)
$ErrorActionPreference='Stop'
if ((Get-Process -Id $PID).SessionId -ne $Seat -or $Seat -eq $ParentSession -or
    $Stage -notin 'install','boot','broker','client','source','samples','stop') {throw 'Wrong session or stage'}
$state=Join-Path $env:LOCALAPPDATA 'Claude-WSL-Anode'
$login=Import-Clixml -LiteralPath "$state\test-logon.xml"
if($login.UserName -ne "$env:COMPUTERNAME\CWDesktopTest" -or !$login.Password.Length){throw 'Wrong credentials'}
$wd=Join-Path $PSScriptRoot 'input'
$style = if ($Stage -eq 'source') {'Normal'} else {'Hidden'}
$child=Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -ArgumentList @(
    '-NoProfile','-NonInteractive','-STA','-ExecutionPolicy','RemoteSigned','-File',('"' + "$wd\user.ps1" + '"'),
    '-Seat',$Seat,'-Stage',$Stage) -WorkingDirectory $wd -LoadUserProfile -WindowStyle $style -Credential $login -PassThru
$login.Password.Dispose()
Write-Output $child.Id
$child.WaitForExit()
if($null -ne $child.ExitCode){exit $child.ExitCode}
