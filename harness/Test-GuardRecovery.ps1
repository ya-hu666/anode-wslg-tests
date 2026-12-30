# Offline only. All Windows mutations and observations are replaced below.
$ErrorActionPreference='Stop'
. "$PSScriptRoot\task.ps1"
$prefix='CW-Anode-'+('a'*32)+'-'
$created=@(($prefix+'TCP'),($prefix+'UDP'))
$changed=@('Domain','Private')
function Start-Sleep([int]$Seconds) { $script:tick++ }
function Set-Phase([string]$s) { $script:phases += $s }
function Test-Disabled { return $script:disabled }
function Test-Listening { return $script:tick -in $script:busy }
function Get-LocalUser($Name) { [pscustomobject]@{Enabled=$script:enabled} }
function Get-NetFirewallRule($Name,$PolicyStore,$ErrorAction) {
    foreach($key in $script:rules){
        if(!$Name -or $key -eq $Name){
            [pscustomobject]@{Name=$key;DisplayName=$key;Enabled='True';Action='Block';Direction='Inbound';Profile='Any'}
        }
    }
}
function Get-NetFirewallPortFilter($AssociatedNetFirewallRule) {
    [pscustomobject]@{Protocol=$AssociatedNetFirewallRule.Name.Substring($prefix.Length);LocalPort=$script:port}
}
function Set-NetFirewallProfile($Profile,$Enabled,$ErrorAction) { $script:profiles[$Profile]=$Enabled }
function Remove-NetFirewallRule($Name,$PolicyStore) {
    if($script:failSecond -and $Name.EndsWith('UDP')){throw 'partial'}
    $script:rules=@($script:rules | Where-Object {$_ -ne $Name})
}
function New-NetFirewallRule($Name) { $script:rules += $Name }
function Reset-Fixture {
    $script:rules=@($created)
    $script:profiles=@{Domain='True';Private='True';Public='True'}
    $script:disabled=$true
    $script:enabled=$false
    $script:busy=@()
    $script:tick=0
    $script:port='3389'
    $script:phases=@()
    $script:failSecond=$false
}
function Assert-Protected($expected) {
    try { Restore-GuardFirewall; throw 'Expected refusal' }
    catch { if($_.Exception.Message -ne $expected){throw} }
    if($script:rules.Count -ne 2 -or $script:profiles.Values -contains 'False'){throw 'Protection lost'}
}
Reset-Fixture
$busy=@(0,1,2,3,4,5,6,9)
Restore-GuardFirewall
if($tick -ne 12 -or $rules.Count -or $profiles.Domain -ne 'False' -or
   $profiles.Private -ne 'False' -or $profiles.Public -ne 'True'){throw 'Delayed shutdown'}
Reset-Fixture
$busy=0..60
Assert-Protected 'RDP not stable'
if($tick -ne 45){throw 'Unbounded wait'}
Reset-Fixture
$disabled=$false
Assert-Protected 'RDP not stable'
Reset-Fixture
$enabled=$true
Assert-Protected 'Account still enabled'
Reset-Fixture
$port='3390'
Assert-Protected 'Unexpected guard rule'
Reset-Fixture
$failSecond=$true
Assert-Protected 'partial'
'Guard recovery checks passed'
