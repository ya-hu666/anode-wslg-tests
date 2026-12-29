param([int]$Seat,[int]$ParentSeat)
$ErrorActionPreference='Stop'
if($Seat -le 0 -or $ParentSeat -le 0 -or $Seat -eq $ParentSeat -or (Get-Process -Id $PID).SessionId -ne $Seat){exit 1}
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,WindowsBase
$root=[Windows.Automation.AutomationElement]::RootElement
$scope=[Windows.Automation.TreeScope]
$tag=[IO.File]::ReadAllText("$PSScriptRoot\input\prefix")
if($tag -cnotmatch '^cw[0-9a-f]{12}$'){exit 1}
$message="Claude 有新通知。点击返回窗口。 $tag"
$desktop=[Windows.Automation.Condition]::TrueCondition
$until=[datetime]::UtcNow.AddSeconds(145)
$log="$PSScriptRoot\input\out\events"
[IO.File]::WriteAllText("$PSScriptRoot\listening",'ok')
while([datetime]::UtcNow -lt $until -and !(Test-Path "$PSScriptRoot\input\end")){
  if ((Test-Path $log) -and (Select-String -LiteralPath $log -Pattern '^AUTO$' -Quiet -ErrorAction SilentlyContinue)) {
    $hits=@()
    foreach($window in $root.FindAll($scope::Children,$desktop)){
      try{
        $app=Get-Process -Id $window.Current.ProcessId
        if($app.SessionId -ne $Seat -or $app.ProcessName -notin 'ShellExperienceHost','ShellHost','explorer','StartMenuExperienceHost'){continue}
        if($window.Current.IsOffscreen -or $window.Current.ClassName -in 'CabinetWClass','Progman','WorkerW'){continue}
        if($app.ProcessName -in 'ShellExperienceHost','ShellHost'){
          [IO.File]::WriteAllText("$PSScriptRoot\shell-visible",'ok')
        }
        foreach($item in $window.FindAll($scope::Subtree,$desktop)){
          if($item.Current.Name.Contains($message)){[IO.File]::WriteAllText("$PSScriptRoot\tag-visible",'ok')}
          if(!$item.Current.Name.Contains($message) -or $item.Current.IsOffscreen){continue}
          $r=$item.Current.BoundingRectangle
          $x=[int]($r.X+$r.Width/2)
          $y=[int]($r.Y+$r.Height/2)
          if($r.Width -gt 30 -and $r.Height -gt 5 -and $x -gt 800 -and $x -lt 1440 -and $y -gt 0 -and $y -lt 900){
            $hits+=@{X=$x;Y=$y;Id=$app.Id}
          }
        }
      }catch{}
    }
    if($hits.Count -eq 1){
      $h=$hits[0]
      try{
        $point=[Windows.Point]::new($h.X,$h.Y)
        $target=[Windows.Automation.AutomationElement]::FromPoint($point)
        if($target.Current.ProcessId -eq $h.Id -and $target.Current.Name.Contains($message)){
          $stamp=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
          [IO.File]::WriteAllText("$PSScriptRoot\pending-hit","$($h.X) $($h.Y) $stamp")
          [IO.File]::Move("$PSScriptRoot\pending-hit","$PSScriptRoot\hit")
          exit 0
        }
      }catch{}
    }
  }
  Start-Sleep -Milliseconds 90
}
