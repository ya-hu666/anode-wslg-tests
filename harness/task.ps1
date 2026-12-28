# Installed in Program Files. No parameters, user scripts, downloads or executable paths.
$ErrorActionPreference = 'Stop'
trap {
    [IO.File]::WriteAllText("$PSScriptRoot\failure.txt",('line '+$_.InvocationInfo.ScriptLineNumber+' '+$_.Exception.GetType().Name+' '+$_.FullyQualifiedErrorId))
    exit 2
}
$env:PSModulePath = "$PSHOME\Modules"
$env:Path = "$env:SystemRoot\System32;$env:SystemRoot;$PSHOME"
if (![Security.Principal.WindowsIdentity]::GetCurrent().IsSystem) {throw 'Expected task identity'}
$config = [IO.File]::ReadAllText("$PSScriptRoot\identity.json") | ConvertFrom-Json
$key = "$($config.owner)\Software\AnodeWslgTests"
function Read-Request {
    $hive=[Microsoft.Win32.Registry]::Users.OpenSubKey($key)
    if($hive){
        try { $hive.GetValue('Request',$null,[Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames) }
        finally { $hive.Dispose() }
    }
}
$request = Read-Request
if ($request -isnot [string] -or $request -cnotmatch '\A([a-f0-9]{32})-([1-9][0-9]{0,8})-([0-9]{10})\z') {throw 'MissingRequest'}
$RunId = $Matches[1]
$Controller = [int]$Matches[2]
if ([math]::Abs([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()-[long]$Matches[3]) -gt 45) {throw 'ExpiredRequest'}
$base = 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
$prefix = "CW-Anode-$RunId-"
$flag = "$PSScriptRoot\phase.txt"
function Set-Phase([string]$s) {
    try { [IO.File]::AppendAllText($flag,"$RunId $s"+[Environment]::NewLine) }
    catch { if ($s -in 'initial','protected','ready'){throw} }
}
function Get-TestAccount {
    $user = Get-LocalUser -Name 'CWDesktopTest'
    if ($user.Enabled -or $user.SID.Value -ne $config.test -or
        $user.Description -ne 'Claude-WSL isolated GUI tests' -or
        (Get-LocalGroupMember -SID 'S-1-5-32-544' | Where-Object SID -eq $user.SID)) {
        throw 'Unsafe test account'
    }
    return $user
}
function Test-Listening {
    $ip = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties()
    return ((@($ip.GetActiveTcpListeners() | Where-Object Port -eq 3389).Count + @($ip.GetActiveUdpListeners() | Where-Object Port -eq 3389).Count) -gt 0)
}
function Test-Disabled {
    (Get-ItemProperty -LiteralPath $base -Name fDenyTSConnections).fDenyTSConnections -eq 1
}
function Assert-Rules {
    $active=Get-NetFirewallProfile -PolicyStore ActiveStore
    if (@($active | Where-Object { $_.Enabled -eq 'True' -and $_.AllowLocalFirewallRules -ne 'False' }).Count -ne 3) {throw 'firewall profiles'}
    if ((Get-Service MpsSvc).Status -ne 'Running') {throw 'firewall service'}
    foreach ($proto in 'TCP','UDP') {
        $r=Get-NetFirewallRule -PolicyStore ActiveStore -Name ($prefix+$proto)
        $port=Get-NetFirewallPortFilter -AssociatedNetFirewallRule $r
        if ($r.Enabled -ne 'True' -or $r.Direction -ne 'Inbound' -or $r.Action -ne 'Block' -or $r.Profile -ne 'Any' -or $port.Protocol -ne $proto -or $port.LocalPort -ne '3389' -or $r.PrimaryStatus -ne 'OK') { throw "rule $proto" }
    }
}
function Reset-Listener {
    Restart-Service -Name TermService -Force -WarningAction SilentlyContinue
    if((Get-Service UmRdpService).Status -ne 'Running'){ Start-Service UmRdpService }
}
function Set-HostState([uint32]$enable) {
    $opt=Get-CimInstance -Namespace 'root/cimv2/terminalservices' -ClassName Win32_TerminalServiceSetting
    $response=Invoke-CimMethod -InputObject $opt -MethodName SetAllowTSConnections -Arguments @{AllowTSConnections=$enable;ModifyFirewallException=[uint32]0}
    if ($response.ReturnValue -ne 0) {throw "RDP state $($response.ReturnValue)"}
}

$created = @()
$changed = @()
$touchHost = $false
$user = $null
$secondary = $false
try {
    [IO.File]::WriteAllText($flag,'')
    Set-Phase 'initial'
    $owner = Get-Process -Id $Controller
    if ($owner.SessionId -le 0 -or (Invoke-CimMethod -InputObject (Get-CimInstance Win32_Process -Filter "ProcessId=$Controller") -MethodName GetOwnerSid).Sid -ne $config.owner -or
        !(Test-Disabled) -or (Test-Listening) -or ((Read-Request) -cne $request) -or
        (Get-ItemProperty -LiteralPath "$base\WinStations\RDP-Tcp").PortNumber -ne 3389 -or
        (Get-ItemProperty -LiteralPath $base).fDenyChildConnections -ne 0) {
        throw 'Expected disabled RDP, port 3389, enabled child sessions'
    }
    if ((Get-Service TermService).Status -ne 'Running' -or (Get-Service UmRdpService).Status -ne 'Running') {
        throw 'Unexpected RDP service state'
    }
    $user = Get-TestAccount
    foreach ($proto in 'TCP','UDP') {
        $n = $prefix+$proto
        New-NetFirewallRule -Name $n -DisplayName $n -Direction Inbound -Profile Any -Action Block -Enabled True -Protocol $proto -LocalPort 3389 -RemoteAddress Any -PolicyStore PersistentStore | Out-Null
        $created += $n
    }
    foreach ($profile in Get-NetFirewallProfile -PolicyStore PersistentStore) {
        if ($profile.Enabled -eq 'False') {
            $changed += $profile.Name
            Set-NetFirewallProfile -Profile $profile.Name -Enabled True
        }
    }
    Start-Sleep -Milliseconds 800
    Assert-Rules
    Set-Phase 'protected'
    if ($owner.HasExited -or ((Read-Request) -cne $request)) { throw 'cancelled' }
    $touchHost = $true
    Set-HostState 1
    Start-Sleep -Seconds 3
    if (!(Test-Listening)) { throw 'RDP listener did not start' }
    Assert-Rules
    if ((Get-Service seclogon).Status -eq 'Stopped') {
        Start-Service seclogon
        $secondary = $true
    }
    Enable-LocalUser -SID $user.SID
    if ((Read-Request) -cne $request -or $owner.HasExited){throw 'cancelled'}
    Set-Phase 'ready'
    $limit = [datetime]::UtcNow.AddMinutes(20)
    while ([datetime]::UtcNow -lt $limit -and !$owner.HasExited -and ((Read-Request) -ceq $request)) {
        Start-Sleep -Seconds 2
        Assert-Rules
    }
} catch {
    Set-Phase ('error '+$_.InvocationInfo.ScriptLineNumber)
} finally {
    Set-Phase 'restoring'
    try {
        if ($user) { Disable-LocalUser -SID $user.SID }
    } finally {
        if ($touchHost) {
            try { Set-HostState 0 } catch { Set-Phase 'fallback disable' }
            if (!(Test-Disabled)) { Set-ItemProperty -LiteralPath $base -Name fDenyTSConnections -Value 1 -Type DWord }
            Start-Sleep -Seconds 2
            if (Test-Listening) { Reset-Listener; Start-Sleep -Seconds 3 }
        }
        if ($secondary) { Stop-Service seclogon -ErrorAction Continue }
        if ((Test-Disabled) -and !(Test-Listening)) {
            foreach ($name in $changed) { Set-NetFirewallProfile -Profile $name -Enabled False }
            foreach ($n in $created) { Remove-NetFirewallRule -Name $n -PolicyStore PersistentStore }
            Set-Phase 'restored'
        } else { Set-Phase 'listener still active, kept block' }
    }
}
