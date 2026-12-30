#Requires -RunAsAdministrator
param([Parameter(Mandatory)][ValidateSet('Install','Uninstall','Upgrade','Rollback','Repair')][string]$Mode,
      [ValidatePattern('^[a-f0-9]{32}$')][string]$RunId,
      [ValidateSet('Domain','Private','Public')][string[]]$LegacyProfiles)
$ErrorActionPreference='Stop'
if (![Environment]::Is64BitProcess) {throw 'Use 64-bit Windows PowerShell'}
$env:PSModulePath="$PSHOME\Modules"
$name='AnodeWslgTests-Guard'
$dir=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'AnodeWslgTests'
$owner=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$scheduler=New-Object -ComObject Schedule.Service
$scheduler.Connect()
$root=$scheduler.GetFolder('\')
$task=$root.GetTasks(1) | Where-Object Name -eq $name
if ($Mode -eq 'Uninstall'){
    if ((Get-Item -LiteralPath $dir).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Unexpected path'}
    $config=Get-Content "$dir\identity.json" -Raw | ConvertFrom-Json
    if ($config.owner -ne $owner -or $task.State -in 2,4){throw 'Wrong owner or still running'}
    if ($task) {
        if ($task.Definition.RegistrationInfo.Description -ne 'Anode WSLg test guard v1'){throw 'Foreign task'}
        $root.DeleteTask($name,0)
    }
    foreach ($file in 'task.ps1','task.previous','task.pre-recovery','phase.txt','failure.txt','identity.json'){
        $path=Join-Path $dir $file
        if(Test-Path -LiteralPath $path){Remove-Item -LiteralPath $path}
    }
    [IO.Directory]::Delete($dir)
    return
}
if($Mode -eq 'Install' -and ($task -or (Test-Path -LiteralPath $dir))){throw 'Already installed or name conflict'}
$bytes=[IO.File]::ReadAllBytes("$PSScriptRoot\harness\task.ps1")
$hash=[BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-','')
if($hash -ne '2F9D54F7A56798AE9FD8D4E70A6ABC078000DD64F7FFD760EB4189D40C3A56AC'){throw 'Unexpected guard build'}
$state="$env:LOCALAPPDATA\Claude-WSL-Anode"
$account='CWDesktopTest'
$login=Join-Path $state 'test-logon.xml'
$idFile=Join-Path $state 'account.sid'
if ((Get-Item -LiteralPath $state).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Unexpected state path'}
function Get-TestAccount {
    $user = Get-LocalUser -Name $account -ErrorAction SilentlyContinue
    if (!$user) {
        if (($Mode -ne "Install") -or (Test-Path $login) -or (Test-Path $idFile) -or (Test-Path "C:\Users\$account")) {
            throw 'Account missing or conflicting local state'
        }
        $random = [byte[]]::new(32)
        $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
        $generator.GetBytes($random)
        $generator.Dispose()
        $secret = ConvertTo-SecureString ('mX9!'+[Convert]::ToBase64String($random)) -AsPlainText -Force
        [Array]::Clear($random,0,$random.Length)
        $user = New-LocalUser -Name $account -Password $secret -Disabled -PasswordNeverExpires -UserMayNotChangePassword -Description 'Claude-WSL isolated GUI tests'
        try {
            $group = Get-LocalGroup -SID 'S-1-5-32-545'
            if (!(Get-LocalGroupMember -Group $group | Where-Object SID -eq $user.SID)) {
                Add-LocalGroupMember -Group $group -Member $user
            }
            [pscredential]::new("$env:COMPUTERNAME\$account",$secret) | Export-Clixml -LiteralPath $login -NoClobber
            [IO.File]::WriteAllText($idFile,$user.SID.Value)
        } catch {
            Remove-LocalUser -SID $user.SID
            throw
        } finally { $secret.Dispose() }
    }
    if ($user.Enabled -or $user.SID.Value -ne [IO.File]::ReadAllText($idFile) -or
        $user.Description -ne 'Claude-WSL isolated GUI tests' -or !(Test-Path $login) -or
        (Get-LocalGroupMember -SID 'S-1-5-32-544' | Where-Object SID -eq $user.SID)) {
        throw 'Unsafe test account'
    }
    return $user
}
$test=Get-TestAccount
if ($Mode -in 'Upgrade','Rollback','Repair'){
    if(!$task -or $task.State -in 2,4 -or $task.Definition.RegistrationInfo.Description -ne 'Anode WSLg test guard v1'){throw 'Expected idle task'}
    if ((Get-Item -LiteralPath $dir).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Unexpected path'}
    $config=Get-Content "$dir\identity.json" -Raw | ConvertFrom-Json
    if ($config.owner -ne $owner -or $config.test -ne $test.SID.Value){throw 'Identity changed'}
    # Preserve the task definition, ACL and account binding.
    $target=Join-Path $dir 'task.ps1'
    $backup=Join-Path $dir 'task.previous'
    $oldHash='128512B24B7B54CA30DC33566AB420412E6516B384DC17CA35000E8C16D59726'
    $priorHash='16D39B15F38F497A4F07A567B85869A9C1E5B26BA1B0F5DE0C24C76266EADB37'
    $current=(Get-FileHash -LiteralPath $target).Hash
    if($current -notin $oldHash,$priorHash,$hash){throw 'Unknown installed guard'}
    if($current -eq $priorHash -or (Test-Path "$dir\task.pre-recovery")){
        $backup=Join-Path $dir 'task.pre-recovery'
        $oldHash=$priorHash
    }
    if($task.State -ne 3){throw 'Guard must be ready'}
    $mutex=[IO.File]::Open("$state\guard.lock",'Open','ReadWrite','ReadWrite')
    try {
        $mutex.Lock(0,1)
        if($root.GetTask($name).State -ne 3){throw 'Guard busy'}
        if($Mode -eq 'Repair'){
            if(!$RunId -or (Get-FileHash -LiteralPath $target).Hash -ne $hash){throw 'Expected run and upgraded guard'}
            $flag=Join-Path $dir 'phase.txt'
            $rows=[IO.File]::ReadAllLines($flag)
            $last=$rows[-1]
            if($last -cnotin "$RunId recovery pending","$RunId listener still active, kept block"){
                throw 'No matching failed restoration'
            }
            $changed=@()
            if($last -ceq "$RunId listener still active, kept block"){
                if(!$LegacyProfiles){throw 'Confirm the previous firewall baseline first'}
                $changed=$LegacyProfiles
            } else {
                $journal=@($rows | Where-Object {$_ -clike "$RunId profiles *"})
                if($journal.Count -ne 1 -or $LegacyProfiles){throw 'Invalid profile journal'}
                $changed=@($journal[0].Substring(($RunId+' profiles ').Length).Split(',') | Where-Object {$_})
            }
            $prefix="CW-Anode-$RunId-"
            $created=@(Get-NetFirewallRule -PolicyStore PersistentStore |
                Where-Object Name -like 'CW-Anode-*' | ForEach-Object Name)
            if($created.Count -ne 2 -or ($prefix+'TCP') -cnotin $created -or
               ($prefix+'UDP') -cnotin $created){throw 'Unexpected rule set'}
            $base='HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
            function Set-Phase([string]$s) { Write-Verbose $s }
            . $target
            Restore-GuardFirewall
            [IO.File]::AppendAllText($flag,"$RunId repaired"+[Environment]::NewLine)
            return
        }
        if($Mode -eq 'Rollback'){
            if($current -ne $hash -or (Get-FileHash -LiteralPath $backup).Hash -ne $oldHash){throw 'Invalid backup'}
            $discard=Join-Path $dir ([guid]::NewGuid().ToString('N')+'.tmp')
            [IO.File]::Replace($backup,$target,$discard)
            [IO.File]::Delete($discard)
        } elseif($current -ne $hash) {
            $pending=Join-Path $dir ([guid]::NewGuid().ToString('N')+'.tmp')
            [IO.File]::WriteAllBytes($pending,$bytes)
            [IO.File]::Replace($pending,$target,$backup)
            if((Get-FileHash -LiteralPath $target).Hash -ne $hash){
                $discard=Join-Path $dir ([guid]::NewGuid().ToString('N')+'.tmp')
                [IO.File]::Replace($backup,$target,$discard)
                [IO.File]::Delete($discard)
                throw 'Guard upgrade verification failed'
            }
        }
    } finally { $mutex.Dispose() }
    return
} else {
    New-Item -ItemType Directory -Path $dir | Out-Null
}
$acl=Get-Acl -LiteralPath $dir
$acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FRFX;;;BU)')
Set-Acl -LiteralPath $dir -AclObject $acl
[IO.File]::WriteAllBytes("$dir\task.ps1",$bytes)
[IO.File]::WriteAllText("$dir\identity.json",(@{owner=$owner;test=$test.SID.Value}|ConvertTo-Json))
$def=$scheduler.NewTask(0)
$def.RegistrationInfo.Description='Anode WSLg test guard v1'
$def.Principal.UserId='SYSTEM'
$def.Principal.LogonType=5
$def.Settings.MultipleInstances=2
$def.Settings.AllowDemandStart=$true
$def.Settings.AllowHardTerminate=$false
$def.Settings.DisallowStartIfOnBatteries=$false
$def.Settings.StopIfGoingOnBatteries=$false
$def.Settings.ExecutionTimeLimit='PT0S'
$action=$def.Actions.Create(0)
$action.Path="$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$action.WorkingDirectory=$dir
$action.Arguments='-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "'+$dir+'\task.ps1"'
$sddl="O:BAG:BAD:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGX;;;$owner)"
$modeFlag=if($Mode -eq 'Upgrade'){4}else{2}
[void]$root.RegisterTaskDefinition($name,$def,$modeFlag,'SYSTEM',$null,5,$sddl)
