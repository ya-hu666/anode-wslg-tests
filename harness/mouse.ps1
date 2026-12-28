param([int]$session,[int]$parent,[int]$src,[int]$dst,[int]$x,[int]$y,[int]$overlay,
      [ValidateSet('explorer','folder-view')][string]$source)
$ErrorActionPreference='Stop'
$step='seat'
trap {
 Write-Output ("CW_MOUSE "+$step+" "+$_.InvocationInfo.ScriptLineNumber)
 exit 1
}
if((Get-Process -Id $PID).SessionId -ne $session -or $session -eq $parent -or $parent -le 0 -or $session -le 0){throw 'seat'}
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class Mouse {
 [DllImport("user32.dll")] public static extern bool SetCursorPos(int x,int y);
 [DllImport("user32.dll")] public static extern void mouse_event(int f,int x,int y,int data,int extra);
 [DllImport("user32.dll")] static extern void keybd_event(byte key,byte scan,uint flags,UIntPtr extra);
 [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr w,uint flags);
 [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(long p);
 [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr w,out int pid);
 public static int Hit(int x,int y){int pid; GetWindowThreadProcessId(WindowFromPoint(((long)y<<32)+x),out pid);return pid;}
 public static bool Focused(int x,int y){return GetForegroundWindow()==GetAncestor(WindowFromPoint(((long)y<<32)+x),2);}
 public static void Cancel(){keybd_event(27,0,0,UIntPtr.Zero);keybd_event(27,0,2,UIntPtr.Zero);}
}
"@
$step='identity'
foreach($n in $src,$dst,$overlay){
 if((Get-Process -Id $n).SessionId -ne $session){throw 'Wrong process'}
}
if($source -eq 'explorer'){
 $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
 foreach($n in $src,$overlay){
  $proc=Get-CimInstance Win32_Process -Filter "ProcessId=$n"
  $owner=Invoke-CimMethod -InputObject $proc -MethodName GetOwnerSid
  $expected=if($n -eq $src){"$env:SystemRoot\explorer.exe"}else{"$PSHOME\powershell.exe"}
  if($owner.Sid -ne $sid -or $proc.ExecutablePath -ne $expected){throw 'Wrong Explorer or receiver identity'}
 }
}
$stop=Join-Path $PSScriptRoot 'stop.request'
$step='source'
if((Test-Path -LiteralPath $stop) -or [Mouse]::Hit($x,$y) -ne $src -or ![Mouse]::Focused($x,$y)){throw 'source'}
if([Mouse]::Hit(1080,476) -ne $dst){throw 'target'}
if(![Mouse]::SetCursorPos($x,$y)){throw 'position'}
Start-Sleep -Milliseconds 250
if((Test-Path -LiteralPath $stop) -or [Mouse]::Hit($x,$y) -ne $src -or ![Mouse]::Focused($x,$y)){throw 'Source changed'}
$step='drag'
try{
 [Mouse]::mouse_event(2,0,0,0,0)
 Start-Sleep -Milliseconds 150
 for($i=1;$i -le 85;$i++){
  if(![Mouse]::SetCursorPos(($x+(1080-$x)*$i/85),($y+(476-$y)*$i/85))){throw 'Move failed'}
  if($i % 10 -eq 0 -and (Test-Path -LiteralPath $stop)){throw 'Stopped'}
  Start-Sleep -Milliseconds 19
 }
 Start-Sleep -Milliseconds 800
 $step='release'
 if((Test-Path -LiteralPath $stop) -or ![Mouse]::SetCursorPos(1081,476) -or
    [Mouse]::Hit(1081,476) -ne $overlay){throw 'Wrong overlay'}
}catch{
 [Mouse]::Cancel()
 throw
}finally{[Mouse]::mouse_event(4,0,0,0,0)}
Write-Output $overlay
