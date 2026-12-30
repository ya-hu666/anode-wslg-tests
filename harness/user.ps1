# Runs as the test user inside Anode. Never target a distro by name alone.
param([int]$Seat, [ValidateSet('install','boot','broker','client','source','samples','stop')][string]$Stage)
$ErrorActionPreference='Stop'
$env:WSL_UTF8='1'
$acct='CWDesktopTest'
$root="C:\Users\$acct"
$dest=Join-Path $root 'AppData\Local\Claude-WSL-Test-Distro'
$wsl="$env:SystemRoot\System32\wsl.exe"
$bridge='/usr/local/sbin/claude-workspace'
$out=Join-Path $PSScriptRoot 'out'
$cfg=Join-Path $root '.wslconfig'
$settings="[wsl2]`nnetworkingMode=none`nguiApplications=true`ndnsTunneling=false`nautoProxy=false`nvmIdleTimeout=8000`nmemory=3GB`nprocessors=3`nswap=0`n"

function Note([string]$text) {
    [IO.File]::AppendAllText("$out\$Stage.log",$text+[Environment]::NewLine)
}
function Assert-Profile {
    $id=[Security.Principal.WindowsIdentity]::GetCurrent()
    if($id.Name.Split('\')[-1] -ne $acct -or $id.User.Value -ne [IO.File]::ReadAllText("$PSScriptRoot\sid.txt") -or
       [Security.Principal.WindowsPrincipal]::new($id).IsInRole('Administrators') -or
       $Seat -le 0 -or (Get-Process -Id $PID).SessionId -ne $Seat -or
       [Environment]::GetFolderPath('UserProfile') -ne $root -or $env:USERPROFILE -ne $root) {
        throw 'Unexpected identity'
    }
}
function Assert-Guest {
    Assert-Profile
    $reg=@(Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss\*' -ErrorAction SilentlyContinue |
        Where-Object DistributionName -eq 'Claude-WSL')
    if($reg.Count -ne 1 -or $reg[0].BasePath.Replace('\\?\','') -ne $dest -or $reg[0].Version -ne 2 -or
       [IO.File]::ReadAllText($cfg) -cne $settings -or
       (Get-Item -LiteralPath $dest).Attributes -band [IO.FileAttributes]::ReparsePoint) {throw 'Wrong distribution'}
}
function Get-Renderer {
    $client=@(Get-CimInstance Win32_Process -Filter "Name='msrdc.exe'" |
        Where-Object { $_.SessionId -eq $Seat -and $_.CommandLine -match 'wslg\.rdp' })
    if ($client.Count -eq 1) {
        $owner=Invoke-CimMethod -InputObject $client[0] -MethodName GetOwnerSid
        if($owner.Sid -ne [Security.Principal.WindowsIdentity]::GetCurrent().User.Value){throw 'Wrong renderer owner'}
        return $client[0].ProcessId
    }
}
function Start-Broker {
    $proc=[Diagnostics.Process]::new()
    $si=$proc.StartInfo
    $si.FileName=$wsl
    # Keep the first WSL process alive until the end of the test. Closing it
    # while RAIL negotiates the monitor can leave Xwayland at 640x480.
    $si.Arguments='-d Claude-WSL -u root --cd / --exec /usr/bin/python3 -IB -c "import sys,base64;exec(base64.b64decode(sys.stdin.buffer.readline().strip().lstrip(bytes([239,187,191]))))"'
    $si.UseShellExecute=$false
    $si.CreateNoWindow=$true
    $si.RedirectStandardInput=$true
    $si.RedirectStandardOutput=$true
    [void]$proc.Start()
    try {
        $proc.StandardInput.WriteLine([Convert]::ToBase64String([IO.File]::ReadAllBytes("$PSScriptRoot\install.py")))
        if (Test-Path -LiteralPath "$PSScriptRoot\ime.bin") {
            $proc.StandardInput.Flush()
            $file=[IO.File]::OpenRead("$PSScriptRoot\ime.bin")
            try { $file.CopyTo($proc.StandardInput.BaseStream) } finally { $file.Dispose() }
            $proc.StandardInput.BaseStream.Flush()
        }
        if (Test-Path -LiteralPath "$PSScriptRoot\code.bin") {
            $proc.StandardInput.Flush()
            $file=[IO.File]::OpenRead("$PSScriptRoot\code.bin")
            try { $file.CopyTo($proc.StandardInput.BaseStream) } finally { $file.Dispose() }
            $proc.StandardInput.BaseStream.Flush()
        }
        $proc.StandardInput.WriteLine([IO.File]::ReadAllText("$PSScriptRoot\models.json"))
        $pending=$proc.StandardOutput.ReadLineAsync()
        $ticket=$null
        $query=Join-Path $out 'inspect.request'
        $end=[datetime]::UtcNow.AddMinutes(62)
        while([datetime]::UtcNow -lt $end -and !(Test-Path -LiteralPath "$PSScriptRoot\end")) {
            if(!$ticket -and (Test-Path -LiteralPath $query) -and !(Test-Path "$PSScriptRoot\code.bin")){
                if([IO.File]::ReadAllText($query) -cnotmatch '\A(observe|hashes) ([0-9a-f]{24})\z'){throw 'Bad observation'}
                $ticket=$Matches[2]
                $command=$Matches[1]
                [IO.File]::Delete($query)
                $proc.StandardInput.WriteLine($command)
                $proc.StandardInput.Flush()
            }
            if (!$pending.Wait(200)) {continue}
            $line=$pending.Result
            if($line -in 'CW_OFFLINE','CODE_READY','READY','MODELS','CONNECTED','DELIVERED') {Note $line}
            elseif($line -cmatch '^IME_FAILURE [A-Za-z]{1,32} [0-9]{1,6}$'){Note $line; throw 'IME setup failed'}
            elseif($ticket -and $line.StartsWith('EVIDENCE ') -and $line.Length -lt 1048576){
                [IO.File]::WriteAllBytes("$out\$ticket.tmp",[Convert]::FromBase64String($line.Substring(9)))
                [IO.File]::Move("$out\$ticket.tmp","$out\$ticket.json")
                $ticket=$null
            }
            elseif($line -cmatch '^TURN [0-9]{1,6}$' -and (Test-Path "$PSScriptRoot\code.bin")){
                Note $line
                $limit=[datetime]::UtcNow.AddSeconds(48)
                while(!(Test-Path -LiteralPath "$PSScriptRoot\response")){
                    if([datetime]::UtcNow -gt $limit -or (Test-Path "$PSScriptRoot\end")){throw 'No response'}
                    Start-Sleep -Milliseconds 80
                }
                $proc.StandardInput.WriteLine([IO.File]::ReadAllText("$PSScriptRoot\response"))
            }
            elseif($line -match '^PROBE ([a-zA-Z0-9+/=]{1,2048})$'){
                Note $line
                $limit=[datetime]::UtcNow.AddSeconds(32)
                while(!(Test-Path -LiteralPath "$PSScriptRoot\answer")){
                    if([datetime]::UtcNow -gt $limit){throw 'Gateway timeout'}
                    Start-Sleep -Milliseconds 100
                }
                $proc.StandardInput.WriteLine([IO.File]::ReadAllText("$PSScriptRoot\answer"))
            } else {throw 'Broker exited'}
            $pending=$proc.StandardOutput.ReadLineAsync()
        }
    } finally {
        if(!$proc.HasExited){$proc.StandardInput.WriteLine('stop'); $proc.StandardInput.Close(); [void]$proc.WaitForExit(3000)}
        $proc.Dispose()
    }
}
try {
    Assert-Profile
    if($Stage -eq 'install') {
        if(!(Test-Path -LiteralPath $cfg)){[IO.File]::WriteAllText($cfg,$settings)}
        if([IO.File]::ReadAllText($cfg) -cne $settings -or (Test-Path -LiteralPath $dest) -or
           (Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss\*' -ErrorAction SilentlyContinue |
             Where-Object DistributionName -eq 'Claude-WSL')) { throw 'Already installed or conflicting profile' }
        $image=Join-Path $PSScriptRoot 'guest.tar'
        if((Get-FileHash -LiteralPath $image).Hash -ne [IO.File]::ReadAllText("$PSScriptRoot\image.sha256")){throw 'Changed image'}
        & $wsl --import Claude-WSL $dest $image --version 2 | Out-Null
        if ($LASTEXITCODE -ne 0) {throw 'Import failed'}
    }
    Assert-Guest
    $prefix=[IO.File]::ReadAllText("$PSScriptRoot\prefix")
    if ($prefix -cnotmatch '^cw[a-f0-9]{12}$') {throw 'Unsafe sample'}
    $samples="$root\AppData\Local\$prefix"
    switch($Stage) {
        'boot' {
            for($i=0;$i -lt 20;$i++){
                $renderer=Get-Renderer
                if($renderer){break}
                Start-Sleep -Milliseconds 300
            }
            if(!$renderer){throw 'WSLg is not in the Anode session'}
            Note "renderer $renderer"
        }
        'broker' { Start-Broker }
        'source' {
            Add-Type -Path "$PSScriptRoot\FolderView.cs" -ReferencedAssemblies System.Windows.Forms,System.Drawing
            $form=[FolderView]::new($prefix,$samples)
            Note "source $PID"
            [Windows.Forms.Application]::Run($form)
        }
        'client' {
            if(Test-Path -LiteralPath $samples){throw 'Existing sample folder'}
            $source=[IO.File]::ReadAllText("$PSScriptRoot\drag-source")
            if($source -cnotin 'explorer','folder-view'){throw 'Wrong drag source'}
            $embedded=$source -eq 'folder-view'
            [void][IO.Directory]::CreateDirectory($samples)
            Copy-Item -LiteralPath "$PSScriptRoot\$prefix\$($prefix)open.png" -Destination $samples
            if($embedded){Copy-Item -LiteralPath "$PSScriptRoot\$prefix\$($prefix)drop.png" -Destination $samples}
            . "$PSScriptRoot\Clipboard-Files.ps1"
            $chat=Test-Path -LiteralPath "$PSScriptRoot\code.bin"
            if($chat){
                if($embedded){throw 'Expected full Explorer'}
                Initialize-FileHost -DesktopDrop -NativeDialogs -DesktopShell
            } else {Initialize-FileHost -DesktopDrop:$embedded -NativeDialogs}
            if((Get-Renderer) -ne [int][IO.File]::ReadAllText("$PSScriptRoot\renderer")){throw 'Renderer changed'}
            $drop=$null
            if($embedded){$drop=[ClaudeFilePaste.DesktopDrop]::new('127.0.0.1')}
            Note "host $PID"
            $tray=$null
            try {
                if($chat){
                    $env:CLAUDE_DESKTOP_XIM='1'
                    $tray=[ClaudeFilePaste.PreviewShell]::new($PSScriptRoot,'127.0.0.1',$true)
                    $notify=[Delegate]::CreateDelegate([Action],$tray,'Notify')
                    $progress=[Delegate]::CreateDelegate([Action[string]],$tray,'Progress')
                    Note ("client exit "+[ClaudeFilePaste.NativeDialogs]::Run('127.0.0.1',$notify,$progress))
                } else { Note ("client exit "+[ClaudeFilePaste.NativeDialogs]::Run('127.0.0.1')) }
            } finally {
                if($tray){$tray.Dispose()}
                if($drop){$drop.Dispose()}
            }
        }
        'samples' {
            $data=& $wsl -d Claude-WSL -u root --cd / --exec $bridge samples $prefix
            if($LASTEXITCODE -ne 0){throw 'No transfer evidence'}
            Note $data
        }
        'stop' {
            if(Test-Path -LiteralPath $samples){
                foreach($suffix in 'open','drop'){
                    Remove-Item -LiteralPath "$samples\$prefix$suffix.png" -ErrorAction SilentlyContinue
                }
                [IO.Directory]::Delete($samples)
            }
            $running=@(& $wsl --list --running --quiet)
            if($running -contains 'Claude-WSL'){
                & $wsl -d Claude-WSL -u root --cd / --exec $bridge cleanup $prefix | Out-Null
                & $wsl --terminate Claude-WSL | Out-Null
                if($LASTEXITCODE -ne 0){throw 'Stop failed'}
            }
        }
    }
    Note 'done'
} catch {
    Note ("failure line "+$_.InvocationInfo.ScriptLineNumber+" "+$_.Exception.GetType().Name)
    exit 1
}
