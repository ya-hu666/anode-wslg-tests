# Offline contract test. Never start the configured process or load real credentials.
$ErrorActionPreference='Stop'
Add-Type -Path "$PSScriptRoot\ExplorerPeer.cs"
$sample=$PSCommandPath
$key=[Security.SecureString]::new()
$key.AppendChar('x')
[ClaudeFilePaste.ExplorerPeer]::Arm($sample,$key)
$command='-d Claude-WSL -u root --cd / --exec /usr/local/sbin/claude-workspace run 127.0.0.1 /usr/local/libexec/claude-clipboard-files drop select'
$exe=Join-Path ([Environment]::SystemDirectory) 'wsl.exe'

function Assert-Blocked([Diagnostics.ProcessStartInfo]$info,[string[]]$files){
    try { [ClaudeFilePaste.ExplorerPeer]::Bind($info,$files) }
    catch [InvalidOperationException] { return }
    throw 'Invalid transfer was allowed'
}

try {
    $info=[Diagnostics.ProcessStartInfo]::new($exe,$command)
    $info.UseShellExecute=$false
    $info.CreateNoWindow=$true
    $info.RedirectStandardInput=$true
    $info.RedirectStandardOutput=$true
    Assert-Blocked $info @($sample)
    $info.RedirectStandardError=$true
    Assert-Blocked $info @("$sample.other")
    Assert-Blocked $info @($sample,$sample)
    $info.FileName='wsl.exe'
    Assert-Blocked $info @($sample)
    $info.FileName=$exe
    $info.Arguments=$command+' extra'
    Assert-Blocked $info @($sample)
    $info.Arguments=$command
    $info.EnvironmentVariables['SHOULD_NOT_INHERIT']='yes'
    [ClaudeFilePaste.ExplorerPeer]::Bind($info,@($sample))
    if($info.UserName -cne 'CWDesktopTest' -or $info.Domain -ne $env:COMPUTERNAME -or
       !$info.LoadUserProfile -or $info.Password -ne $key -or
       $info.EnvironmentVariables['USERPROFILE'] -ne 'C:\Users\CWDesktopTest' -or
       $info.EnvironmentVariables['WSL_UTF8'] -ne '1' -or $info.EnvironmentVariables.Count -ne 3 -or
       $info.FileName -ne $exe -or $info.Arguments -cne $command){throw 'Unexpected process binding'}
    Assert-Blocked $info @($sample)
} finally {
    $key.Dispose()
}
