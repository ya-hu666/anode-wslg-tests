# This launcher is executed only by Anode in its secondary interactive session.
param([int]$Seat,[int]$ParentSession,[string]$Stage)
$ErrorActionPreference='Stop'
if ($Seat -le 0 -or $ParentSession -le 0 -or (Get-Process -Id $PID).SessionId -ne $Seat -or $Seat -eq $ParentSession -or
    $Stage -notin 'install','boot','broker','client','source','explorer','samples','stop') {throw 'Wrong session or stage'}
$state=Join-Path $env:LOCALAPPDATA 'Claude-WSL-Anode'
$login=Import-Clixml -LiteralPath "$state\test-logon.xml"
if($login.UserName -ne "$env:COMPUTERNAME\CWDesktopTest" -or !$login.Password.Length){throw 'Wrong credentials'}
$wd=Join-Path $PSScriptRoot 'input'
if($Stage -eq 'explorer'){
    # OLE stays in the Shell owner's logon. Only the transfer peer runs as
    # CWDesktopTest, whose offline WSL registration was checked by user.ps1.
    $log=Join-Path $PSScriptRoot 'explorer.log'
    $drop=$null
    try {
        $config=[IO.File]::ReadAllText("$env:ProgramFiles\AnodeWslgTests\identity.json") | ConvertFrom-Json
        $id=[Security.Principal.WindowsIdentity]::GetCurrent()
        $test=[Security.Principal.NTAccount]::new($login.UserName).Translate([Security.Principal.SecurityIdentifier])
        $prefix=[IO.File]::ReadAllText("$wd\prefix")
        if($id.User.Value -ne $config.owner -or $test.Value -ne $config.test -or
           $test.Value -ne [IO.File]::ReadAllText("$wd\sid.txt") -or
           [IO.Path]::GetDirectoryName($PSScriptRoot) -ne $state -or
           [IO.Path]::GetFileName($PSScriptRoot) -cnotmatch '\A[a-f0-9]{32}\z' -or
           [IO.File]::ReadAllText("$wd\drag-source") -cne 'explorer' -or
           $prefix -cnotmatch '\Acw[a-f0-9]{12}\z'){throw 'Unexpected Explorer test'}
        $folder=Join-Path $wd $prefix
        . "$PSScriptRoot\Clipboard-Files.ps1"
        Initialize-FileHost -DesktopDrop
        [ClaudeFilePaste.ExplorerPeer]::Arm("$folder\$($prefix)drop.png",$login.Password)
        $drop=[ClaudeFilePaste.DesktopDrop]::new('127.0.0.1')
        if(Test-Path -LiteralPath "$PSScriptRoot\stop.request"){throw 'Stopped'}
        Start-Process -FilePath "$env:SystemRoot\explorer.exe" -ArgumentList ('"'+$folder+'"') -WindowStyle Normal
        [IO.File]::WriteAllText($log,"overlay $PID")
        $end=[datetime]::UtcNow.AddMinutes(12)
        while([datetime]::UtcNow -lt $end -and !(Test-Path -LiteralPath "$wd\end") -and
              !(Test-Path -LiteralPath "$PSScriptRoot\stop.request")){Start-Sleep -Milliseconds 250}
    } catch {
        [IO.File]::AppendAllText($log,"failure line "+$_.InvocationInfo.ScriptLineNumber+" "+$_.Exception.GetType().Name)
        exit 1
    } finally {
        if($drop){$drop.Dispose()}
        $login.Password.Dispose()
    }
    exit 0
}
$style = if ($Stage -eq 'source') {'Normal'} else {'Hidden'}
$child=Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -ArgumentList @(
    '-NoProfile','-NonInteractive','-STA','-ExecutionPolicy','RemoteSigned','-File',('"' + "$wd\user.ps1" + '"'),
    '-Seat',$Seat,'-Stage',$Stage) -WorkingDirectory $wd -LoadUserProfile -WindowStyle $style -Credential $login -PassThru
$login.Password.Dispose()
Write-Output $child.Id
$child.WaitForExit()
if($null -ne $child.ExitCode){exit $child.ExitCode}
